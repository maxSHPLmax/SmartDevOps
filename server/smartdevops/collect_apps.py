"""Collector `apps` (S4, D39 to D43): apps put together from your services, their version, deploys and
health, and the host services they rely on.

Non-root. About hourly and on Refresh (D26). It reads:

* the latest services snapshot (S2) for state, restarts, timers and where each unit listens,
* the latest databases snapshot (S3b) for each app's databases,
* the file written by the root apps helper (apps_helper.py) for each working folder's git metadata,
* `/etc/smartdevops/apps.conf` when it exists (optional),
* systemd (fixed property list) and `dpkg-query` (fixed package list) for the host services.

The health check (D42) is one `GET` to 127.0.0.1 on the app's own port: status code and time only.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .collect_host import parse_systemd_time
from .collect_services import parse_show_blocks, restarts_24h
from .mask import mask_obj
from .ports_helper import LOCAL_NAMES, USES_LINE
from .run import CommandFailed, CommandNotAllowed, Runner
from .store import Store, iso, utcnow

INTERVAL_SECONDS = 3600
WATCH_SECONDS = 60
REFRESH_MIN_SECONDS = 30
DEPLOY_DAYS = 30
HEALTH_PATHS = ("/api/health", "/health", "/healthz", "/")
HEALTH_TIMEOUT = 3.0
HEALTH_SLOW_MS = 1000
HEALTH_READ = 4096

# Name parts that say what a unit does inside an app; stripped from the end to find the app's name.
ROLE_WORDS = {"api", "web", "ui", "app", "server", "srv", "worker", "workers", "collector", "collect", "sync",
              "backup", "backups", "db", "database", "bot", "frontend", "backend", "scheduler", "cron",
              "daemon", "agent", "service", "job", "jobs", "poller", "exporter", "proxy", "ws", "socket",
              "cleanup", "update", "updater", "import", "export", "report", "notify", "notifier", "watch",
              "watcher", "queue", "task", "tasks"}

# The Host page's known services (D43): unit, label, kind, packages (first one installed wins).
HOST_SERVICES = (
    ("tailscaled.service", "Tailscale", "remote access", ("tailscale",)),
    ("cloudflared.service", "Cloudflare Tunnel", "remote access", ("cloudflared",)),
    ("ssh.service", "SSH", "remote access", ("openssh-server",)),
    ("xrdp.service", "Remote desktop", "remote access", ("xrdp",)),
    ("smbd.service", "Samba", "sharing", ("samba",)),
    ("nfs-server.service", "NFS", "sharing", ("nfs-kernel-server",)),
    ("postfix.service", "Mail (Postfix)", "mail", ("postfix",)),
    ("exim4.service", "Mail (Exim)", "mail", ("exim4-daemon-light", "exim4-daemon-heavy")),
    ("docker.service", "Docker", "containers", ("docker-ce", "docker.io")),
)
HOST_PROPERTIES_OK = ("loaded",)

log = logging.getLogger("smartdevops.apps")


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def base(unit: str) -> str:
    return re.sub(r"\.(service|timer)$", "", unit)


def app_key(name: str) -> str:
    """`app-four-db-server` -> `app-four`: role words are stripped from the end, at least one part stays."""
    parts = re.split(r"[-_]", name)
    while len(parts) > 1 and parts[-1].lower() in ROLE_WORDS:
        parts.pop()
    return "-".join(parts)


# ---- apps.conf ------------------------------------------------------------------------------

def parse_conf(text: str) -> tuple[dict, list[str]]:
    """Optional overrides (D40), one per line:

        app <name> = <unit> [<unit> ...]    these units form app <name> (rename, join or split)
        health <app> <path>                 health check path, starting with /
        health <app> off                    no health check for this app
        folder <app> <path>                 read version and deploys from this folder (D45)
        uses <app> <name> <host>[:<port>]   an outside service the app uses (D47; read by the ports helper)

    Returns ({"apps": {name: [units]}, "health": {app: path or None}, "folder": {app: path},
              "uses": [{"app", "name", "host", "port"}]}, errors)."""
    conf = {"apps": {}, "health": {}, "folder": {}, "uses": []}
    errors = []
    for n, raw in enumerate((text or "").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"app\s+([A-Za-z0-9][A-Za-z0-9._-]{0,63})\s*=\s*(.+)", line)
        if m:
            units = [base(u) for u in m.group(2).split()]
            if all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9@_.:-]{0,199}", u) for u in units):
                conf["apps"][m.group(1)] = units
                continue
        m = re.fullmatch(r"health\s+([A-Za-z0-9][A-Za-z0-9._-]{0,63})\s+(off|/[A-Za-z0-9._~/?=&%-]{0,200})", line)
        if m:
            conf["health"][m.group(1)] = None if m.group(2) == "off" else m.group(2)
            continue
        m = re.fullmatch(r"folder\s+([A-Za-z0-9][A-Za-z0-9._-]{0,63})\s+(/[^\s]{0,399}|[A-Za-z]:[\\/][^\s]{0,397})", line)
        if m:
            conf["folder"][m.group(1)] = m.group(2)
            continue
        m = USES_LINE.fullmatch(line)
        if m and (not m.group(4) or 0 < int(m.group(4)) < 65536):
            conf["uses"].append({"app": m.group(1), "name": m.group(2).strip(), "host": m.group(3).strip("[]").lower(),
                                 "port": int(m.group(4)) if m.group(4) else None})
            continue
        errors.append("apps.conf line %d not understood" % n)
    return conf, errors


# ---- grouping -------------------------------------------------------------------------------

def group(own: list[str], timers: list[dict], conf: dict) -> dict[str, dict]:
    """app name -> {"services": [unit names], "timers": [timer names]} (D40)."""
    pinned = {u: name for name, units in conf.get("apps", {}).items() for u in units}
    keys: dict[str, str] = {}
    for u in own:
        keys[u] = pinned.get(u) or app_key(u)
    # A key that starts with another key and a dash joins it: app-one-sync -> app-one.
    names = sorted(set(keys.values()), key=len)
    for u, k in list(keys.items()):
        if u in pinned:
            continue
        for shorter in names:
            if shorter != k and k.startswith(shorter + "-"):
                keys[u] = shorter
                break
    apps: dict[str, dict] = {}
    for name in conf.get("apps", {}):
        apps.setdefault(name, {"services": [], "timers": []})
    for u, k in keys.items():
        apps.setdefault(k, {"services": [], "timers": []})["services"].append(u + ".service")
    for t in timers:
        tname = base(t["timer"])
        sname = base(t.get("service") or "")
        k = pinned.get(tname) or pinned.get(sname) or keys.get(sname)
        if k is None:
            ak = app_key(tname)
            k = next((a for a in sorted(apps, key=len, reverse=True) if ak == a or ak.startswith(a + "-")), None)
        if k is not None:
            apps[k]["timers"].append(t["timer"])
    return apps


# ---- health ---------------------------------------------------------------------------------

def health_port(units: list[dict]) -> int | None:
    """The first TCP port of the app's services that 127.0.0.1 reaches: a localhost or every-interface socket."""
    for u in units:
        for p in u.get("listens") or []:
            if p.get("proto") == "tcp" and p.get("scope") in ("localhost", "all"):
                return int(p["port"])
    return None


def http_get(port: int, path: str, timeout: float) -> int:
    """One GET to 127.0.0.1; no body, no redirect followed. Returns the status code."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"User-Agent": "smartdevops-health", "Accept": "*/*", "Connection": "close"})
        r = conn.getresponse()
        r.read(HEALTH_READ)          # read a little and drop it; the body is never kept
        return r.status
    finally:
        conn.close()


def tunnel_text(t: dict | None) -> str:
    """'tunnel up · 1 connection to Cloudflare', 'tunnel down', 'tunnel state unknown'."""
    if not t or t.get("state") == "unknown":
        return "tunnel state unknown"
    if t["state"] == "up":
        n = t.get("connections") or 0
        return "tunnel up · %d connection%s to Cloudflare" % (n, "" if n == 1 else "s")
    return "tunnel down"


def check_health(port: int, path: str | None, get=http_get, clock=time.monotonic, now=utcnow) -> dict:
    """Tries the set path, or /api/health, /health, /healthz and / in turn; the first 2xx or 3xx answer wins,
    otherwise the last answer counts. The whole check stays within HEALTH_TIMEOUT."""
    start = clock()
    paths = (path,) if path else HEALTH_PATHS
    last = None
    for p in paths:
        left = HEALTH_TIMEOUT - (clock() - start)
        if left <= 0:
            break
        t0 = clock()
        try:
            status = get(port, p, left)
        except (OSError, http.client.HTTPException, ValueError):
            last = {"path": p, "status": None, "ms": None}
            if path is None and p == HEALTH_PATHS[0]:
                # nothing listening answers HTTP at all: no use trying the other paths
                break
            continue
        last = {"path": p, "status": status, "ms": int((clock() - t0) * 1000)}
        if status < 400:
            break
    res = last or {"path": paths[0], "status": None, "ms": None}
    st, ms = res["status"], res["ms"]
    res["level"] = ("bad" if st is None or st >= 500 else
                    "warn" if st >= 400 or (ms or 0) > HEALTH_SLOW_MS else "ok")
    res["at"] = iso(now())
    return res


# ---- version and deploys --------------------------------------------------------------------

def version_of(info: dict | None) -> dict:
    """{"text", "commit", "branch", "tag", "source", "deployed_at", "previous"} from the helper's folder data."""
    if not info:
        return {"text": None, "source": None}
    g = info.get("git") or {}
    vf = info.get("version_file") or {}
    if g.get("commit"):
        tag = (g.get("tags") or [None])[-1]
        last = g.get("last") or {}
        short = g["commit"][:7]
        return {"text": "%s · %s" % (tag, short) if tag else short, "commit": g["commit"], "branch": g.get("branch"),
                "tag": tag, "source": "git", "deployed_at": last.get("at") if last.get("new") == g["commit"] else None,
                "previous": (last.get("old") or "")[:7] or None}
    if vf.get("text"):
        return {"text": vf["text"], "source": "VERSION file", "deployed_at": vf.get("mtime")}
    return {"text": None, "source": None, "error": info.get("error") or (g.get("error") if g else None)}


def has_version(info: dict | None) -> bool:
    return bool(info) and bool((info.get("git") or {}).get("commit") or (info.get("version_file") or {}).get("text"))


def pick_folder(name: str, services: list[dict], units: dict, extra: dict, conf: dict, db_paths: list[str]):
    """Where an app's version comes from (D45), in this order: a `folder` line in apps.conf (the repo may be
    elsewhere than the running copy), a service's start folder (or a folder up to two levels above it), the
    folder of the app's database (services without a start folder). Returns (helper data, how it was found)."""
    path = conf.get("folder", {}).get(name)
    if path:
        info = extra.get(path) or extra.get(os.path.normpath(path))
        return ({**info, "folder": path} if info else {"folder": path, "error": "not read yet"}), "apps.conf"
    first = None
    for s in services:
        info = units.get(s["unit"])
        if info and first is None:
            first = info
        if has_version(info):
            return info, "start folder"
    for p in db_paths:
        info = extra.get(os.path.dirname(os.path.normpath(p)))
        if has_version(info):
            return {**info, "folder": os.path.dirname(os.path.normpath(p))}, "database folder"
    return first, None


def track_deploys(apps: list[dict], old: dict | None, taken: str, now: datetime) -> list[dict]:
    """Deploys of the last DEPLOY_DAYS: carried from the previous snapshot, plus a new one for each app whose
    commit or VERSION changed (or that shows a reflog entry newer than the last one known)."""
    deploys = [d for d in (old or {}).get("deploys", []) if (_parse(d.get("at")) or now) > now - timedelta(days=DEPLOY_DAYS)]
    prev = {a["name"]: a for a in (old or {}).get("apps", [])}
    known = {(d["app"], d.get("at"), d.get("to")) for d in deploys}
    for a in apps:
        v = a["version"]
        if not v.get("text"):
            continue
        p = (prev.get(a["name"]) or {}).get("version") or {}
        to = v.get("commit", v["text"])[:7] if v.get("commit") else v["text"]
        at = v.get("deployed_at")
        changed = old is not None and p.get("text") and p.get("text") != v["text"]
        if at is None and not changed:
            continue
        if at is None:
            at = taken
        if (_parse(at) or now) <= now - timedelta(days=DEPLOY_DAYS):
            continue
        key = (a["name"], at, to)
        if key in known:
            continue
        frm = v.get("previous") if v.get("source") == "git" else (p.get("text") if changed else None)
        deploys.append({"app": a["name"], "at": at, "from": frm, "to": to,
                        "tag": v.get("tag"), "source": v.get("source")})
        known.add(key)
    return sorted(deploys, key=lambda d: d["at"], reverse=True)


def restart_after(deploy: dict, app: dict) -> dict:
    """Did the app's services start after the deploy? (D41: "not restarted since")."""
    at = _parse(deploy["at"])
    starts = [_parse(s["since"]) for s in app["services"] if s.get("since")]
    if at is None or not starts:
        return {"restarted_at": None, "restarted": None}
    first = min(starts)
    return {"restarted_at": iso(first) if first >= at else None, "restarted": first >= at}


# ---- host services --------------------------------------------------------------------------

def parse_packages(out: str) -> dict[str, str]:
    pk = {}
    for line in (out or "").splitlines():
        parts = line.split("\t")
        if len(parts) == 2 and parts[0] and parts[1]:
            pk[parts[0].strip()] = parts[1].strip()
    return pk


def short_version(v: str | None) -> str | None:
    """`1:10.0p1-5+deb13u1` -> `10.0p1`: drop the epoch and the Debian revision."""
    if not v:
        return None
    v = v.split(":", 1)[-1]
    return re.split(r"[-+~]", v, maxsplit=1)[0] or v


# ---- collector ------------------------------------------------------------------------------

@dataclass
class AppsCollector:
    store: Store
    runner: Runner = field(default_factory=Runner)
    own_units: tuple[str, ...] = ()
    apps_file: Path = Path("/var/lib/smartdevops-apps/apps.json")
    conf_file: Path = Path("/etc/smartdevops/apps.conf")
    ports_file: Path = Path("/var/lib/smartdevops-ports/ports.json")
    http_get: Callable = http_get
    now: Callable[[], datetime] = utcnow
    monotonic: Callable[[], float] = time.monotonic
    last_run: float = 0.0
    seen_mtime: float | None = None

    def __post_init__(self):
        self.lock = threading.Lock()

    def _mtime(self) -> float | None:
        try:
            return self.apps_file.stat().st_mtime
        except OSError:
            return None

    def _latest(self, kind: str) -> dict | None:
        return _latest_snapshot(self.store, kind)

    def read_helper(self) -> dict:
        try:
            data = json.loads(self.apps_file.read_text(encoding="utf-8"))
            written = _parse(data["written_at"])
            data["age_s"] = int((self.now() - written).total_seconds()) if written else None
            data["ok"] = isinstance(data.get("units"), list)
            return data
        except (OSError, ValueError, KeyError, TypeError):
            return {"ok": False, "units": [], "errors": ["apps helper file missing or unreadable"], "age_s": None}

    def read_conf(self) -> tuple[dict, list[str]]:
        try:
            text = self.conf_file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"apps": {}, "health": {}, "folder": {}, "uses": []}, []
        except OSError as exc:
            return {"apps": {}, "health": {}, "folder": {}, "uses": []}, ["apps.conf not readable: %s" % (exc.strerror or exc)]
        return parse_conf(text)

    def read_ports(self) -> dict:
        try:
            data = json.loads(self.ports_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def read_serve(self) -> list[dict]:
        return self.read_ports().get("serve") or []

    def read_routes(self) -> dict:
        """The Cloudflare routes the owner declared in network.conf (D48), as the ports helper read them."""
        r = self.read_ports().get("routes")
        return r if isinstance(r, dict) else {"declared": False, "items": []}

    def _cmd(self, name: str, args=()) -> str | None:
        try:
            res = self.runner.run(name, args)
        except (CommandFailed, CommandNotAllowed) as exc:
            log.warning("%s: %s", name, exc)
            return None
        return res.stdout     # dpkg-query exits 1 when one package of the list is not installed

    def host(self, services: dict | None, apps: list[dict]) -> list[dict]:
        units = [u for u, *_ in HOST_SERVICES]
        props = {b.get("Id"): b for b in parse_show_blocks(self._cmd("service-show", units) or "") if b.get("Id")}
        packages = parse_packages(self._cmd("packages") or "")
        listens = {u["unit"]: u.get("listens") or [] for u in (services or {}).get("units", [])}
        ports = self.read_ports()
        serve = ports.get("serve") or []
        routes = (ports.get("routes") or {}) if isinstance(ports.get("routes"), dict) else {}
        rows = []
        for unit, label, kind, pkgs in HOST_SERVICES:
            p = props.get(unit) or {}
            if p.get("LoadState") not in HOST_PROPERTIES_OK:
                continue
            started = parse_systemd_time(p.get("ActiveEnterTimestamp", ""))
            pkg = next((x for x in pkgs if x in packages), None)
            used_by = []
            note = None
            if unit == "tailscaled.service":
                used_by = [a["name"] for a in apps if any(x["scope"] in ("tailnet", "public") and x.get("via") not in ("cloudflare", "quick")
                                                          for x in a["reached"])]
                funnel = sum(1 for e in serve if e.get("funnel"))
                note = "%d serve entries%s" % (len(serve), " · %d on funnel" % funnel if funnel else "")
            elif unit == "cloudflared.service":
                used_by = [a["name"] for a in apps if any(x.get("via") in ("cloudflare", "quick") for x in a["reached"])]
                n = len(routes.get("items") or [])
                qt = ports.get("quick_tunnel")
                quick = "quick tunnel to port %s · " % qt["port"] if isinstance(qt, dict) and qt.get("ok") and qt.get("port") else ""
                # The tunnel state is added by apps_view from the latest network reading (D59), so the row
                # never lags one reading behind the Network page.
                note = quick + ("%d route%s declared" % (n, "" if n == 1 else "s") if routes.get("declared")
                                else "no routes declared (network.conf)")
            rows.append({
                "unit": unit, "name": base(unit), "label": label, "kind": kind,
                "active": p.get("ActiveState"), "sub": p.get("SubState"),
                "since": iso(started) if started else None,
                "restarts": _int(p.get("NRestarts")),
                "enabled": p.get("UnitFileState") or None,
                "package": pkg, "version": short_version(packages.get(pkg)) if pkg else None,
                "listens": listens.get(unit, []),
                "used_by": used_by, "note": note,
            })
        return rows

    def collect(self) -> dict:
        now = self.now()
        sv = self._latest("services") or {"units": [], "timers": []}
        dbs = (self._latest("databases") or {}).get("databases") or []
        helper = self.read_helper()
        conf, conf_errors = self.read_conf()
        r24 = restarts_24h(self.store, now)
        by_unit = {u["unit"]: u for u in sv.get("units", [])}
        folders = {u["unit"]: u for u in helper.get("units") or []}
        own = sorted({u.removesuffix(".service") for u in self.own_units}
                     | {base(u) for units in conf["apps"].values() for u in units if u + ".service" in by_unit})
        groups = group(own, sv.get("timers", []), conf)
        timers = {t["timer"]: t for t in sv.get("timers", [])}
        routes = [r for r in (self.read_routes().get("items") or []) if r.get("port") and (r.get("host") or "") in LOCAL_NAMES]
        qt = self.read_ports().get("quick_tunnel")
        quick = qt if isinstance(qt, dict) and qt.get("ok") and qt.get("port") else None
        apps = []
        for name, g in sorted(groups.items()):
            services = []
            for unit in g["services"]:
                u = by_unit.get(unit, {"unit": unit, "name": base(unit), "active": None, "listens": []})
                services.append({"unit": unit, "active": u.get("active"), "sub": u.get("sub"), "since": u.get("since"),
                                 "restarts": u.get("restarts"), "restarts_24h": r24.get(unit, 0),
                                 "workdir": (folders.get(unit) or {}).get("workdir") or u.get("workdir"),
                                 "listens": u.get("listens") or []})
            if not services and not g["timers"]:
                continue
            db_paths = [d["path"] for d in dbs if not d.get("gone") and d.get("path")
                        and (d.get("app") == name or d.get("in_use_by") in g["services"])]
            info, found_by = pick_folder(name, services, folders, helper.get("folders") or {}, conf, db_paths)
            reached = []
            for s in services:
                for p in s["listens"]:
                    if p not in reached:
                        reached.append(p)
            # D52 (answers Q-S4-1): a declared Cloudflare route whose local target is one of the app's ports.
            local_ports = {p["port"] for s in services for p in s["listens"] if p.get("proto") == "tcp" and p.get("scope") in ("localhost", "all")}
            for r in routes:
                if r["port"] in local_ports:
                    tag = {"proto": "https", "address": r["hostname"] + r.get("path", ""), "port": r["port"], "scope": "public", "via": "cloudflare"}
                    if tag not in reached:
                        reached.append(tag)
            # D57: a Cloudflare quick tunnel (D55) to one of the app's ports, with its current random address.
            if quick and quick["port"] in local_ports:
                address = (quick.get("address") or "").removeprefix("https://") or "random address"
                reached.append({"proto": "https", "address": address, "port": quick["port"], "scope": "public", "via": "quick"})
            app_dbs = [{"name": d["name"], "size": (d.get("size") or 0) + (d.get("wal_size") or 0)}
                       for d in dbs if not d.get("gone") and (d.get("app") == name or d.get("in_use_by") in g["services"])]
            hp = conf["health"].get(name, "") if name in conf["health"] else ""
            apps.append({
                "name": name,
                "services": services,
                "timers": [{"timer": t, "next_at": (timers.get(t) or {}).get("next_at"), "last_at": (timers.get(t) or {}).get("last_at"),
                            "ok": (timers.get(t) or {}).get("ok", True)} for t in g["timers"]],
                "workdir": info.get("workdir") if info else next((s["workdir"] for s in services if s["workdir"]), None),
                "version": {**version_of(info), "found_by": found_by,
                            "repo": (info or {}).get("repo") or (info or {}).get("folder")},
                "reached": reached,
                "databases": app_dbs,
                "health_path": hp if hp else None,
                "health_off": name in conf["health"] and conf["health"][name] is None,
            })
        for a in apps:
            running = [s for s in a["services"] if s["active"] == "active"]
            if a["health_off"] or not running:
                a["health"] = None
                continue
            port = health_port(a["services"])
            a["health"] = check_health(port, a["health_path"], get=self.http_get, now=self.now) if port else {"level": None, "note": "no local port"}
        return {
            "apps": apps,
            "host": self.host(sv, apps),
            "helper": {"ok": helper["ok"], "age_s": helper.get("age_s"), "written_at": helper.get("written_at"),
                       "errors": helper.get("errors") or []},
            "conf_errors": conf_errors,
        }

    def run_once(self) -> dict:
        self.seen_mtime = self._mtime()
        now = self.now()
        taken = iso(now)
        snap = mask_obj(self.collect())
        old = self._latest("apps")
        snap["deploys"] = track_deploys(snap["apps"], old, taken, now)
        with self.store.lock:
            conn = self.store.open()
            try:
                cur = conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'apps', ?)",
                                   (taken, json.dumps(snap, separators=(",", ":"))))
                conn.execute("DELETE FROM snapshot WHERE kind = 'apps' AND id < ?", (cur.lastrowid,))
                conn.commit()
            finally:
                conn.close()
        return snap

    def refresh(self) -> bool:
        with self.lock:
            if self.last_run and self.monotonic() - self.last_run < REFRESH_MIN_SECONDS:
                return False
            self.run_once()
            self.last_run = self.monotonic()
            return True

    def due(self) -> bool:
        if not self.last_run or self.monotonic() - self.last_run >= INTERVAL_SECONDS:
            return True
        m = self._mtime()
        return m is not None and m != self.seen_mtime

    def tick(self) -> bool:
        with self.lock:
            if not self.due():
                return False
            self.run_once()
            self.last_run = self.monotonic()
            return True

    def start(self) -> threading.Thread:
        def loop():
            time.sleep(20)       # let the services collector write its first snapshot
            while True:
                try:
                    self.tick()
                except Exception:
                    log.exception("apps collection failed")
                time.sleep(WATCH_SECONDS)

        t = threading.Thread(target=loop, name="collect-apps", daemon=True)
        t.start()
        return t


def _int(v: str | None) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return None if n >= 2 ** 63 - 1 or n < 0 else n


# ---- reading for the API --------------------------------------------------------------------

def state_of(app: dict) -> str:
    """running | stopped | failed | partial | timers"""
    act = [s["active"] for s in app["services"]]
    if not act:
        return "timers"
    if "failed" in act:
        return "failed"
    if all(a == "active" for a in act):
        return "running"
    if any(a == "active" for a in act):
        return "partial"
    return "stopped"


def app_problems(app: dict, deploys: list[dict]) -> list[dict]:
    out = []
    st = app["state"]
    if st in ("failed", "stopped", "partial"):
        out.append({"level": "bad", "text": {"failed": "a service failed", "stopped": "not running",
                                             "partial": "not all services running"}[st], "kind": "app-stopped"})
    h = app.get("health") or {}
    if h.get("level") == "bad":
        out.append({"level": "bad", "text": "health: %s" % ("no answer" if h.get("status") is None else h["status"]), "kind": "app-health"})
    elif h.get("level") == "warn":
        out.append({"level": "warn", "text": "health: %s" % ("%d ms" % h["ms"] if (h.get("ms") or 0) > HEALTH_SLOW_MS else h.get("status")),
                    "kind": "app-health"})
    d = next((d for d in deploys if d["app"] == app["name"]), None)
    if d and d.get("restarted") is False:
        out.append({"level": "warn", "text": "not restarted since the deploy", "kind": "app-not-restarted"})
    if sum(s.get("restarts_24h") or 0 for s in app["services"]) >= 3:
        out.append({"level": "warn", "text": "restarted %d times in 24 h" % sum(s.get("restarts_24h") or 0 for s in app["services"]),
                    "kind": "app-restarts"})
    return out


def _latest_snapshot(store: Store, kind: str) -> dict | None:
    conn = store.open()
    try:
        row = conn.execute("SELECT json FROM snapshot WHERE kind = ? ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else None


def apps_view(store: Store, now: datetime | None = None) -> dict:
    now = now or utcnow()
    conn = store.open()
    try:
        row = conn.execute("SELECT taken_at, json FROM snapshot WHERE kind = 'apps' ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    if not row:
        return {"snapshot": None}
    snap = json.loads(row[1])
    tunnel = None
    for x in snap.get("host") or []:
        if x.get("unit") == "cloudflared.service":
            if tunnel is None:
                net = _latest_snapshot(store, "network") or {}
                tunnel = tunnel_text(net.get("tunnel"))
            base_note = (x.get("note") or "").split(" · tunnel ")[0]       # older snapshots carried a stale state
            x["note"] = base_note + " · " + tunnel
    by_name = {a["name"]: a for a in snap["apps"]}
    for a in snap["apps"]:
        a["state"] = state_of(a)
        a["public"] = any(p.get("scope") == "public" for p in a["reached"])
    for d in snap["deploys"]:
        a = by_name.get(d["app"])
        d.update(restart_after(d, a) if a else {"restarted": None, "restarted_at": None})
    for a in snap["apps"]:
        a["problems"] = app_problems(a, snap["deploys"])
    apps = snap["apps"]
    host = snap.get("host") or []
    taken = _parse(row[0])
    week = now - timedelta(days=7)
    return {
        "snapshot": snap,
        "taken_at": row[0],
        "age_s": int((now - taken).total_seconds()) if taken else None,
        "counts": {
            "apps": len(apps),
            "running": sum(1 for a in apps if a["state"] == "running"),
            "problems": sum(1 for a in apps if a["problems"]),
            "health_bad": sum(1 for a in apps if (a.get("health") or {}).get("level") == "bad"),
            "health_slow": sum(1 for a in apps if (a.get("health") or {}).get("level") == "warn"),
            "deploys_7d": sum(1 for d in snap["deploys"] if (_parse(d["at"]) or now) >= week),
            "public": sum(1 for a in apps if a["public"]),
            "host": len(host),
            "host_running": sum(1 for x in host if x["active"] == "active"),
        },
    }


def attention(view: dict) -> list[dict]:
    items = []
    snap = view.get("snapshot")
    if not snap:
        return items
    for a in snap["apps"]:
        for p in a.get("problems", []):
            if p["text"] == "a service failed" or p["text"].startswith("restarted "):
                continue        # failed units come from S1, restarts from S2
            h = a.get("health") or {}
            items.append({"level": p["level"], "area": "Apps", "title": "%s: %s" % (a["name"], p["text"]),
                          "why": a["version"].get("text") or "", "kind": p.get("kind") or "app-other",
                          "subject": {"app": a["name"], "services": [s["unit"] for s in a.get("services") or []],
                                      "port": health_port(a.get("services") or []), "status": h.get("status"),
                                      "path": h.get("path"), "ms": h.get("ms")}})
    return items

"""Collector `network` (S5, D46 to D53): every way into the Pi, established connections, outside services.

Non-root. It reads the file of the root ports helper (ports_helper.py): listening sockets, Tailscale serve
and funnel entries, the Cloudflare routes declared in network.conf (D48), established TCP connections (D53)
and the addresses of the outside services declared in apps.conf (D47). It also reads the latest services
and apps snapshots to know which unit and app a port belongs to and to reuse the apps' health results.

The only request it sends is one `GET /` to 127.0.0.1 on a funnel, serve or route target that is not an
app's health port (D50). It never calls a public URL or an outside service.
"""
from __future__ import annotations

import http.client
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .collect_apps import HEALTH_READ, HEALTH_TIMEOUT, HOST_SERVICES, base, check_health, health_port, http_get, tunnel_text  # noqa: F401
from .mask import mask_obj
from .ports_helper import LOCAL_NAMES
from .store import Store, iso, utcnow

INTERVAL_SECONDS = 3600
WATCH_SECONDS = 60
REFRESH_MIN_SECONDS = 30
KEEP_DAYS = 30
NEW_DAYS = 7
NOT_SEEN_HOURS = 24
MAX_PEERS = 20
MARKS_VERSION = 1           # snapshots with another (or no) version do not count for new and gone
HOST_UNITS = {u for u, *_ in HOST_SERVICES}
VIA_UNITS = {"tailscaled.service": "tailscale", "cloudflared.service": "tunnel"}
SCOPES = ("localhost", "tailnet", "lan", "internet")

log = logging.getLogger("smartdevops.network")


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# ---- entry points (D49) ---------------------------------------------------------------------

def unit_by_port(sockets: list[dict]) -> dict[int, str]:
    """TCP port -> unit of the socket that 127.0.0.1 reaches (localhost or every interface)."""
    out: dict[int, str] = {}
    for s in sockets:
        if s.get("proto") == "tcp" and s.get("unit") and s.get("scope") in ("localhost", "all"):
            out.setdefault(int(s["port"]), s["unit"])
    return out


QUICK_WHY = "public without Cloudflare login, no fixed address"


def build_entries(ports: dict, app_of: dict[str, str], own: set[str]) -> list[dict]:
    """The entry points from one ports file. Each has a stable key for new and gone marks."""
    sockets = ports.get("sockets") or []
    by_port = unit_by_port(sockets)
    listen_addrs: dict[int, set] = {}
    for s in sockets:
        if s.get("proto") == "tcp":
            listen_addrs.setdefault(int(s["port"]), set()).add(s.get("address"))
    entries = []

    def owner(port):
        unit = by_port.get(port) if port else None
        return unit, (app_of.get(unit) or (base(unit) if unit else None))

    for e in ports.get("serve") or []:
        unit, app = owner(e.get("target_port"))
        entries.append({
            "id": "serve:%s%s" % (e["https_port"], e["path"]),
            "kind": "funnel" if e.get("funnel") else "tailnet",
            "reach": "public" if e.get("funnel") else "tailnet",
            "entry": ":%s %s" % (e["https_port"], e["path"]),
            "port": e["https_port"], "path": e["path"],
            "target": e.get("target"), "target_port": e.get("target_port"), "local": bool(e.get("target_port")),
            "unit": unit, "app": app,
        })
    for r in (ports.get("routes") or {}).get("items") or []:
        host, port = r.get("host"), r.get("port")
        local = bool(port) and (host in LOCAL_NAMES or host in (listen_addrs.get(port) or set()))
        unit, app = owner(port) if local else (None, None)
        entries.append({
            "id": "route:%s%s" % (r["hostname"], r.get("path", "")),
            "kind": "cloudflare", "reach": "public", "declared": True,
            "entry": r["hostname"] + r.get("path", ""), "hostname": r["hostname"], "path": r.get("path", ""),
            "target": r.get("service"), "target_port": port if local else None, "local": local,
            "unit": unit, "app": app, "line": r.get("line"),
        })
    qt = ports.get("quick_tunnel")
    if isinstance(qt, dict) and qt.get("ok") and qt.get("port"):
        # D55: found on its own from cloudflared's start command; the id is the target port, so a new
        # random address after a restart is the same entry.
        port = int(qt["port"])
        unit, app = owner(port)
        entries.append({
            "id": "quick:%d" % port, "kind": "quick", "reach": "public",
            "entry": qt.get("address") or "random address on trycloudflare.com",
            "address": qt.get("address"), "address_ok": qt.get("address_ok", True),
            "target": qt.get("service"), "target_port": port, "local": True, "unit": unit, "app": app,
            "level": "warn", "why": QUICK_WHY,
        })
    targets = {e["target_port"] for e in entries if e.get("target_port")}
    lan: dict[tuple, dict] = {}
    for s in sockets:
        if s.get("scope") not in ("all", "lan"):
            continue
        k = (s["proto"], int(s["port"]))
        row = lan.get(k)
        addr = "*" if s["scope"] == "all" else s["address"]
        if row is None:
            unit = s.get("unit")
            lan[k] = {
                "id": "lan:%s:%s" % k, "kind": "lan", "reach": "lan", "proto": s["proto"], "port": int(s["port"]),
                "addresses": [addr], "unit": unit, "process": s.get("process"),
                "app": app_of.get(unit) or (base(unit) if unit else s.get("process")),
                "own": bool(unit) and (unit in own or unit in app_of), "host_service": unit in HOST_UNITS,
                "target": None, "target_port": None, "local": False,
            }
        elif addr not in row["addresses"]:
            row["addresses"].append(addr)
    for row in lan.values():
        addrs = ["*"] if "*" in row["addresses"] else sorted(row["addresses"])
        row["addresses"] = addrs
        row["entry"] = "%s %s" % (", ".join("%s:%s" % (a if ":" not in a else "[%s]" % a, row["port"]) for a in addrs), row["proto"])
        if row["proto"] == "tcp" and row["port"] in targets:
            row["level"], row["why"] = "bad", "also on the LAN: bypasses the proxy"
        elif row["own"]:
            row["level"], row["why"] = "warn", "your service listens on the LAN"
        entries.append(row)
    return entries


def answers(entries: list[dict], apps: list[dict], get=http_get, now=utcnow) -> None:
    """Target answers (D50): the app's health result for its health port, else one GET / on localhost."""
    health = {}
    for a in apps:
        port = health_port(a.get("services") or [])
        if port and (a.get("health") or {}).get("level"):
            health[port] = {**a["health"], "from": "health check of %s" % a["name"]}
    done: dict[int, dict] = {}
    for e in entries:
        if e["kind"] == "lan":
            e["answer"] = None
            continue
        if not e.get("local") or not e.get("target_port"):
            e["answer"] = {"level": None, "note": "target not on this Pi"}
            continue
        port = e["target_port"]
        if port in health:
            e["answer"] = health[port]
        else:
            if port not in done:
                done[port] = {**check_health(port, "/", get=get, now=now), "from": "GET /"}
            e["answer"] = done[port]


def mark_entries(entries: list[dict], old: list[dict] | None, taken: str, now: datetime) -> list[dict]:
    """first_seen on each entry (None on the baseline read); a missing entry stays `gone` for NEW_DAYS (D51)."""
    if old is None:
        for e in entries:
            e["first_seen"] = None
        return entries
    prev = {e["id"]: e for e in old}
    keys = {e["id"] for e in entries}
    for e in entries:
        p = prev.get(e["id"])
        e["first_seen"] = taken if p is None or p.get("gone") else p.get("first_seen")
    cutoff = now - timedelta(days=NEW_DAYS)
    for p in old:
        if p["id"] in keys:
            continue
        since = p.get("gone_since") or taken
        if (_parse(since) or now) > cutoff:
            entries.append({**p, "gone": True, "gone_since": since})
    return entries


def is_new(e: dict, now: datetime) -> bool:
    seen = _parse(e.get("first_seen"))
    return e.get("reach") == "public" and bool(seen) and not e.get("gone") and now - seen < timedelta(days=NEW_DAYS)


# ---- connections (D53) ----------------------------------------------------------------------

def summarize(conns: list[dict], sockets: list[dict], serve: list[dict], app_of: dict[str, str], own: set[str]) -> list[dict]:
    listening: dict[str, set] = {}
    for s in sockets:
        if s.get("proto") == "tcp" and s.get("unit"):
            listening.setdefault(s["unit"], set()).add(int(s["port"]))
    funnel_only = set()
    by_target: dict[int, set] = {}
    for e in serve:
        if e.get("target_port"):
            by_target.setdefault(e["target_port"], set()).add(bool(e.get("funnel")))
    for port, kinds in by_target.items():
        if kinds == {True}:
            funnel_only.add(port)
    ends = {(c["local"], c["lport"]): c.get("unit") for c in conns}
    rows: dict[str, dict] = {}
    for c in conns:
        unit = c.get("unit") or "other"
        r = rows.get(unit)
        if r is None:
            r = rows[unit] = {"unit": unit, "name": base(unit) if unit != "other" else "other",
                              "app": app_of.get(unit), "own": unit in own or unit in app_of,
                              "host_service": unit in HOST_UNITS, "in": 0, "out": 0,
                              "scopes": {k: 0 for k in SCOPES}, "via": {}, "peers": {}}
        inbound = c["lport"] in listening.get(c.get("unit") or "", set())
        r["in" if inbound else "out"] += 1
        scope = c["scope"]
        if inbound and scope == "localhost":
            via = VIA_UNITS.get(ends.get((c["peer"], c["pport"])) or "")
            if via == "tailscale":
                via = "funnel" if c["lport"] in funnel_only else "tailscale"
                scope = "internet" if via == "funnel" else "tailnet"
            elif via == "tunnel":
                scope = "internet"
            if via:
                r["via"][via] = r["via"].get(via, 0) + 1
        r["scopes"][scope] += 1
        if c["scope"] == "internet":
            k = "%s:%s" % ("[%s]" % c["peer"] if ":" in c["peer"] else c["peer"], c["pport"] if not inbound else "")
            k = k.rstrip(":")
            p = r["peers"].setdefault(k, {"peer": k, "address": c["peer"], "port": None if inbound else c["pport"],
                                         "dir": "in" if inbound else "out", "count": 0})
            p["count"] += 1
    out = []
    for r in rows.values():
        peers = sorted(r["peers"].values(), key=lambda p: (-p["count"], p["peer"]))
        r["peer_count"] = len(peers)
        r["peers"] = [] if r["host_service"] or r["unit"] == "other" else peers[:MAX_PEERS]
        r["total"] = r["in"] + r["out"]
        out.append(r)
    return sorted(out, key=lambda r: (not r["own"], -r["total"], r["name"]))


# ---- outside services (D47) -----------------------------------------------------------------

def outside(uses: list[dict], conns: list[dict], apps: list[dict], old: list[dict] | None, taken: str, now: datetime) -> list[dict]:
    units: dict[str, set] = {}
    for a in apps:
        u = units.setdefault(a["name"], set())
        u.update(s["unit"] for s in a.get("services") or [])
        u.update(base(t["timer"]) + ".service" for t in a.get("timers") or [])
    prev = {(o["app"], o["name"]): o for o in old or []}
    rows = []
    for d in uses:
        p = prev.get((d["app"], d["name"])) or {}
        addrs = set(d.get("addresses") or [])
        mine = units.get(d["app"], set())
        hits = [c for c in conns if c.get("unit") in mine and c["peer"] in addrs and (d.get("port") is None or c["pport"] == d["port"])]
        last = taken if hits else p.get("last_seen")
        first = p.get("declared_at") or taken
        seen = _parse(last)
        if hits:
            state, level = "connected", "ok"
        elif seen and now - seen < timedelta(hours=NOT_SEEN_HOURS):
            state, level = "seen", "ok"
        elif now - (_parse(first) or now) >= timedelta(hours=NOT_SEEN_HOURS):
            state, level = "not seen", "warn"
        else:
            state, level = "not seen yet", None
        rows.append({"app": d["app"], "name": d["name"], "host": d["host"], "port": d.get("port"),
                     "addresses": sorted(addrs), "error": d.get("error"), "known_app": d["app"] in units,
                     "connections": len(hits), "from_units": sorted({c["unit"] for c in hits}),
                     "last_seen": last, "declared_at": first, "state": state, "level": level})
    return rows


def undeclared_peers(conn_rows: list[dict], uses: list[dict]) -> int:
    declared = {a for d in uses for a in d.get("addresses") or []}
    return len({p["address"] for r in conn_rows if r["own"] for p in r["peers"]
                if p["dir"] == "out" and p["address"] not in declared})


# ---- Cloudflare tunnel state (D59) ------------------------------------------------------------

CLOUDFLARED = "cloudflared.service"
LOOPBACK = ("127.0.0.1", "::1")


def ready_get(host: str, port: int, timeout: float) -> tuple[int, bytes]:
    """One GET /ready to cloudflared's metrics server on a loopback address; no redirect followed,
    at most HEALTH_READ bytes of the body read."""
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", "/ready", headers={"User-Agent": "smartdevops-health", "Accept": "application/json",
                                               "Connection": "close"})
        r = conn.getresponse()
        return r.status, r.read(HEALTH_READ)
    finally:
        conn.close()


def _is_cloudflared(s: dict) -> bool:
    return s.get("unit") == CLOUDFLARED or (not s.get("unit") and s.get("process") == "cloudflared")


def metrics_socket(sockets: list[dict]) -> tuple[str, int] | None:
    """cloudflared's metrics server: its TCP socket on a loopback address, the lowest port if several."""
    found = sorted((int(s["port"]), s["address"]) for s in sockets
                   if s.get("proto") == "tcp" and s.get("address") in LOOPBACK and _is_cloudflared(s))
    return (found[0][1], found[0][0]) if found else None


def tunnel_state(sockets: list[dict] | None, get=ready_get, now=utcnow) -> dict:
    """up, down or unknown from cloudflared's own /ready (D59). Only `status` and `readyConnections`
    of the answer are used; nothing else of the body is kept."""
    sockets = sockets or []
    out = {"state": "unknown", "connections": None, "port": None, "at": iso(now()), "note": None}
    if not any(_is_cloudflared(s) for s in sockets):
        out["note"] = "cloudflared not running"
        return out
    sock = metrics_socket(sockets)
    if sock is None:
        out["note"] = "no metrics port"
        return out
    host, port = sock
    out["port"] = port
    try:
        status, body = get(host, port, HEALTH_TIMEOUT)
    except (OSError, http.client.HTTPException, ValueError):
        out.update(state="down", note="no answer from the metrics port")
        return out
    try:
        doc = json.loads(body.decode("utf-8", "replace"))
        ready = doc.get("readyConnections")
        inner = doc.get("status")
        if not isinstance(ready, int) or isinstance(ready, bool) or not 0 <= ready <= 1000 or not isinstance(inner, int):
            raise ValueError
    except (ValueError, AttributeError):
        out.update(state="down", note="unexpected answer (HTTP %s)" % status)
        return out
    out["connections"] = ready
    if status == 200 and inner == 200 and ready >= 1:
        out["state"] = "up"
    else:
        out.update(state="down", note="not connected to Cloudflare (HTTP %s)" % status)
    return out


# ---- collector ------------------------------------------------------------------------------

@dataclass
class NetworkCollector:
    store: Store
    own_units: tuple[str, ...] = ()
    ports_file: Path = Path("/var/lib/smartdevops-ports/ports.json")
    http_get: Callable = http_get
    ready_get: Callable = ready_get
    now: Callable[[], datetime] = utcnow
    monotonic: Callable[[], float] = time.monotonic
    last_run: float = 0.0
    seen_mtime: float | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def _mtime(self) -> float | None:
        try:
            return self.ports_file.stat().st_mtime
        except OSError:
            return None

    def _latest(self, kind: str) -> dict | None:
        conn = self.store.open()
        try:
            row = conn.execute("SELECT json FROM snapshot WHERE kind = ? ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
        finally:
            conn.close()
        return json.loads(row[0]) if row else None

    def read_ports(self) -> dict:
        try:
            data = json.loads(self.ports_file.read_text(encoding="utf-8"))
            written = _parse(data["written_at"])
            data["age_s"] = int((self.now() - written).total_seconds()) if written else None
            data["ok"] = data.get("sockets") is not None
            return data
        except (OSError, ValueError, KeyError, TypeError):
            return {"ok": False, "sockets": None, "serve": None, "connections": None, "age_s": None,
                    "errors": ["ports file missing or unreadable"]}

    def collect(self, old: dict | None) -> dict:
        now = self.now()
        taken = iso(now)
        ports = self.read_ports()
        apps = (self._latest("apps") or {}).get("apps") or []
        app_of = {s["unit"]: a["name"] for a in apps for s in a.get("services") or []}
        own = {u if u.endswith(".service") else u + ".service" for u in self.own_units}
        routes = ports.get("routes") if isinstance(ports.get("routes"), dict) else {"declared": False, "items": [], "errors": [], "ok": True}
        uses = ports.get("uses") if isinstance(ports.get("uses"), dict) else {"items": [], "errors": [], "ok": True}
        entries = build_entries(ports, app_of, own)
        answers(entries, apps, get=self.http_get, now=self.now)
        valid_old = old if old and old.get("marks") == MARKS_VERSION else None
        # A source that could not be read keeps its previous entries, so a failed read never looks like
        # every entry went away and came back new (D51).
        failed = set()
        if not ports.get("ok"):
            failed.add("lan")
        if ports.get("serve") is None:
            failed.update(("funnel", "tailnet"))
        if not routes.get("ok", True) or "routes" not in ports:
            failed.add("cloudflare")
        qt = ports.get("quick_tunnel")
        if "quick_tunnel" not in ports or (isinstance(qt, dict) and not qt.get("ok")):
            failed.add("quick")
        prev = valid_old["entries"] if valid_old else None
        if prev:
            # The journal could not be read this time: keep the address read before for the same tunnel.
            before = {e["id"]: e for e in prev if e["kind"] == "quick" and not e.get("gone")}
            for e in entries:
                p = before.get(e["id"])
                if e["kind"] == "quick" and not e.get("address_ok", True) and p and p.get("address"):
                    e["address"], e["entry"] = p["address"], p["address"]
        if prev is not None and failed:
            carried = [e for e in prev if e["kind"] in failed]
            entries = mark_entries([e for e in entries if e["kind"] not in failed],
                                   [e for e in prev if e["kind"] not in failed], taken, now) + carried
        else:
            entries = mark_entries(entries, prev, taken, now)
        # S5b: the first reading that includes the quick tunnel is its baseline, so a tunnel that was already
        # running before S5b is not shown as a new public entry (lesson of D37).
        quick_read = "quick" not in failed or bool(valid_old and valid_old.get("quick_read"))
        if valid_old and not valid_old.get("quick_read"):
            for e in entries:
                if e["kind"] == "quick" and not e.get("gone"):
                    e["first_seen"] = None
        conns = ports.get("connections") or []
        conn_rows = summarize(conns, ports.get("sockets") or [], ports.get("serve") or [], app_of, own)
        out_rows = outside(uses.get("items") or [], conns, apps, (old or {}).get("outside"), taken, now)
        snap = {
            "entries": entries,
            "connections": conn_rows,
            "connections_ok": ports.get("connections") is not None,
            "outside": out_rows,
            "undeclared_peers": undeclared_peers(conn_rows, uses.get("items") or []),
            "tunnel": tunnel_state(ports.get("sockets"), get=self.ready_get, now=self.now),
            "routes": {"declared": bool(routes.get("declared")), "count": len(routes.get("items") or []),
                       "errors": routes.get("errors") or []},
            "uses_errors": uses.get("errors") or [],
            "helper": {"ok": bool(ports.get("ok")), "age_s": ports.get("age_s"), "written_at": ports.get("written_at"),
                       "errors": ports.get("errors") or []},
        }
        # Without a valid earlier read, a read with a failed source is no baseline: what that source holds
        # would show as new once it is read again.
        if valid_old or not failed:
            snap["marks"] = MARKS_VERSION
        snap["quick_read"] = quick_read
        return snap

    def run_once(self) -> dict:
        self.seen_mtime = self._mtime()
        now = self.now()
        taken = iso(now)
        old = self._latest("network")
        snap = mask_obj(self.collect(old))
        samples = [(taken, "conn:" + r["unit"], float(r["total"])) for r in snap["connections"] if r["unit"] != "other"] if snap["connections_ok"] else []
        samples += [(taken, "uses:%s:%s" % (o["app"], o["name"]), 1.0 if o["connections"] else 0.0) for o in snap["outside"]]
        cutoff = iso(now - timedelta(days=KEEP_DAYS))
        with self.store.lock:
            conn = self.store.open()
            try:
                cur = conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'network', ?)",
                                   (taken, json.dumps(snap, separators=(",", ":"))))
                conn.executemany("INSERT INTO sample (taken_at, metric, value) VALUES (?, ?, ?)", samples)
                conn.execute("DELETE FROM sample WHERE taken_at < ?", (cutoff,))
                conn.execute("DELETE FROM snapshot WHERE kind = 'network' AND id < ?", (cur.lastrowid,))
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
        """True when the ports helper wrote a new file since the last run, or an hour has passed."""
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
            time.sleep(40)       # let the services and apps collectors write their first snapshots
            while True:
                try:
                    self.tick()
                except Exception:
                    log.exception("network collection failed")
                time.sleep(WATCH_SECONDS)

        t = threading.Thread(target=loop, name="collect-network", daemon=True)
        t.start()
        return t


# ---- reading for the API --------------------------------------------------------------------

def seen_reads(store: Store, now: datetime) -> dict[str, list[int]]:
    """uses:<app>:<name> -> (reads with a connection, reads) over the last 24 hours."""
    conn = store.open()
    try:
        rows = conn.execute("SELECT metric, value FROM sample WHERE metric LIKE 'uses:%' AND taken_at >= ?",
                            (iso(now - timedelta(hours=NOT_SEEN_HOURS)),)).fetchall()
    finally:
        conn.close()
    out: dict[str, list[int]] = {}
    for metric, value in rows:
        hit, total = out.get(metric, [0, 0])
        out[metric] = [hit + (1 if value else 0), total + 1]
    return out


def network_view(store: Store, now: datetime | None = None) -> dict:
    now = now or utcnow()
    conn = store.open()
    try:
        row = conn.execute("SELECT taken_at, json FROM snapshot WHERE kind = 'network' ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    if not row:
        return {"snapshot": None}
    snap = json.loads(row[1])
    for e in snap["entries"]:
        e["new"] = is_new(e, now)
    reads = seen_reads(store, now)
    for o in snap["outside"]:
        o["reads_24h"] = reads.get("uses:%s:%s" % (o["app"], o["name"]), [0, 0])
    live = [e for e in snap["entries"] if not e.get("gone")]
    pub = [e for e in live if e["reach"] == "public"]
    lan = [e for e in live if e["reach"] == "lan"]
    conns = snap["connections"]
    taken = _parse(row[0])
    return {
        "snapshot": snap,
        "taken_at": row[0],
        "age_s": int((now - taken).total_seconds()) if taken else None,
        "counts": {
            "entries": len(live),
            "public": len(pub),
            "funnel": sum(1 for e in pub if e["kind"] == "funnel"),
            "cloudflare": sum(1 for e in pub if e["kind"] in ("cloudflare", "quick")),
            "quick": sum(1 for e in pub if e["kind"] == "quick"),
            "public_new": sum(1 for e in pub if e["new"]),
            "tailnet": sum(1 for e in live if e["reach"] == "tailnet"),
            "lan": len(lan),
            "problems": sum(1 for e in live if e.get("level") or ((e.get("answer") or {}).get("level") in ("bad", "warn"))),
            "gone": len(snap["entries"]) - len(live),
            "connections": sum(r["total"] for r in conns),
            "internet": sum(r["scopes"]["internet"] for r in conns),
            "outside": len(snap["outside"]),
            "outside_seen": sum(1 for o in snap["outside"] if o["state"] in ("connected", "seen")),
            "outside_warn": sum(1 for o in snap["outside"] if o["level"] == "warn"),
        },
    }


def attention(view: dict) -> list[dict]:
    """'Needs a look' items (D51, brief rule 7): a new public entry, a port that bypasses its proxy,
    a declared outside service not seen in 24 hours."""
    items = []
    snap = view.get("snapshot")
    if not snap:
        return items
    for e in snap["entries"]:
        if e.get("gone"):
            continue
        if e.get("new"):
            items.append({"level": "warn", "area": "Network", "title": "New public entry: %s" % e["entry"],
                          "kind": "net-new-public", "subject": {"entry": e["entry"], "app": e.get("app"), "kind_of_entry": e["kind"],
                                                                "port": e.get("port"), "target": e.get("target")},
                          "why": "%s → %s%s" % ({"funnel": "Funnel", "cloudflare": "Cloudflare", "quick": "Cloudflare quick tunnel"}.get(e["kind"], e["kind"]),
                                               e.get("target") or "?", " (%s)" % e["app"] if e.get("app") else "")})
        if e["kind"] == "quick" and e.get("level") == "warn":
            items.append({"level": "warn", "area": "Network", "title": "Cloudflare quick tunnel: %s" % e["why"],
                          "kind": "net-quick-tunnel", "subject": {"app": e.get("app"), "port": e.get("target_port")},
                          "why": "%s → %s%s" % (e["entry"], e.get("target") or "?", " (%s)" % e["app"] if e.get("app") else "")})
        if e.get("level") == "bad":
            items.append({"level": "bad", "area": "Network", "title": "%s: %s" % (e.get("app") or e["entry"], e["why"]),
                          "why": e["entry"], "kind": "net-bypass",
                          "subject": {"app": e.get("app"), "port": e.get("port"), "proto": e.get("proto"), "unit": e.get("unit")}})
    t = snap.get("tunnel") or {}
    if t.get("state") == "down":
        items.append({"level": "bad", "area": "Network", "title": "Cloudflare tunnel down",
                      "why": t.get("note") or "cloudflared runs but is not connected to Cloudflare",
                      "kind": "net-tunnel-down", "subject": {"port": t.get("port")}})
    for o in snap["outside"]:
        if o["level"] == "warn":
            items.append({"level": "warn", "area": "Network", "title": "%s: %s not seen in 24 h" % (o["app"], o["name"]),
                          "why": o["host"] + (":%s" % o["port"] if o.get("port") else ""),
                          "kind": "net-outside-not-seen", "subject": {"app": o["app"], "name": o["name"], "host": o["host"], "port": o.get("port")}})
    return items

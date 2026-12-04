"""AG-1 (D76 to D84): the infrastructure handbook.

Put together on request from the latest snapshots of the other collectors: what runs on the Pi, which ports
are free, how apps are set up here, and what needs a look. It runs no command, opens no file other than the
owner's optional house-rules file, and stores nothing. The result is a list of sections made of simple blocks;
`to_markdown` turns it into the downloadable file and the page draws the same blocks.

Block kinds: {"h3": text}, {"p": text}, {"ul": [text]}, {"ol": [text]}, {"table": {"head": [...], "rows": [[...]]}},
{"note": text}, {"warn": text}, {"quote": text}. Text may hold `code` in backticks and **bold** in double stars.
"""
from __future__ import annotations

import platform
from datetime import datetime
from pathlib import Path
from typing import Any

from . import collect_apps, collect_databases, collect_host, collect_logs, collect_network, collect_services
from .mask import mask_log, mask_obj
from .store import Store, iso, utcnow

HOUSE_RULES_MAX = 20 * 1024
FUNNEL_PORTS = (443, 8443, 10000)
FIRST_APP_PORT = 8000          # used only when no app port is known yet
NO_READING = {"note": "No reading yet."}
PRIVACY = ("This handbook names real hosts, ports and paths of this Pi. Keep it private: never commit it to a "
           "public repository. Values that look secret are masked.")
TITLES = (
    ("summary", "This Pi"),
    ("apps", "Apps"),
    ("ports", "Ports in use and free"),
    ("exposure", "Exposure"),
    ("databases", "Databases and backups"),
    ("host", "Host services"),
    ("new-app", "Adding a new app"),
    ("attention", "Needs a look now"),
    ("about", "About this handbook"),
)


def _size(n) -> str:
    if n is None:
        return "?"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%.0f %s" if unit in ("B", "KB", "MB") else "%.1f %s") % (n, unit)
        n /= 1024
    return "?"


def _c(text) -> str:
    """Inline code, unless empty."""
    return "`%s`" % str(text).replace("`", "'") if text not in (None, "") else "—"


def _hm(ts: str | None) -> str:
    if not ts:
        return "?"
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").strftime("%d %b %H:%M UTC")
    except ValueError:
        return ts


def _short(unit: str | None) -> str:
    return (unit or "").removesuffix(".service")


# ---- free ports (D78) -----------------------------------------------------------------------

def busy_ports(services: dict | None, network: dict | None) -> set[int]:
    """Every port a socket listens on, as far as the snapshots know (services' listens and LAN entries)."""
    busy: set[int] = set()
    for u in ((services or {}).get("units") or []):
        for p in u.get("listens") or []:
            if p.get("proto") in ("tcp", "udp") and isinstance(p.get("port"), int):
                busy.add(p["port"])
    for e in ((network or {}).get("entries") or []):
        if e.get("kind") == "lan" and not e.get("gone") and isinstance(e.get("port"), int):
            busy.add(e["port"])
    return busy


def serve_ports(network: dict | None) -> set[int]:
    return {e["port"] for e in ((network or {}).get("entries") or [])
            if e.get("kind") in ("funnel", "tailnet") and not e.get("gone") and isinstance(e.get("port"), int)}


def app_ports(apps: dict | None) -> list[int]:
    out = set()
    for a in ((apps or {}).get("apps") or []):
        for s in a.get("services") or []:
            for p in s.get("listens") or []:
                if p.get("proto") == "tcp" and p.get("scope") in ("localhost", "all") and isinstance(p.get("port"), int):
                    out.add(p["port"])
    return sorted(out)


def free_app_ports(used_by_apps: list[int], busy: set[int], n: int = 3) -> tuple[list[int], str]:
    """The next free local ports: in the step-100 pattern of the app ports when they share one, else above the highest."""
    ports = sorted(p for p in used_by_apps if p >= 1024)
    pattern = len(ports) >= 2 and len({p % 100 for p in ports}) == 1
    out: list[int] = []
    if pattern:
        p = ports[-1] + 100
        while len(out) < n and p <= 65535:
            if p not in busy:
                out.append(p)
            p += 100
        return out, "next in the pattern your apps use (%s)" % ", ".join(str(x) for x in ports)
    p = ports[-1] + 1 if ports else FIRST_APP_PORT
    while len(out) < n and p <= 65535:
        if p not in busy and p >= 1024:
            out.append(p)
        p += 1
    return out, ("above your highest app port (%d)" % ports[-1]) if ports else "no app port known yet"


def free_serve_ports(serve: set[int], busy: set[int], n: int = 3) -> list[int]:
    out, p = [], 8443
    while len(out) < n and p <= 65535:
        if p not in FUNNEL_PORTS and p not in serve and p not in busy:
            out.append(p)
        p += 1
    return out


def free_funnel_ports(serve: set[int]) -> list[int]:
    return [p for p in FUNNEL_PORTS if p not in serve]


# ---- sections -------------------------------------------------------------------------------

def _units_by_name(services: dict | None) -> dict[str, dict]:
    return {u["unit"]: u for u in ((services or {}).get("units") or [])}


def _reached_text(a: dict) -> str:
    parts = []
    for p in a.get("reached") or []:
        if p.get("via") == "quick":
            parts.append("quick tunnel (random address)")
        elif p.get("via") == "cloudflare":
            parts.append("Cloudflare %s" % _c(p.get("address")))
        elif p.get("proto") == "https":
            parts.append("%s :%s" % ("funnel" if p.get("scope") == "public" else "tailnet", p.get("port")))
        elif p.get("scope") in ("all", "lan"):
            parts.append("LAN :%s" % p.get("port"))
    return ", ".join(dict.fromkeys(parts)) or "localhost only"


def sec_summary(host_view: dict, nw: dict | None) -> list[dict]:
    snap = host_view.get("snapshot")
    if not snap:
        return [NO_READING]
    h = snap.get("host") or {}
    disks = snap.get("disks") or {}
    mem = snap.get("memory") or {}

    def disk(d):
        if not d:
            return None
        if d.get("error"):
            return "%s: %s" % (_c(d.get("path")), d["error"])
        return "%s %s, %s %% used, %s free" % (_c(d.get("path")), _size(d.get("total")), d.get("percent"), _size(d.get("free")))
    rows = [["Host", "%s · %s · %s" % (_c(h.get("name")), h.get("os") or "?", h.get("machine") or "?")],
            ["Python (the board's)", platform.python_version()],
            ["Disk", disk(disks.get("root")) or "?"]]
    if disks.get("backup"):
        rows.append(["Backup disk", disk(disks.get("backup"))])
    if mem.get("total"):
        rows.append(["Memory", "%s, %s %% used" % (_size(mem.get("total")), mem.get("percent"))])
    if nw:
        entries = [e for e in nw.get("entries") or [] if not e.get("gone")]
        kinds = {k: sum(1 for e in entries if e.get("kind") == k) for k in ("funnel", "tailnet", "cloudflare", "quick", "lan")}
        rows.append(["Reach", "Tailscale: %d funnel (public), %d tailnet entries · Cloudflare: %d routes, %d quick tunnel · %d LAN ports"
                     % (kinds["funnel"], kinds["tailnet"], kinds["cloudflare"], kinds["quick"], kinds["lan"])])
    return [{"table": {"head": ["", ""], "rows": rows}}]


def sec_apps(apps: dict | None, services: dict | None) -> list[dict]:
    if not apps:
        return [NO_READING]
    users = _units_by_name(services)
    rows = []
    for a in apps.get("apps") or []:
        svcs = [s["unit"] for s in a.get("services") or []]
        timers = [t["timer"] for t in a.get("timers") or []]
        runs_as = sorted({(users.get(u) or {}).get("user") or "?" for u in svcs}) or ["?"]
        ports = sorted({"%s:%s" % (p.get("address") or "*", p["port"]) for s in a.get("services") or []
                        for p in s.get("listens") or [] if p.get("proto") == "tcp"})
        rows.append(["**%s**" % a["name"], ", ".join(_c(x) for x in svcs + timers) or "—", ", ".join(runs_as),
                     ", ".join(ports) or "—", _reached_text(a),
                     _c(a.get("version", {}).get("repo") or a.get("workdir")),
                     (a.get("version") or {}).get("text") or "—",
                     ", ".join(d["name"] for d in a.get("databases") or []) or "—"])
    if not rows:
        return [{"p": "No app yet: list your services in `SDO_OWN_UNITS`."}]
    return [{"p": "Your apps come from `SDO_OWN_UNITS`; services and timers that share a name prefix form one app."},
            {"table": {"head": ["App", "Services and timers", "Runs as", "Port", "Reached at", "Folder", "Version", "Database"],
                       "rows": rows}}]


def sec_ports(services: dict | None, nw: dict | None, apps: dict | None) -> list[dict]:
    if not services:
        return [NO_READING]
    rows: dict[tuple, list] = {}
    for u in services.get("units") or []:
        for p in u.get("listens") or []:
            if p.get("proto") not in ("tcp", "udp"):
                continue
            scope = {"localhost": "localhost", "tailnet": "tailnet", "all": "every interface", "lan": "LAN"}.get(p.get("scope"), p.get("scope"))
            rows.setdefault((scope, p["port"], p["proto"]), [])
            if u["name"] not in rows[(scope, p["port"], p["proto"])]:
                rows[(scope, p["port"], p["proto"])].append(u["name"])
    order = {"every interface": 0, "LAN": 1, "tailnet": 2, "localhost": 3}
    table = [[str(port) + ("/udp" if proto == "udp" else ""), scope, ", ".join(names)]
             for (scope, port, proto), names in sorted(rows.items(), key=lambda kv: (order.get(kv[0][0], 4), kv[0][1]))]
    busy = busy_ports(services, nw)
    serve = serve_ports(nw)
    local, why = free_app_ports(app_ports(apps), busy)
    tail = free_serve_ports(serve, busy)
    funnel = free_funnel_ports(serve)
    free = [
        "Local app port: **%s** (%s)%s." % (local[0], why, ", also free: " + ", ".join(map(str, local[1:])) if len(local) > 1 else "") if local else "Local app port: none found.",
        "Tailnet HTTPS port for `tailscale serve`: **%s**%s." % (tail[0], ", also free: " + ", ".join(map(str, tail[1:])) if len(tail) > 1 else "") if tail else "Tailnet HTTPS port: none found.",
        ("Public HTTPS port (Funnel allows only 443, 8443 and 10000): %s free." % ", ".join("**%d**" % p for p in funnel))
        if funnel else "Public HTTPS port (Funnel allows only 443, 8443 and 10000): none left.",
    ]
    if not nw:
        free.append("No network reading yet: `tailscale serve` ports and LAN ports are not known, so check them before use.")
    return [{"h3": "Listening ports"},
            {"table": {"head": ["Port", "Scope", "Service"], "rows": table}} if table else {"p": "No listening port known."},
            {"h3": "Free for a new app"}, {"ul": free}]


def sec_exposure(nw: dict | None) -> list[dict]:
    if not nw:
        return [NO_READING]
    kind = {"funnel": "funnel (public)", "cloudflare": "Cloudflare route (public)", "quick": "quick tunnel (public)",
            "tailnet": "tailnet", "lan": "LAN"}
    order = {"public": 0, "tailnet": 1, "lan": 2}
    rows = []
    for e in sorted([e for e in nw.get("entries") or [] if not e.get("gone")],
                    key=lambda e: (order.get(e.get("reach"), 3), str(e.get("entry")))):
        entry = e.get("entry") if e.get("kind") != "lan" else "%s:%s/%s" % ("*" if "*" in (e.get("addresses") or []) else ",".join(e.get("addresses") or []), e.get("port"), e.get("proto"))
        rows.append([_c(entry), kind.get(e.get("kind"), e.get("kind")), _c(e.get("target")), e.get("app") or "—"])
    t = nw.get("tunnel") or {}
    out = [{"table": {"head": ["Entry", "Kind", "Target", "App"], "rows": rows}} if rows else {"p": "No entry point."}]
    if t.get("state") in ("up", "down"):
        out.append({"p": "Cloudflare tunnel: %s." % collect_apps.tunnel_text(t)})
    return out


def sec_databases(dbs: dict | None) -> list[dict]:
    if not dbs:
        return [NO_READING]
    rows = []
    for d in dbs.get("databases") or []:
        if d.get("gone"):
            continue
        b = d.get("backup") or {}
        latest = (b.get("latest") or {}).get("mtime")
        if collect_databases.has_backup(d) and latest:
            backup = "%s in %s" % (_hm(latest), _c(b.get("folder")))
        elif collect_databases.has_backup(d):
            backup = "folder %s, no copy yet" % _c(b.get("folder"))
        else:
            backup = "**none**"
        rows.append([d.get("name") or "?", d.get("app") or "—", _c(d.get("path")),
                     _size((d.get("size") or 0) + (d.get("wal_size") or 0)), backup])
    return [{"table": {"head": ["Database", "App", "File", "Size", "Last backup"], "rows": rows}}] if rows else [{"p": "No database found."}]


def sec_host(apps: dict | None) -> list[dict]:
    if not apps:
        return [NO_READING]
    items = []
    for x in apps.get("host") or []:
        listens = ", ".join("%s:%s" % ("*" if p.get("scope") == "all" else p.get("address") or "", p.get("port"))
                            for p in x.get("listens") or [] if p.get("proto") in ("tcp", "udp"))
        state = "running" if x.get("active") == "active" else (x.get("active") or "?")
        bits = [b for b in (x.get("version"), state, ("listens " + listens) if listens else None,
                            ("used by " + ", ".join(x["used_by"])) if x.get("used_by") else None, x.get("note")) if b]
        items.append("**%s** (%s) · %s" % (x.get("label") or x.get("name"), _c(x.get("unit")), " · ".join(bits)))
    return [{"ul": items}] if items else [{"p": "No known host service installed."}]


def checklist(apps: dict | None, services: dict | None, nw: dict | None, host_view: dict, dbs: dict | None) -> list[str]:
    """D79: how apps are set up here, with live values and how many of your apps follow each step."""
    all_apps = (apps or {}).get("apps") or []
    n = len(all_apps)
    users = _units_by_name(services)

    def count(pred) -> str:
        return "%d of %d apps" % (sum(1 for a in all_apps if pred(a)), n) if n else "no app yet"

    def own_user(a):
        us = {(users.get(s["unit"]) or {}).get("user") for s in a.get("services") or []}
        return bool(us) and "root" not in us and None not in us

    def local_only(a):
        ls = [p for s in a.get("services") or [] for p in s.get("listens") or [] if p.get("proto") == "tcp"]
        return bool(ls) and all(p.get("scope") in ("localhost", "tailnet", "public") for p in ls)

    def in_opt(a):
        w = (a.get("version") or {}).get("repo") or a.get("workdir") or ""
        return w.startswith(("/opt/", "/srv/", "/var/lib/"))

    def via_serve(a):
        return any(p.get("proto") == "https" and not p.get("via") for p in a.get("reached") or [])

    def health(a):
        return (a.get("health") or {}).get("level") in ("ok", "warn")
    with_db = [a for a in all_apps if a.get("databases")]
    db_by_name = {d["name"]: d for d in ((dbs or {}).get("databases") or []) if not d.get("gone")}
    backed = sum(1 for a in with_db if all(collect_databases.has_backup(db_by_name.get(d["name"], {})) for d in a["databases"]))
    busy = busy_ports(services, nw)
    serve = serve_ports(nw)
    local, _ = free_app_ports(app_ports(apps), busy)
    tail = free_serve_ports(serve, busy)
    funnel = free_funnel_ports(serve)
    port = local[0] if local else "<port>"
    tport = tail[0] if tail else "<port>"
    backup_disk = (((host_view.get("snapshot") or {}).get("disks") or {}).get("backup") or {}).get("path")
    return [
        "**User and folder.** Run the app as its own system user without a login shell (`useradd --system --shell /usr/sbin/nologin app-new`); "
        "code in `/opt/app-new`, data in `/var/lib/app-new` (%s run as their own user; %s live under `/opt`, `/srv` or `/var/lib`)." % (count(own_user), count(in_opt)),
        "**Port.** Listen on `127.0.0.1` only, on a free local port (now `%s`), never on every interface (%s listen on localhost only)." % (port, count(local_only)),
        "**systemd unit.** `app-new.service` with `User=app-new`, `Restart=on-failure`, `ProtectSystem=strict`, `NoNewPrivileges=true`; "
        "secrets in an `EnvironmentFile=` under `/etc/app-new/` (mode 0600), never in an inline `Environment=` line.",
        "**Reach.** Tailnet only: `tailscale serve --bg --https=%s http://127.0.0.1:%s` (%s are reached through `tailscale serve`). "
        "Public only if it must be: Funnel ports free: %s." % (tport, port, count(via_serve), ", ".join(map(str, funnel)) or "none left"),
        "**Health.** Answer `GET /api/health` (or `/health`) with 200, so the board can check it (%s answer a health path)." % count(health),
        "**Database and backup.** SQLite under `/var/lib/app-new/`, and an `app-new-backup.timer` that copies it to %s "
        "(%d of %d apps with a database have a backup)." % (_c((backup_disk or "/mnt/backup") + "/app-new"), backed, len(with_db)),
        "**Tell the board.** Add `app-new` to `SDO_OWN_UNITS` in `/etc/smartdevops/smartdevops.env` and run `install.sh` again or restart "
        "SmartDevOps; add `uses` lines to `/etc/smartdevops/apps.conf` for outside services and a `health` line if the path differs.",
    ]


def house_rules(path: Path | None) -> list[dict]:
    """D80: the owner's own notes, split into paragraphs; masked later with everything else."""
    if path is None:
        return [{"note": "No house rules file."}]
    try:
        raw = path.read_bytes()
    except OSError:
        return [{"note": "Add your own rules (how you deploy, where alerts go) to `%s`; they appear here." % path}]
    cut = len(raw) > HOUSE_RULES_MAX
    text = raw[:HOUSE_RULES_MAX].decode("utf-8", "replace")
    paras = [p.strip() for p in text.replace("\r\n", "\n").split("\n\n") if p.strip()]
    out = [{"quote": p} for p in paras] or [{"note": "`%s` is empty." % path}]
    if cut:
        out.append({"note": "Cut at %d KB." % (HOUSE_RULES_MAX // 1024)})
    return out


def attention_items(host_view, sv, dbv, apv, nwv, lgv) -> list[dict]:
    """The overview's "Needs a look" items, in the same order."""
    items = list(host_view.get("attention") or [])
    if sv.get("snapshot"):
        items += collect_services.attention(sv)
    items += collect_network.attention(nwv) + collect_apps.attention(apv) + collect_databases.attention(dbv) + collect_logs.attention(lgv)
    return sorted(items, key=lambda i: {"bad": 0, "warn": 1}.get(i["level"], 2))


def sec_attention(items: list[dict]) -> list[dict]:
    if not items:
        return [{"p": "Nothing right now."}]
    return [{"ul": ["**%s** (%s%s)%s" % (i["title"], i.get("area") or "?", ", problem" if i["level"] == "bad" else "",
                                         (": " + i["why"]) if i.get("why") else "") for i in items]}]


ABOUT = [
    {"p": "Written by SmartDevOps from its own latest readings each time it is opened or downloaded. It reads nothing new "
          "and changes nothing on the Pi. Values that look secret are masked; environment values, keys and tokens are never read."},
    {"warn": PRIVACY + " Give it to an agent by pasting it, or from a private folder outside any repository."},
]


# ---- the document ---------------------------------------------------------------------------

def _mask_texts(obj: Any) -> Any:
    if isinstance(obj, str):
        return mask_log(obj)
    if isinstance(obj, list):
        return [_mask_texts(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _mask_texts(v) for k, v in obj.items()}
    return obj


def gather(store: Store, now: datetime) -> dict:
    """The latest views the handbook and the agent tools (AG-2) read."""
    return {"host": collect_host.overview(store, now=now), "services": collect_services.services_view(store, now=now),
            "databases": collect_databases.databases_view(store, now=now), "apps": collect_apps.apps_view(store, now=now),
            "network": collect_network.network_view(store, now=now), "logs": collect_logs.logs_view(store, now=now)}


def build(store: Store, handbook_file: Path | None = None, now: datetime | None = None) -> dict:
    now = now or utcnow()
    v = gather(store, now)
    host_view, sv, dbv, apv, nwv, lgv = v["host"], v["services"], v["databases"], v["apps"], v["network"], v["logs"]
    services, dbs, apps, nw = sv.get("snapshot"), dbv.get("snapshot"), apv.get("snapshot"), nwv.get("snapshot")
    items = attention_items(host_view, sv, dbv, apv, nwv, lgv)
    new_app = [{"p": "How the apps on this Pi are set up today, read from the sections above. Follow it unless there is a reason not to."},
               {"ol": checklist(apps, services, nw, host_view, dbs)},
               {"h3": "House rules (yours)"}] + house_rules(handbook_file)
    parts = {
        "summary": (sec_summary(host_view, nw), host_view.get("taken_at"), None),
        "apps": (sec_apps(apps, services), apv.get("taken_at"), len((apps or {}).get("apps") or []) if apps else None),
        "ports": (sec_ports(services, nw, apps), sv.get("taken_at"), None),
        "exposure": (sec_exposure(nw), nwv.get("taken_at"), len([e for e in (nw or {}).get("entries") or [] if not e.get("gone")]) if nw else None),
        "databases": (sec_databases(dbs), dbv.get("taken_at"), len([d for d in (dbs or {}).get("databases") or [] if not d.get("gone")]) if dbs else None),
        "host": (sec_host(apps), apv.get("taken_at"), len((apps or {}).get("host") or []) if apps else None),
        "new-app": (new_app, apv.get("taken_at"), None),
        "attention": (sec_attention(items), None, len(items)),
        "about": (ABOUT, None, None),
    }
    sections = []
    for sid, title in TITLES:
        blocks, as_of, count = parts[sid]
        sections.append({"id": sid, "title": title, "as_of": as_of, "count": count, "blocks": blocks})
    host_name = ((host_view.get("snapshot") or {}).get("host") or {}).get("name") or "pi"
    doc = {"written_at": iso(now), "host": host_name, "privacy": PRIVACY, "sections": sections}
    return _mask_texts(mask_obj(doc))


def _cell(text: Any) -> str:
    return str(text if text is not None else "—").replace("\r", " ").replace("\n", " ").replace("|", "\\|")


def to_markdown(doc: dict) -> str:
    lines = ["# Infrastructure handbook: %s" % doc.get("host"), "",
             "Written %s by SmartDevOps from its latest readings." % _hm(doc.get("written_at")), "",
             "> " + doc.get("privacy", PRIVACY), ""]
    for n, s in enumerate(doc["sections"], 1):
        lines += ["## %d. %s" % (n, s["title"]), ""]
        if s.get("as_of"):
            lines += ["As of the reading of %s." % _hm(s["as_of"]), ""]
        for b in s["blocks"]:
            if "h3" in b:
                lines += ["### " + b["h3"], ""]
            elif "p" in b:
                lines += [b["p"], ""]
            elif "note" in b:
                lines += ["_%s_" % b["note"], ""]
            elif "warn" in b:
                lines += ["**Note:** " + b["warn"], ""]
            elif "quote" in b:
                lines += ["> " + ln if ln else ">" for ln in b["quote"].split("\n")] + [""]
            elif "ul" in b:
                lines += ["- " + x for x in b["ul"]] + [""]
            elif "ol" in b:
                lines += ["%d. %s" % (i, x) for i, x in enumerate(b["ol"], 1)] + [""]
            elif "table" in b:
                head = b["table"]["head"]
                lines.append("| " + " | ".join(_cell(h) for h in head) + " |")
                lines.append("|" + "|".join("---" for _ in head) + "|")
                for row in b["table"]["rows"]:
                    lines.append("| " + " | ".join(_cell(c) for c in row) + " |")
                lines.append("")
    return "\n".join(lines).rstrip() + "\n"

"""GUIDE-1b (D125): every mark a page shows (a warning, a problem or a grey note) with its kind, subject and guidance.

Each page's API answer passes through one function here. It adds `marks` (a list) to every row that shows a
mark, and `page_marks` to the answer for marks that belong to the page itself (a failed reading, the line limit,
a tunnel that is down). A mark is `{"kind", "label", "level", "subject", "guide"}`; `level` is the guide's verdict
(now/soon/fine/info). Nothing is stored: the marks are made from the stored snapshot on each request.
"""
from __future__ import annotations

from . import guide as g
from .collect_databases import _db_kind, _db_subject


def mark(kind: str, label: str, subject: dict, page: str) -> dict:
    gd = g.guide_for(kind, subject, page)
    return {"kind": kind, "label": label, "subject": subject, "guide": gd,
            "level": gd["serious"]["level"] if gd else "soon"}


def _utc(ts: str | None) -> str | None:
    return ts[:16].replace("T", " ") + " UTC" if ts else None


def _add(row: dict, m: dict) -> None:
    row.setdefault("marks", []).append(m)


def _helper_errors(view: dict, errors: list, page: str) -> None:
    for e in errors:
        if e:
            view.setdefault("page_marks", []).append(mark("helper-error", str(e)[:160], {"page": page, "text": str(e)[:300]}, page))


# ---- Services (and its Timers tab) -----------------------------------------------------------

def services(view: dict) -> dict:
    snap = view.get("snapshot")
    if not snap:
        return view
    for u in snap.get("units") or []:
        u["marks"] = []
        if u.get("active") == "failed":
            _add(u, mark("unit-failed", "failed", {"unit": u["unit"]}, "services"))
        if u.get("restarts_24h"):
            _add(u, mark("unit-restarts", "%d restarts" % u["restarts_24h"], {"unit": u["unit"], "n": u["restarts_24h"]}, "services"))
    for t in snap.get("timers") or []:
        t["marks"] = []
        if not t.get("ok"):
            unit = t.get("service") or t.get("timer")
            kind = "backup-failed" if "backup" in str(unit).lower() else "unit-failed"
            _add(t, mark(kind, t.get("result") or "failed", {"unit": unit, "result": t.get("result")}, "services"))
    _helper_errors(view, ((snap.get("ports") or {}).get("errors") or []), "services")
    return view


# ---- Apps (and the Host page, which reads the same answer) ----------------------------------

def apps(view: dict) -> dict:
    snap = view.get("snapshot")
    if not snap:
        return view
    from .collect_apps import health_port
    by_name = {a["name"]: a for a in snap.get("apps") or []}
    for a in snap.get("apps") or []:
        a["marks"] = []
        h = a.get("health") or {}
        units = [s["unit"] for s in a.get("services") or []]
        for p in a.get("problems") or []:
            kind = p.get("kind") or "app-other"
            subject = {"app": a["name"], "services": units, "port": health_port(a.get("services") or []),
                       "status": h.get("status"), "path": h.get("path"), "ms": h.get("ms"),
                       "version": (a.get("version") or {}).get("text"),
                       "n": sum(s.get("restarts_24h") or 0 for s in a.get("services") or [])}
            _add(a, mark(kind, p["text"], subject, "apps"))
    for d in snap.get("deploys") or []:
        d["marks"] = []
        if d.get("restarted") is False:
            a = by_name.get(d["app"]) or {}
            _add(d, mark("app-not-restarted", "not restarted since", {"app": d["app"], "services": [s["unit"] for s in a.get("services") or []],
                                                                       "version": (a.get("version") or {}).get("text")}, "apps"))
    for x in snap.get("host") or []:
        x["marks"] = []
        if x.get("active") == "failed":
            _add(x, mark("unit-failed", "failed", {"unit": x["unit"]}, "host"))
        elif x.get("active") != "active" and x.get("enabled") == "enabled":
            _add(x, mark("host-not-running", "enabled but not running", {"unit": x["unit"], "label": x.get("label"), "active": x.get("active")}, "host"))
    _helper_errors(view, ((snap.get("helper") or {}).get("errors") or []) + (snap.get("conf_errors") or []), "apps")
    return view


# ---- Databases ------------------------------------------------------------------------------

def databases(view: dict) -> dict:
    snap = view.get("snapshot")
    if not snap:
        return view
    for d in snap.get("databases") or []:
        d["marks"] = []
        subj = _db_subject(d)
        if d.get("gone"):
            _add(d, mark("db-gone", "gone", {"db": d["name"], "since": _utc(d.get("gone_since"))}, "databases"))
            continue
        if d.get("new"):
            _add(d, mark("db-new", "new", subj, "databases"))
        err = d.get("error") or ""
        if d.get("exists") and err.startswith("changed while reading"):
            _add(d, mark("db-changed-while-reading", "next hour", subj, "databases"))
        elif d.get("exists") and err.startswith("not opened"):
            _add(d, mark("db-not-opened", "not opened", subj, "databases"))
        if d.get("integrity") == "too slow":
            _add(d, mark("db-too-slow", "too slow to check", subj, "databases"))
        for p in d.get("problems") or []:
            _add(d, mark(_db_kind(p), p, {**subj, "error": err[:200] or None}, "databases"))
        changed = [t["name"] for t in d.get("tables") or [] if t.get("changed_at")]
        if changed:
            _add(d, mark("db-column-changed", "structure changed", {"db": d["name"], "app": d.get("app"), "tables": changed[:8]}, "databases"))
    for c in snap.get("copies") or []:
        c["marks"] = []
        if str(c.get("kind") or "").startswith("leftover"):
            _add(c, mark("db-leftover", c["kind"], {"path": c.get("path"), "belongs_to": c.get("belongs_to")}, "databases"))
    _helper_errors(view, (snap.get("helper") or {}).get("errors") or [], "databases")
    return view


# ---- Network --------------------------------------------------------------------------------

def network(view: dict) -> dict:
    snap = view.get("snapshot")
    if not snap:
        return view
    for e in snap.get("entries") or []:
        e["marks"] = []
        if e.get("gone"):
            _add(e, mark("net-entry-gone", "gone", {"entry": e["entry"], "since": _utc(e.get("gone_since"))}, "network"))
            continue
        if e.get("new"):
            _add(e, mark("net-new-public", "NEW", {"entry": e["entry"], "app": e.get("app"), "kind_of_entry": e["kind"],
                                                  "port": e.get("port"), "target": e.get("target")}, "network"))
        if e["kind"] == "quick" and e.get("level") == "warn":
            _add(e, mark("net-quick-tunnel", "quick tunnel", {"app": e.get("app"), "port": e.get("target_port")}, "network"))
        elif e.get("level") == "bad":
            _add(e, mark("net-bypass", e.get("why") or "bypasses the proxy",
                         {"app": e.get("app"), "port": e.get("port"), "proto": e.get("proto"), "unit": e.get("unit")}, "network"))
        elif e.get("level") == "warn" and e["kind"] == "lan":
            _add(e, mark("net-lan-own", e.get("why") or "listens on the LAN",
                         {"app": e.get("app"), "port": e.get("port"), "proto": e.get("proto"), "unit": e.get("unit")}, "network"))
        a = e.get("answer") or {}
        if a.get("level") in ("bad", "warn"):
            label = "no answer" if a.get("status") is None else "%s%s" % (a["status"], " · %s ms" % a["ms"] if a.get("ms") else "")
            _add(e, mark("net-answer", label, {"entry": e["entry"], "app": e.get("app"), "port": e.get("target_port"), "status": a.get("status"),
                                               "ms": a.get("ms"), "path": a.get("path"), "unit": e.get("unit")}, "network"))
    t = snap.get("tunnel") or {}
    if t.get("state") == "down":
        view.setdefault("page_marks", []).append(mark("net-tunnel-down", "Cloudflare tunnel down", {"port": t.get("port")}, "network"))
    for o in snap.get("outside") or []:
        o["marks"] = []
        subj = {"app": o["app"], "name": o["name"], "host": o["host"], "port": o.get("port")}
        if o.get("error"):
            _add(o, mark("net-outside-error", o["error"], {**subj, "error": str(o["error"])[:200]}, "network"))
        elif o.get("level") == "warn":
            _add(o, mark("net-outside-not-seen", "not seen in 24 h", subj, "network"))
    errors = list((snap.get("helper") or {}).get("errors") or []) + list((snap.get("routes") or {}).get("errors") or [])
    looked_up = [o["host"] for o in snap.get("outside") or [] if o.get("error")]
    errors += [e for e in snap.get("uses_errors") or [] if not any(str(e).startswith(h) for h in looked_up)]   # shown on their row
    if snap.get("connections_ok") is False:
        errors.append("connections were not read (the ports helper reports an error)")
    _helper_errors(view, errors, "network")
    return view


# ---- Logs -----------------------------------------------------------------------------------

def logs(view: dict) -> dict:
    snap = view.get("snapshot")
    if not snap:
        return view
    for grp in snap.get("groups") or []:
        grp["marks"] = []
        if not grp.get("n24"):
            continue
        subj = {"unit": grp["unit"], "user_unit": grp.get("user_unit"), "app": grp.get("app"), "level": grp["level"],
                "message": (grp.get("message") or "")[:200], "n24": grp["n24"], "first_seen": grp.get("first_seen"),
                "new": grp.get("new"), "own": grp.get("kind") == "own"}
        _add(grp, mark("logs-group", "error" if grp["level"] == "err" else "warning", subj, "logs"))
    helper = snap.get("helper") or {}
    limit = list(helper.get("limit") or helper.get("truncated") or [])
    if limit:
        view.setdefault("page_marks", []).append(mark("logs-line-limit", "line limit reached", {"units": limit[:10]}, "logs"))
    errs = list(helper.get("errors") or [])
    if not helper.get("ok", True) and snap.get("read"):
        errs.append("the last logs reading failed; the groups shown are from the reading before")
    _helper_errors(view, errs, "logs")
    return view

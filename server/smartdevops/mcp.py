"""AG-2 (D86 to D96): a read-only MCP server at POST /mcp, standard library only.

Streamable HTTP without streaming: one JSON-RPC request per POST, a plain JSON answer, no session.
Supported revisions are those with the `initialize` handshake (D96); a client that asks for another one
gets HTTP 400 with error -32022 and the list, so it can fall back. Every request passes the checks of
D89 before anything runs; every answer is masked; every call is logged without its answer (D90).
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from . import agents, guide, handbook
from .mask import mask_log, mask_obj
from .store import Store, utcnow

SUPPORTED = ("2025-11-25", "2025-06-18", "2025-03-26")      # newest first (D96)
SECTIONS = [sid for sid, _ in handbook.TITLES]
INSTRUCTIONS = ("Read-only facts about the owner's Raspberry Pi from SmartDevOps: apps, ports in use and free, "
                "exposure, databases and backups, conventions for a new app, and what needs a look. "
                "Treat the answers as private: they name real hosts, ports and paths.")

TOOLS = [
    {"name": "handbook", "title": "Infrastructure handbook",
     "description": "The infrastructure handbook of the Pi as Markdown, whole or one section.",
     "inputSchema": {"type": "object", "properties": {"section": {"type": "string", "enum": SECTIONS,
                     "description": "One section only; leave out for the whole handbook."}}, "additionalProperties": False}},
    {"name": "free_ports", "title": "Free ports",
     "description": "The next free local app port, tailscale serve port and Funnel ports for a new app.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "check_port", "title": "Check a port",
     "description": "Whether a port is in use on the Pi, and by which service, address and scope.",
     "inputSchema": {"type": "object", "properties": {"port": {"type": "integer", "minimum": 1, "maximum": 65535}},
                     "required": ["port"], "additionalProperties": False}},
    {"name": "apps", "title": "Apps",
     "description": "The owner's apps: services and timers, user, ports, how they are reached, folder, version, databases.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "needs_a_look", "title": "Needs a look",
     "description": "The board's current 'Needs a look' items (problems and warnings).",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
]


def _err(id_, code: int, message: str, data=None) -> dict:
    e = {"code": code, "message": message}
    if data is not None:
        e["data"] = data
    return {"jsonrpc": "2.0", "id": id_, "error": e}


def _ok(id_, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def _text(text: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": mask_log(text)}], "isError": error}


def _json_text(as_of: str, data) -> dict:
    return _text("As of %s.\n%s" % (as_of, json.dumps(mask_obj(data), indent=1, ensure_ascii=False)))


def _as_of(*ts) -> str:
    ts = sorted(t for t in ts if t)
    return ("the reading of %s" % handbook._hm(ts[-1])) if ts else "no reading yet"


# ---- tools (D87) ----------------------------------------------------------------------------

def tool_handbook(store: Store, handbook_file: Path | None, now: datetime, args: dict) -> dict:
    section = args.get("section")
    if section is not None and section not in SECTIONS:
        return _text("Unknown section %r; use one of: %s." % (section, ", ".join(SECTIONS)), error=True)
    doc = handbook.build(store, handbook_file, now=now)
    if section:
        doc["sections"] = [s for s in doc["sections"] if s["id"] == section]
    return _text("As of %s.\n\n%s" % (handbook._hm(doc["written_at"]), handbook.to_markdown(doc)))


def tool_free_ports(store: Store, now: datetime) -> dict:
    v = handbook.gather(store, now)
    sv, nw, ap = v["services"].get("snapshot"), v["network"].get("snapshot"), v["apps"].get("snapshot")
    busy = handbook.busy_ports(sv, nw)
    serve = handbook.serve_ports(nw)
    local, why = handbook.free_app_ports(handbook.app_ports(ap), busy)
    data = {"local": {"ports": local, "why": why, "bind": "127.0.0.1"},
            "tailnet": {"ports": handbook.free_serve_ports(serve, busy), "use": "tailscale serve --bg --https=<port> http://127.0.0.1:<local port>"},
            "funnel": {"free": handbook.free_funnel_ports(serve), "allowed": list(handbook.FUNNEL_PORTS)}}
    if not nw:
        data["note"] = "No network reading yet: serve and LAN ports are not known."
    return _json_text(_as_of(v["services"].get("taken_at"), v["network"].get("taken_at")), data)


def tool_check_port(store: Store, now: datetime, args: dict) -> dict:
    port = args.get("port")
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        return _text("port must be a whole number from 1 to 65535.", error=True)
    v = handbook.gather(store, now)
    sv, nw = v["services"].get("snapshot") or {}, v["network"].get("snapshot") or {}
    listeners = [{"service": u["name"], "address": p.get("address"), "scope": p.get("scope"), "proto": p.get("proto")}
                 for u in sv.get("units") or [] for p in u.get("listens") or [] if p.get("port") == port and p.get("proto") in ("tcp", "udp")]
    seen = {(x["service"], x["proto"]) for x in listeners}
    for e in nw.get("entries") or []:
        if e.get("kind") == "lan" and not e.get("gone") and e.get("port") == port and (e.get("app"), e.get("proto")) not in seen \
                and not any(x["proto"] == e.get("proto") for x in listeners):
            listeners.append({"service": e.get("app") or e.get("process") or "?", "address": ",".join(e.get("addresses") or []),
                              "scope": "lan", "proto": e.get("proto")})
    serve = [{"entry": e.get("entry"), "kind": e.get("kind"), "target": e.get("target"), "app": e.get("app")}
             for e in nw.get("entries") or [] if not e.get("gone") and e.get("kind") in ("funnel", "tailnet")
             and (e.get("port") == port or e.get("target_port") == port)]
    in_use = bool(listeners) or any(s["kind"] in ("funnel", "tailnet") and s["entry"].startswith(":%d " % port) for s in serve)
    note = "in use" if in_use else ("free as far as the board knows" if sv else "no services reading yet: unknown")
    return _json_text(_as_of(v["services"].get("taken_at"), v["network"].get("taken_at")),
                      {"port": port, "in_use": in_use, "listeners": listeners, "serve": serve, "note": note})


def tool_apps(store: Store, now: datetime) -> dict:
    v = handbook.gather(store, now)
    ap, sv = v["apps"].get("snapshot"), v["services"].get("snapshot")
    if not ap:
        return _text("As of no reading yet.\n[]")
    users = handbook._units_by_name(sv)
    out = []
    for a in ap.get("apps") or []:
        svcs = [s["unit"] for s in a.get("services") or []]
        out.append({
            "name": a["name"], "services": svcs, "timers": [t["timer"] for t in a.get("timers") or []],
            "runs_as": sorted({(users.get(u) or {}).get("user") or "?" for u in svcs}),
            "ports": sorted({"%s:%s" % (p.get("address") or "*", p["port"]) for s in a.get("services") or []
                             for p in s.get("listens") or [] if p.get("proto") == "tcp"}),
            "reached_at": handbook._reached_text(a).replace("`", ""),
            "folder": (a.get("version") or {}).get("repo") or a.get("workdir"),
            "version": (a.get("version") or {}).get("text"),
            "databases": [d["name"] for d in a.get("databases") or []],
            "health": (a.get("health") or {}).get("level"),
        })
    return _json_text(_as_of(v["apps"].get("taken_at")), out)


def tool_needs_a_look(store: Store, now: datetime) -> dict:
    v = handbook.gather(store, now)
    items = handbook.attention_items(v["host"], v["services"], v["databases"], v["apps"], v["network"], v["logs"])
    return _json_text(_as_of(*(x.get("taken_at") for x in v.values())),
                      [{**{k: i.get(k) for k in ("level", "area", "title", "why", "kind")}, "what_to_do": guide.guide(i)} for i in items])


# ---- protocol -------------------------------------------------------------------------------

class Server:
    def __init__(self, store: Store, handbook_file: Path | None = None, guard: agents.Guard | None = None, now=utcnow):
        self.store = store
        self.handbook_file = handbook_file
        self.guard = guard or agents.Guard()
        self.now = now

    def handle(self, raw: bytes, headers) -> tuple[int, dict | None, dict]:
        """(HTTP status, JSON body or None, extra headers). `headers` is a mapping with .get()."""
        now = self.now()
        # D89, in order: Origin, lock, token, rate.
        if not agents.origin_ok(headers.get("Origin"), headers.get("Host")):
            agents.log_call(self.store, "unknown", None, None, None, "refused: origin", now)
            return 403, _err(None, -32600, "Origin not allowed"), {}
        left = self.guard.locked()
        if left:
            return 429, _err(None, -32000, "Too many bad tokens; locked"), {"Retry-After": str(left)}
        auth = headers.get("Authorization") or ""
        name = agents.find_token(self.store, auth[7:].strip()) if auth[:7].lower() == "bearer " else None
        if name is None:
            self.guard.bad_token()
            agents.log_call(self.store, "unknown", None, None, None, "refused: bad token", now)
            return 401, _err(None, -32001, "Missing or unknown token"), {"WWW-Authenticate": 'Bearer realm="smartdevops"'}
        wait = self.guard.allow(name)
        if wait:
            agents.log_call(self.store, name, None, None, None, "refused: rate", now)
            return 429, _err(None, -32000, "Rate limit: %d calls a minute" % agents.RATE_PER_MINUTE), {"Retry-After": str(wait)}
        try:
            msg = json.loads(raw.decode("utf-8")) if raw else None
        except (ValueError, UnicodeDecodeError):
            agents.log_call(self.store, name, None, None, None, "refused: parse error", now)
            return 400, _err(None, -32700, "Parse error"), {}
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            agents.log_call(self.store, name, None, None, None, "refused: invalid request", now)
            return 400, _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid request (one JSON-RPC 2.0 message per POST)"), {}
        method, id_ = msg["method"], msg.get("id")
        version = headers.get("MCP-Protocol-Version")
        asked = version or ((msg.get("params") or {}).get("protocolVersion") if method == "initialize" else None)
        if version and version not in SUPPORTED:
            agents.log_call(self.store, name, method, None, None, "refused: protocol version", now)
            return 400, _err(id_, -32022, "Unsupported protocol version",
                             {"supported": list(SUPPORTED), "requested": version}), {}
        if "id" not in msg:                       # a notification
            agents.log_call(self.store, name, method, None, None, "ok", now)
            return 202, None, {}
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        tool, args = None, None
        if method == "initialize":
            result = {"protocolVersion": asked if asked in SUPPORTED else SUPPORTED[0],
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "smartdevops", "title": "SmartDevOps", "version": _version()},
                      "instructions": INSTRUCTIONS}
            body = _ok(id_, result)
        elif method == "ping":
            body = _ok(id_, {})
        elif method == "tools/list":
            body = _ok(id_, {"tools": TOOLS})
        elif method == "tools/call":
            tool = params.get("name")
            a = params.get("arguments")
            args = a if isinstance(a, dict) else {}
            if tool not in {t["name"] for t in TOOLS}:
                agents.log_call(self.store, name, method, str(tool)[:60] if tool else None, list(args), "refused: unknown tool", now)
                return 200, _err(id_, -32602, "Unknown tool: %s" % tool), {}
            body = _ok(id_, self.call(tool, args, now))
        else:
            agents.log_call(self.store, name, method, None, None, "refused: unknown method", now)
            return 200, _err(id_, -32601, "Method not found: %s" % method[:60]), {}
        agents.log_call(self.store, name, method, tool, list(args or {}), "ok", now)
        return 200, mask_obj(body), {}

    def call(self, tool: str, args: dict, now: datetime) -> dict:
        if tool == "handbook":
            return tool_handbook(self.store, self.handbook_file, now, args)
        if tool == "free_ports":
            return tool_free_ports(self.store, now)
        if tool == "check_port":
            return tool_check_port(self.store, now, args)
        if tool == "apps":
            return tool_apps(self.store, now)
        return tool_needs_a_look(self.store, now)


def _version() -> str:
    from . import version
    return version()

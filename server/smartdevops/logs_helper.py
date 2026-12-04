"""Root-only logs helper (S6, D61 to D66): errors and warnings of the last 24 hours from the journal.

Runs as `smartdevops-logs.service` (root, oneshot), about hourly and when the app asks for a refresh.
It runs two allow-listed `journalctl` calls (LOGS_ALLOWED in run.py) that return only time, priority,
unit, identifier, message and transport, groups repeated messages, masks the text and writes one JSON
file that the app may read. Only that masked result leaves root.

Your services come from the `SDO_OWN_UNITS=` line of the app's env file; every other line of that file
is skipped unread and nothing of it is stored or logged.

    python3 -m smartdevops.logs_helper            (writes $SDO_LOGS_DIR/logs.json)
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from .mask import mask_log
from .ports_helper import write_atomic
from .run import LOG_LINES, LOGS_ALLOWED, UNIT_NAME, CommandFailed, CommandNotAllowed, Runner
from .store import iso, utcnow

ENV_FILE = Path("/etc/smartdevops/smartdevops.env")
MAX_OWN_UNITS = 30
MAX_GROUPS = 300
MAX_TEXT = 2048
MAX_MESSAGE = 300
MAX_TRACE_LINES = 30
TRACE_GAP_US = 1_000_000
RECENT = 5

TRACE_START = "Traceback (most recent call last):"
ERROR_WORD = re.compile(r"(?<![A-Za-z])(ERROR|CRITICAL)(?![A-Za-z])")
WARN_WORD = re.compile(r"(?<![A-Za-z])(WARNING|WARN)(?![A-Za-z])")
PRIO_NAME = {0: "emerg", 1: "alert", 2: "crit", 3: "err", 4: "warning"}
USER_MANAGER = re.compile(r"user@\d{1,10}\.service")
# D74: a user unit may be any unit type the user manager runs; init.scope is the manager itself.
USER_UNIT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9@_.:\\-]{0,190}\.(?:service|scope|socket|timer|target)")

# Grouping (D64): parts that change between repeats of one message.
NORMALIZE = (
    (re.compile(r"(?:/[\w.@+-]+){2,}/?"), "<path>"),
    (re.compile(r"\b(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}\b"), "<ip>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d{1,5})?\b"), "<ip>"),
    (re.compile(r"\b(?:(?=[0-9A-Fa-f]*[0-9])[0-9A-Fa-f]{6,}|[0-9A-Fa-f]{8,})\b"), "<id>"),
    (re.compile(r"\d+"), "<n>"),
)


def own_units_from_env(path: Path = ENV_FILE) -> list[str]:
    """Only the SDO_OWN_UNITS line; every other line is skipped without being kept."""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    value = ""
    for line in lines:
        s = line.strip()
        if s.startswith("export "):
            s = s[7:].lstrip()
        if s.startswith("SDO_OWN_UNITS="):
            value = s.split("=", 1)[1].strip().strip("\"'")
    out = []
    for name in value.split(","):
        name = name.strip()
        if not name:
            continue
        if not name.endswith(".service"):
            name += ".service"
        if re.fullmatch(UNIT_NAME, name) and name not in out:
            out.append(name)
    return out[:MAX_OWN_UNITS]


def _message(v) -> str:
    if isinstance(v, list):          # journald sends non-UTF-8 messages as a byte array
        try:
            return bytes(x for x in v if isinstance(x, int) and 0 <= x < 256).decode("utf-8", "replace")
        except ValueError:
            return ""
    return v if isinstance(v, str) else ""


def _user_unit_ok(v) -> bool:
    return isinstance(v, str) and v != "init.scope" and bool(USER_UNIT_NAME.fullmatch(v))


def user_unit_of(d: dict) -> str | None:
    """D72, D74: the writing process's own user unit, else the unit the user manager reports on."""
    for key in ("_SYSTEMD_USER_UNIT", "USER_UNIT"):
        if _user_unit_ok(d.get(key)):
            return d[key]
    return None


def parse_journal(text: str) -> list[dict]:
    """journalctl -o json lines -> [{cursor, us, prio, unit, msg}]; unknown fields are dropped here."""
    out = []
    for line in text.splitlines():
        try:
            d = json.loads(line)
            us = int(d["__REALTIME_TIMESTAMP"])
        except (ValueError, KeyError, TypeError):
            continue
        try:
            prio = int(d.get("PRIORITY", 6))
        except (TypeError, ValueError):
            prio = 6
        if d.get("_TRANSPORT") == "kernel":
            unit = "kernel"
        else:
            unit = d.get("_SYSTEMD_UNIT") or d.get("SYSLOG_IDENTIFIER") or "other"
        unit = str(unit)[:200]
        # D72: a line of a user service is listed under its user manager and that service.
        user_unit = user_unit_of(d) if USER_MANAGER.fullmatch(unit) else None
        out.append({"cursor": str(d.get("__CURSOR", "")), "us": us, "prio": prio, "unit": unit, "user_unit": user_unit,
                    "msg": _message(d.get("MESSAGE")).rstrip()})
    return out


def classify(rec: dict, own: set[str]) -> tuple[str, str] | None:
    """(level, why) or None (D62, D63)."""
    if rec["prio"] <= 3:
        return "err", "priority %d (%s)" % (rec["prio"], PRIO_NAME[rec["prio"]])
    if rec["prio"] == 4:
        return "warn", "priority 4 (warning)"
    if rec["unit"] not in own:
        return None
    head = rec["msg"][:80]
    if rec["msg"].startswith(TRACE_START):
        return "err", "priority %d; the line starts a Python traceback" % rec["prio"]
    if ERROR_WORD.search(head):
        return "err", "priority %d; the line has the level word %s" % (rec["prio"], ERROR_WORD.search(head).group(1))
    if WARN_WORD.search(head):
        return "warn", "priority %d; the line has the level word %s" % (rec["prio"], WARN_WORD.search(head).group(1))
    return None


def entries(records: list[dict], own: set[str]) -> list[dict]:
    """Classified entries in time order; a traceback and the lines that follow it form one entry (D64)."""
    recs = sorted(records, key=lambda r: r["us"])
    out = []
    used = set()
    for i, r in enumerate(recs):
        if i in used:
            continue
        c = classify(r, own)
        if c is None:
            continue
        lines = [r["msg"]]
        if r["msg"].startswith(TRACE_START):
            last_us = r["us"]
            j = i + 1
            while j < len(recs) and len(lines) < MAX_TRACE_LINES:
                n = recs[j]
                if n["unit"] != r["unit"] or n.get("user_unit") != r.get("user_unit"):
                    j += 1
                    if j - i > 4 * MAX_TRACE_LINES:
                        break
                    continue
                if n["us"] - last_us > TRACE_GAP_US:
                    break
                lines.append(n["msg"])
                used.add(j)
                last_us = n["us"]
                j += 1
                if n["msg"] and not n["msg"][:1].isspace() and not n["msg"].startswith(("During handling", "The above exception")):
                    break        # the exception line ends the traceback
        out.append({"unit": r["unit"], "user_unit": r.get("user_unit"), "us": r["us"], "level": c[0], "why": c[1], "lines": lines})
    return out


def normalize(message: str) -> str:
    s = message
    for rx, rep in NORMALIZE:
        s = rx.sub(rep, s)
    return s[:MAX_MESSAGE]


def _hour(us: int) -> str:
    return datetime.fromtimestamp(us / 1e6, tz=timezone.utc).strftime("%Y-%m-%dT%H")


def _iso(us: int) -> str:
    return iso(datetime.fromtimestamp(us / 1e6, tz=timezone.utc))


def group(items: list[dict]) -> list[dict]:
    """Masked groups: one per unit, level and message with numbers, addresses, ids and paths ignored."""
    groups: dict[str, dict] = {}
    for e in items:
        lines = [mask_log(x) for x in e["lines"]]
        message = (lines[-1] if len(lines) > 1 else lines[0]).strip()[:MAX_MESSAGE] or "(empty message)"
        uu = e.get("user_unit")
        gid = hashlib.sha1(("%s|%s|%s%s" % (e["unit"], e["level"], normalize(message), "|" + uu if uu else "")).encode()).hexdigest()[:12]
        g = groups.get(gid)
        if g is None:
            g = groups[gid] = {"id": gid, "unit": e["unit"], "user_unit": uu, "level": e["level"], "why": e["why"], "message": message,
                               "count": 0, "first": e["us"], "last": e["us"], "hours": {}, "recent": [], "text": ""}
        g["count"] += 1
        h = _hour(e["us"])
        g["hours"][h] = g["hours"].get(h, 0) + 1
        g["first"] = min(g["first"], e["us"])
        if e["us"] >= g["last"]:
            g["last"], g["message"], g["why"] = e["us"], message, e["why"]
            g["text"] = "\n".join(lines)[:MAX_TEXT]
        g["recent"].append(e["us"])
    out = []
    for g in groups.values():
        g["recent"] = [_iso(u) for u in sorted(g["recent"], reverse=True)[:RECENT]]
        g["first"], g["last"] = _iso(g["first"]), _iso(g["last"])
        out.append(g)
    out.sort(key=lambda g: (g["level"] != "err", -g["count"]))
    return out[:MAX_GROUPS]


def collect(runner: Runner, env_file: Path = ENV_FILE) -> dict:
    own = own_units_from_env(env_file)
    result = {"written_at": iso(utcnow()), "own_units": own, "groups": None, "lines": 0, "limit": [], "errors": []}
    records: dict[str, dict] = {}
    calls = [("logs-all", [])] + [("logs-unit", ["--unit=" + u]) for u in own]
    ok = False
    for name, args in calls:
        try:
            res = runner.run(name, args)
        except (CommandFailed, CommandNotAllowed) as exc:
            result["errors"].append(str(exc))
            continue
        if res.returncode != 0:
            result["errors"].append("%s%s exited %d" % (name, " " + args[0][7:] if args else "", res.returncode))
            continue
        ok = ok or name == "logs-all"
        parsed = parse_journal(res.stdout)
        # D71: a call that returns as many lines as its limit, or is cut at the output cap, may have missed older lines.
        if res.truncated or len(parsed) >= LOG_LINES:
            result["limit"].append(args[0][7:] if args else "all units")
        for r in parsed:
            key = r["cursor"] or "%s|%s|%s" % (r["us"], r["unit"], r["msg"][:50])
            records.setdefault(key, r)
    result["lines"] = len(records)
    if ok:
        result["groups"] = group(entries(list(records.values()), set(own)))
    return result


def main() -> int:
    out_dir = Path(os.environ.get("SDO_LOGS_DIR", "/var/lib/smartdevops-logs"))
    env_file = Path(os.environ.get("SDO_ENV_FILE", "") or ENV_FILE)
    data = collect(Runner(LOGS_ALLOWED), env_file=env_file)
    write_atomic(out_dir / "logs.json", data)
    groups = data["groups"] or []
    # Counts only: no message text is printed to the journal.
    print("logs.json: %d lines read, %d groups (%d error, %d warning), %d own services%s%s" % (
        data["lines"], len(groups), sum(1 for g in groups if g["level"] == "err"),
        sum(1 for g in groups if g["level"] == "warn"), len(data["own_units"]),
        (", line limit reached: " + ", ".join(data["limit"])) if data["limit"] else "",
        (", errors: " + "; ".join(data["errors"])) if data["errors"] else ""))
    return 0 if data["groups"] is not None else 1


if __name__ == "__main__":
    sys.exit(main())

"""Collector `services` (S2, US2): systemd services, restarts, memory, timers and their ports.

Non-root. Reads systemd through the allow-listed `systemctl` calls in run.py with a fixed property
list, and the ports file written by the root helper (ports_helper.py). Runs about hourly and on
Refresh (D26). No property outside SERVICE_PROPERTIES is ever asked for (unit settings may hold secrets).
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .collect_host import parse_show, parse_systemd_time, parse_unit_list
from .mask import mask_obj
from .run import UNIT_NAME, CommandFailed, CommandNotAllowed, Runner
from .store import Store, iso, utcnow

INTERVAL_SECONDS = 3600
REFRESH_MIN_SECONDS = 30
KEEP_DAYS = 30
BATCH = 100
RESTART_WARN_24H = 3

log = logging.getLogger("smartdevops.services")


def parse_show_blocks(out: str) -> list[dict]:
    """`systemctl show` for several units prints one block per unit, separated by a blank line."""
    blocks, cur = [], []
    for line in out.splitlines():
        if not line.strip():
            if cur:
                blocks.append(parse_show("\n".join(cur)))
                cur = []
        else:
            cur.append(line)
    if cur:
        blocks.append(parse_show("\n".join(cur)))
    return blocks


def parse_list_units(out: str) -> list[dict]:
    rows = []
    for line in out.splitlines():
        parts = line.lstrip("●* ").split(None, 4)
        if len(parts) >= 4 and parts[0].endswith(".service"):
            rows.append({"unit": parts[0], "load": parts[1], "active": parts[2], "sub": parts[3]})
    return rows


def parse_timers(out: str) -> list[dict]:
    """`systemctl list-timers --all --plain --no-legend`: NEXT LEFT LAST PASSED UNIT ACTIVATES.

    NEXT and LAST are 'Thu 2026-12-04 03:10:00 CET' or '-', LEFT and PASSED are free text; the last two
    columns are always the unit names, so the line is read from the right.
    """
    rows = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[-2].endswith(".timer"):
            continue
        timer, service = parts[-2], parts[-1]
        rest = line[: line.rfind(timer)].strip()
        nxt = _first_time(rest)
        last = _last_time(rest)
        rows.append({"timer": timer, "service": service,
                     "next_at": iso(nxt) if nxt else None, "last_at": iso(last) if last else None})
    return rows


_TS = r"\w{3} \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \S+"


def _first_time(text: str):
    import re
    m = re.match(r"\s*(%s)" % _TS, text)
    return parse_systemd_time(m.group(1)) if m else None


def _last_time(text: str):
    import re
    found = re.findall(_TS, text)
    if text.strip().startswith("-"):
        return parse_systemd_time(found[0]) if found else None
    return parse_systemd_time(found[1]) if len(found) > 1 else None


def _int(v: str | None) -> int | None:
    try:
        n = int(v)  # systemd prints a huge number for "not available"
    except (TypeError, ValueError):
        return None
    return None if n >= 2 ** 63 - 1 or n < 0 else n


@dataclass
class ServicesCollector:
    store: Store
    runner: Runner = field(default_factory=Runner)
    own_units: tuple[str, ...] = ()
    ports_file: Path = Path("/var/lib/smartdevops-ports/ports.json")
    ports_request: Path | None = None
    now: Callable[[], datetime] = utcnow
    monotonic: Callable[[], float] = time.monotonic
    last_run: float = 0.0

    def __post_init__(self):
        self.lock = threading.Lock()

    def _cmd(self, name: str, args=()) -> str | None:
        try:
            res = self.runner.run(name, args)
        except (CommandFailed, CommandNotAllowed) as exc:
            log.warning("%s: %s", name, exc)
            return None
        return res.stdout if res.returncode == 0 else None

    def _show(self, units: list[str]) -> dict[str, dict]:
        props = {}
        skipped = [u for u in units if not re.fullmatch(UNIT_NAME, u)]
        if skipped:   # one odd name must not make the runner refuse the whole batch
            log.warning("skipping %d unit names the allow-list does not accept", len(skipped))
        units = [u for u in units if re.fullmatch(UNIT_NAME, u)]
        for i in range(0, len(units), BATCH):
            out = self._cmd("service-show", units[i:i + BATCH])
            for block in parse_show_blocks(out or ""):
                if block.get("Id"):
                    props[block["Id"]] = block
        return props

    def read_ports(self) -> dict:
        try:
            data = json.loads(self.ports_file.read_text(encoding="utf-8"))
            age = (self.now() - datetime.strptime(data["written_at"], "%Y-%m-%dT%H:%M:%SZ")
                   .replace(tzinfo=timezone.utc)).total_seconds()
            data["age_s"] = int(age)
            data["ok"] = data.get("sockets") is not None
            return data
        except (OSError, ValueError, KeyError, TypeError):
            return {"ok": False, "sockets": None, "serve": None, "cron": {}, "age_s": None,
                    "errors": ["ports file missing or unreadable"]}

    def collect(self) -> dict:
        listed = parse_list_units(self._cmd("service-units") or "")
        own = {u + ".service" for u in self.own_units}
        wanted = sorted({r["unit"] for r in listed
                         if r["load"] == "loaded" and (r["active"] in ("active", "failed", "activating", "reloading")
                                                       or r["unit"] in own)} | own)
        props = self._show(wanted)
        timers = parse_timers(self._cmd("timers") or "")
        timer_services = sorted({t["service"] for t in timers if t["service"].endswith(".service")})
        tprops = self._show([s for s in timer_services if s not in props])
        ports = self.read_ports()

        by_unit: dict[str, list] = {}
        serve_by_port: dict[int, list] = {}
        for e in ports.get("serve") or []:
            if e.get("target_port"):
                serve_by_port.setdefault(e["target_port"], []).append(e)
        for s in ports.get("sockets") or []:
            if s.get("unit"):
                entry = {"proto": s["proto"], "address": s["address"], "port": s["port"], "scope": s["scope"]}
                by_unit.setdefault(s["unit"], []).append(entry)
                if s["scope"] == "localhost":
                    for e in serve_by_port.get(s["port"], []):
                        served = {"proto": "https", "address": "", "port": e["https_port"],
                                  "scope": "public" if e["funnel"] else "tailnet"}
                        if served not in by_unit[s["unit"]]:   # 127.0.0.1 and ::1 share one serve entry
                            by_unit[s["unit"]].append(served)

        units = []
        for name in wanted:
            p = props.get(name, {})
            started = parse_systemd_time(p.get("ActiveEnterTimestamp", ""))
            ended = parse_systemd_time(p.get("ExecMainExitTimestamp", ""))
            units.append({
                "unit": name,
                "name": name.removesuffix(".service"),
                "description": p.get("Description") or "",
                "own": name in own,
                "load": p.get("LoadState"),
                "active": p.get("ActiveState"),
                "sub": p.get("SubState"),
                "since": iso(started) if started else None,
                "restarts": _int(p.get("NRestarts")),
                "memory": _int(p.get("MemoryCurrent")),
                "memory_peak": _int(p.get("MemoryPeak")),
                "user": p.get("User") or "root",
                "restart_policy": p.get("Restart"),
                "result": p.get("Result"),
                "exit_status": _int(p.get("ExecMainStatus")),
                "exited_at": iso(ended) if ended else None,
                "unit_file": p.get("FragmentPath") or None,
                "enabled": p.get("UnitFileState") or None,
                "workdir": (p.get("WorkingDirectory") or "").lstrip("-!") if (p.get("WorkingDirectory") or "").lstrip("-!").startswith("/") else None,
                "listens": sorted(by_unit.get(name, []), key=lambda x: (x["scope"] != "public", x["port"])),
            })
        timer_rows = []
        for t in timers:
            p = props.get(t["service"]) or tprops.get(t["service"]) or {}
            timer_rows.append({**t, "result": p.get("Result"), "ok": p.get("Result") in (None, "", "success")})
        return {
            "units": units,
            "timers": timer_rows,
            "cron": ports.get("cron") or {},
            "ports": {"ok": ports.get("ok"), "age_s": ports.get("age_s"), "errors": ports.get("errors") or []},
        }

    def run_once(self) -> dict:
        snap = mask_obj(self.collect())
        taken = iso(self.now())
        cutoff = iso(self.now() - timedelta(days=KEEP_DAYS))
        samples = [(taken, "restarts:" + u["unit"], float(u["restarts"])) for u in snap["units"]
                   if u["restarts"] is not None]
        with self.store.lock:
            conn = self.store.open()
            try:
                cur = conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'services', ?)",
                                   (taken, json.dumps(snap, separators=(",", ":"))))
                conn.executemany("INSERT INTO sample (taken_at, metric, value) VALUES (?, ?, ?)", samples)
                conn.execute("DELETE FROM sample WHERE taken_at < ?", (cutoff,))
                conn.execute("DELETE FROM snapshot WHERE kind = 'services' AND id < ?", (cur.lastrowid,))
                conn.commit()
            finally:
                conn.close()
        return snap

    def request_ports(self) -> bool:
        """Ask the root helper for a fresh ports file (a .path unit watches this file)."""
        if not self.ports_request:
            return False
        try:
            self.ports_request.write_text(iso(self.now()) + "\n", encoding="utf-8")
            return True
        except OSError as exc:
            log.warning("could not request a ports run: %s", exc)
            return False

    def refresh(self, request_ports: bool = False) -> bool:
        with self.lock:
            if self.last_run and self.monotonic() - self.last_run < REFRESH_MIN_SECONDS:
                return False
            if request_ports:
                self.request_ports()
            self.run_once()
            self.last_run = self.monotonic()
            return True

    def start(self) -> threading.Thread:
        def loop():
            while True:
                try:
                    self.refresh()
                except Exception:
                    log.exception("services collection failed")
                time.sleep(INTERVAL_SECONDS)

        t = threading.Thread(target=loop, name="collect-services", daemon=True)
        t.start()
        return t


# ---- reading for the API --------------------------------------------------------------------

def restarts_24h(store: Store, now: datetime) -> dict[str, int]:
    """Increase of NRestarts over the last 24 hours per unit (a drop means the unit or the Pi restarted)."""
    since = iso(now - timedelta(hours=24))
    out: dict[str, int] = {}
    conn = store.open()
    try:
        rows = conn.execute(
            "SELECT metric, value FROM sample WHERE metric LIKE 'restarts:%' AND taken_at >= ? ORDER BY taken_at",
            (since,)).fetchall()
    finally:
        conn.close()
    last: dict[str, float] = {}
    for metric, value in rows:
        unit = metric.split(":", 1)[1]
        if unit in last and value > last[unit]:
            out[unit] = out.get(unit, 0) + int(value - last[unit])
        last[unit] = value
        out.setdefault(unit, 0)
    return out


def services_view(store: Store, now: datetime | None = None) -> dict:
    now = now or utcnow()
    conn = store.open()
    try:
        row = conn.execute("SELECT taken_at, json FROM snapshot WHERE kind = 'services' ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    if not row:
        return {"snapshot": None}
    snap = json.loads(row[1])
    r24 = restarts_24h(store, now)
    for u in snap["units"]:
        u["restarts_24h"] = r24.get(u["unit"], 0)
    taken = datetime.strptime(row[0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    units = snap["units"]
    return {
        "snapshot": snap,
        "taken_at": row[0],
        "age_s": int((now - taken).total_seconds()),
        "counts": {
            "running": sum(1 for u in units if u["active"] == "active"),
            "own": sum(1 for u in units if u["own"]),
            "failed": sum(1 for u in units if u["active"] == "failed"),
            "restarts_24h": sum(u["restarts_24h"] for u in units),
            "timers": len(snap["timers"]),
            "lan": sum(1 for u in units if any(p["scope"] in ("all", "lan") for p in u["listens"])),
        },
    }


def attention(view: dict) -> list[dict]:
    """Extra 'Needs a look' items for the overview (brief rule 9): units with 3 or more restarts in 24 h.

    Failed units already come from S1. Failed timers show up there too, as their service is failed.
    A missing ports file is shown on the Services page only (exposure warnings are S5)."""
    items = []
    snap = view.get("snapshot")
    if not snap:
        return items
    for u in snap["units"]:
        if u.get("restarts_24h", 0) >= RESTART_WARN_24H:
            items.append({"level": "warn", "area": "Services", "title": "%s restarted %d times in 24 h" % (u["name"], u["restarts_24h"]),
                          "why": "restart policy: %s" % (u.get("restart_policy") or "?"), "kind": "unit-restarts", "subject": {"unit": u["unit"], "n": u["restarts_24h"]}})
    return items

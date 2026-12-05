"""Collector `logs` (S6, D61 to D69): errors and warnings from the journal, grouped.

Non-root. It reads the file of the root logs helper (logs_helper.py), which holds the masked groups of the
last 24 hours, and merges them into a `logs` snapshot that keeps 7 days of hourly counts per group. Each
helper run reads the whole last 24 hours again, so an hour's count is the larger of the stored and the new
value, never their sum. A group not seen for 7 days is dropped (D65). The text is masked again here.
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

from .collect_apps import HOST_SERVICES
from .mask import mask_log
from .store import Store, iso, utcnow

INTERVAL_SECONDS = 3600
WATCH_SECONDS = 60
REFRESH_MIN_SECONDS = 30
KEEP_DAYS = 7
SAMPLE_DAYS = 30
RECENT = 5
HOST_UNITS = {u for u, *_ in HOST_SERVICES}
# D68: kernel messages that are a problem, not only a warning.
KERNEL_BAD = re.compile(r"(?i)under-?voltage|out of memory: kill|oom-kill|killed by the oom killer")

log = logging.getLogger("smartdevops.logs")


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def hour_key(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H")


def _hour_time(key: str) -> datetime | None:
    try:
        return datetime.strptime(key, "%Y-%m-%dT%H").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def kind_of(unit: str, own: set[str], user_unit: str | None = None) -> str:
    if user_unit:
        return "system"           # a user service is never one of your apps (D72)
    if unit in own:
        return "own"
    if unit in HOST_UNITS:
        return "host"
    if unit.startswith("smartdevops"):
        return "smartdevops"
    return "system"


def merge(old: dict | None, fresh: list[dict] | None, now: datetime, own: set[str], app_of: dict[str, str]) -> dict:
    """Old groups (by id) merged with the helper's groups of the last 24 hours."""
    baseline = old is None           # the first reading: what is there already is not "new" (lesson of D37)
    groups = {g["id"]: dict(g) for g in (old or {}).get("groups", [])}
    for f in fresh or []:
        try:
            gid = str(f["id"])
            hours = {str(k): int(v) for k, v in (f.get("hours") or {}).items()}
        except (KeyError, TypeError, ValueError):
            continue
        g = groups.get(gid)
        text = mask_log(str(f.get("text") or ""))
        message = mask_log(str(f.get("message") or ""))
        recent = [str(x) for x in (f.get("recent") or [])]
        if g is None:
            uu = f.get("user_unit")
            groups[gid] = {"id": gid, "unit": str(f.get("unit") or "other"), "user_unit": str(uu) if uu else None, "level": "err" if f.get("level") == "err" else "warn",
                           "why": str(f.get("why") or ""), "message": message, "text": text,
                           "first_seen": None if baseline else f.get("first"), "last_seen": f.get("last"),
                           "hours": hours, "recent": recent[:RECENT]}
            continue
        g["hours"] = dict(g.get("hours") or {})
        for k, v in hours.items():
            g["hours"][k] = max(g["hours"].get(k, 0), v)
        if (f.get("last") or "") >= (g.get("last_seen") or ""):
            g.update(last_seen=f.get("last"), message=message, text=text, why=str(f.get("why") or g.get("why") or ""))
        g["recent"] = sorted(set(g.get("recent") or []) | set(recent), reverse=True)[:RECENT]
    cutoff = hour_key(now - timedelta(days=KEEP_DAYS))
    out = []
    for g in groups.values():
        g["hours"] = {k: v for k, v in g["hours"].items() if k > cutoff and v > 0}
        if not g["hours"]:
            continue            # not seen for 7 days (D65)
        g["kind"] = kind_of(g["unit"], own, g.get("user_unit"))
        g["app"] = app_of.get(g["unit"])
        out.append(g)
    out.sort(key=lambda g: g.get("last_seen") or "", reverse=True)
    return {"groups": out}


def label(g: dict) -> str:
    """unit, or unit/user unit for a user service (D72)."""
    return g["unit"] + ("/" + g["user_unit"] if g.get("user_unit") else "")


def counts_24h(groups: list[dict], now: datetime) -> dict[tuple[str, str], int]:
    since = hour_key(now - timedelta(hours=23))
    out: dict[tuple[str, str], int] = {}
    for g in groups:
        n = sum(v for k, v in g["hours"].items() if k >= since)
        if n:
            out[(label(g), g["level"])] = out.get((label(g), g["level"]), 0) + n
    return out


@dataclass
class LogsCollector:
    store: Store
    own_units: tuple[str, ...] = ()
    logs_file: Path = Path("/var/lib/smartdevops-logs/logs.json")
    now: Callable[[], datetime] = utcnow
    monotonic: Callable[[], float] = time.monotonic
    last_run: float = 0.0
    seen_mtime: float | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def _mtime(self) -> float | None:
        try:
            return self.logs_file.stat().st_mtime
        except OSError:
            return None

    def _latest(self, kind: str) -> dict | None:
        conn = self.store.open()
        try:
            row = conn.execute("SELECT json FROM snapshot WHERE kind = ? ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
        finally:
            conn.close()
        return json.loads(row[0]) if row else None

    def read_helper(self) -> dict:
        try:
            data = json.loads(self.logs_file.read_text(encoding="utf-8"))
            written = _parse(data["written_at"])
            ok = isinstance(data.get("groups"), list)
            return {"ok": ok, "groups": data["groups"] if ok else None, "written_at": data["written_at"],
                    "age_s": int((self.now() - written).total_seconds()) if written else None,
                    "lines": int(data.get("lines") or 0),
                    "limit": [str(x) for x in (data.get("limit") or []) + (data.get("truncated") or [])],
                    "errors": [str(x) for x in data.get("errors") or []]}
        except (OSError, ValueError, KeyError, TypeError):
            return {"ok": False, "groups": None, "written_at": None, "age_s": None, "lines": 0, "limit": [],
                    "errors": ["logs file missing or unreadable"]}

    def collect(self, old: dict | None) -> dict:
        now = self.now()
        helper = self.read_helper()
        own = {u if u.endswith(".service") else u + ".service" for u in self.own_units}
        apps = (self._latest("apps") or {}).get("apps") or []
        app_of = {s["unit"]: a["name"] for a in apps for s in a.get("services") or []}
        for u in own:
            app_of.setdefault(u, u.removesuffix(".service"))
        if helper["ok"]:
            snap = merge(old, helper["groups"], now, own, app_of)
        else:
            # A failed or missing read keeps the previous groups (only the 7-day pruning runs).
            snap = merge(old, [], now, own, app_of) if old else {"groups": []}
        snap["own_units"] = sorted(own)
        snap["own_apps"] = sorted({app_of[u] for u in own})
        snap["helper"] = {k: helper[k] for k in ("ok", "written_at", "age_s", "lines", "limit", "errors")}
        snap["read"] = bool(helper["ok"] or (old or {}).get("read"))
        return snap

    def run_once(self) -> dict:
        self.seen_mtime = self._mtime()
        now = self.now()
        taken = iso(now)
        old = self._latest("logs")
        if old is not None and not old.get("read"):
            old = None           # no reading has worked yet: the next one is still the baseline
        snap = self.collect(old)
        samples = [(taken, "logs:%s:%s" % (lvl, unit), float(n)) for (unit, lvl), n in counts_24h(snap["groups"], now).items()]
        cutoff = iso(now - timedelta(days=SAMPLE_DAYS))
        with self.store.lock:
            conn = self.store.open()
            try:
                cur = conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'logs', ?)",
                                   (taken, json.dumps(snap, separators=(",", ":"))))
                conn.executemany("INSERT INTO sample (taken_at, metric, value) VALUES (?, ?, ?)", samples)
                conn.execute("DELETE FROM sample WHERE metric LIKE 'logs:%' AND taken_at < ?", (cutoff,))
                conn.execute("DELETE FROM snapshot WHERE kind = 'logs' AND id < ?", (cur.lastrowid,))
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
        """True when the logs helper wrote a new file since the last run, or an hour has passed."""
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
            time.sleep(50)       # after the apps collector, so app names are known
            while True:
                try:
                    self.tick()
                except Exception:
                    log.exception("logs collection failed")
                time.sleep(WATCH_SECONDS)

        t = threading.Thread(target=loop, name="collect-logs", daemon=True)
        t.start()
        return t


# ---- reading for the API --------------------------------------------------------------------

def logs_view(store: Store, now: datetime | None = None) -> dict:
    now = now or utcnow()
    conn = store.open()
    try:
        row = conn.execute("SELECT taken_at, json FROM snapshot WHERE kind = 'logs' ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    if not row:
        return {"snapshot": None}
    snap = json.loads(row[1])
    keys24 = [hour_key(now - timedelta(hours=23 - i)) for i in range(24)]
    per_day = [0] * 7
    for g in snap["groups"]:
        hrs = g["hours"]
        g["hours24"] = [hrs.get(k, 0) for k in keys24]
        g["n24"] = sum(g["hours24"])
        g["n7"] = sum(hrs.values())
        first = _parse(g.get("first_seen"))
        g["new"] = bool(first and now - first < timedelta(hours=24))
        if g["level"] == "err":
            for k, v in hrs.items():
                t = _hour_time(k)
                if t is None:
                    continue
                # the hour that holds `now` and the 23 before it are "today" (as n24); then 24-hour steps back
                back = int(max(timedelta(0), now - t) // timedelta(hours=24))
                if back < 7:
                    per_day[6 - back] += v
    live = [g for g in snap["groups"] if g["n24"]]
    errs = [g for g in live if g["level"] == "err"]
    warns = [g for g in live if g["level"] == "warn"]
    units: dict[str, dict] = {}
    for g in snap["groups"]:
        u = units.setdefault(label(g), {"unit": g["unit"], "user_unit": g.get("user_unit"), "kind": g["kind"], "app": g.get("app"), "e24": 0, "w24": 0,
                                         "e7": 0, "w7": 0, "hours24": [0] * 24, "last_seen": None})
        u["e24" if g["level"] == "err" else "w24"] += g["n24"]
        u["e7" if g["level"] == "err" else "w7"] += g["n7"]
        u["hours24"] = [a + b for a, b in zip(u["hours24"], g["hours24"])]
        if (g.get("last_seen") or "") > (u["last_seen"] or ""):
            u["last_seen"] = g.get("last_seen")
    by_service = sorted(units.values(), key=lambda u: (-u["e24"], -u["w24"], -u["e7"], u["unit"]))
    own_apps = sorted({g.get("app") or g["unit"] for g in errs if g["kind"] == "own"})
    taken = _parse(row[0])
    snap["by_service"] = by_service
    return {
        "snapshot": snap,
        "taken_at": row[0],
        "age_s": int((now - taken).total_seconds()) if taken else None,
        "counts": {
            "groups": len(live),
            "errors": sum(g["n24"] for g in errs),
            "warnings": sum(g["n24"] for g in warns),
            "error_groups": len(errs),
            "warning_groups": len(warns),
            "error_units": len({label(g) for g in errs}),
            "warning_units": len({label(g) for g in warns}),
            "limit": list((snap.get("helper") or {}).get("limit") or []),
            "own": sum(1 for g in live if g["kind"] == "own"),
            "system": sum(1 for g in live if g["kind"] != "own"),
            "system_errors": sum(1 for g in errs if g["kind"] != "own"),
            "own_apps_with_errors": own_apps,
            "own_apps": len(snap.get("own_apps") or []),
            "errors_per_day": per_day,
            "services": len(by_service),
        },
    }


def attention(view: dict) -> list[dict]:
    """'Needs a look' items (D68): an error of your app in 24 h (warning); kernel under-voltage or OOM (problem)."""
    items = []
    snap = view.get("snapshot")
    if not snap:
        return items
    by_app: dict[str, list[dict]] = {}
    for g in snap["groups"]:
        if not g.get("n24"):
            continue
        if g["kind"] == "own" and g["level"] == "err":
            by_app.setdefault(g.get("app") or g["unit"], []).append(g)
        if g["unit"] == "kernel" and KERNEL_BAD.search(g.get("message") or ""):
            items.append({"level": "bad", "area": "Logs", "title": "Kernel: %s" % g["message"][:80],
                          "kind": "kernel-power" if "volt" in (g.get("message") or "").lower() else "kernel-oom",
                          "subject": {"message": g["message"][:200], "n24": g["n24"]},
                          "why": "%d time%s in 24 h%s" % (g["n24"], "" if g["n24"] == 1 else "s",
                                                           " · check the power supply" if "volt" in g["message"].lower() else "")})
    for app, gs in sorted(by_app.items()):
        n = sum(g["n24"] for g in gs)
        latest = max(gs, key=lambda g: g.get("last_seen") or "")
        items.append({"level": "warn", "area": "Logs", "title": "%s: %d error%s in 24 h" % (app, n, "" if n == 1 else "s"),
                      "kind": "logs-app-errors", "subject": {"app": app, "units": sorted({g["unit"] for g in gs}), "n24": n,
                                                              "message": latest["message"][:200], "unit": latest["unit"],
                                                              "first_seen": min((g.get("first_seen") or "~") for g in gs)},
                      "why": latest["message"][:120]})
    return items

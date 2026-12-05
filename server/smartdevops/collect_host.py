"""Collector `host` (S1, US1): health of the Pi, read without root.

Sources: /proc and /sys files under `root` (a fixture tree in tests), os.statvfs, and the
allow-listed commands in run.py. Nothing here writes anywhere except the app's own store.
"""
from __future__ import annotations

import json
import os
import platform
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .mask import mask_obj
from .run import CommandFailed, CommandNotAllowed, Runner
from .store import Store, iso, utcnow

INTERVAL_SECONDS = 300
REFRESH_MIN_SECONDS = 30
KEEP_DAYS = 30
BACKUP_STALE_HOURS = 26

# warn and bad levels; listed in docs/architecture.md
THRESHOLDS = {
    "disk": (85.0, 95.0),       # % used
    "temp": (75.0, 80.0),       # degrees C
    "mem": (90.0, 97.0),        # % used
}


def level(metric: str, value: float | None) -> str:
    if value is None:
        return "ok"
    warn, bad = THRESHOLDS[metric]
    return "bad" if value >= bad else "warn" if value >= warn else "ok"


# ---- readers --------------------------------------------------------------------------------

def _read(root: Path, rel: str) -> str | None:
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def cpu_times(text: str) -> tuple[int, int]:
    """(busy, total) jiffies from the first line of /proc/stat."""
    for line in text.splitlines():
        if line.startswith("cpu "):
            vals = [int(x) for x in line.split()[1:]]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)   # idle + iowait
            total = sum(vals[:8])                                 # guest time is already in user/nice
            return total - idle, total
    raise ValueError("no cpu line")


def cpu_percent(a: str, b: str) -> float | None:
    busy1, total1 = cpu_times(a)
    busy2, total2 = cpu_times(b)
    if total2 <= total1:
        return None
    return round(100.0 * (busy2 - busy1) / (total2 - total1), 1)


def meminfo(text: str) -> dict:
    kb = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0].endswith(":"):
            try:
                kb[parts[0][:-1]] = int(parts[1])
            except ValueError:
                pass
    total = kb.get("MemTotal", 0) * 1024
    avail = kb.get("MemAvailable", kb.get("MemFree", 0)) * 1024
    swap_t = kb.get("SwapTotal", 0) * 1024
    swap_f = kb.get("SwapFree", 0) * 1024
    used = max(total - avail, 0)
    return {
        "total": total, "used": used,
        "percent": round(100.0 * used / total, 1) if total else None,
        "swap_total": swap_t, "swap_used": max(swap_t - swap_f, 0),
        "swap_percent": round(100.0 * (swap_t - swap_f) / swap_t, 1) if swap_t else None,
    }


def os_name(text: str | None) -> str:
    for line in (text or "").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip().strip('"')
    return platform.system()


def parse_throttled(out: str) -> dict:
    """vcgencmd get_throttled -> throttled=0x50005. Bits: 0 under-voltage, 1 freq capped, 2 throttled,
    3 soft temp limit; 16-19 the same 'has occurred since boot'."""
    try:
        val = int(out.strip().split("=", 1)[1], 16)
    except (IndexError, ValueError):
        return {"known": False}
    now = val & 0xF
    since = (val >> 16) & 0xF
    names = ["under-voltage", "frequency capped", "throttled", "soft temperature limit"]
    return {
        "known": True, "raw": hex(val),
        "now": [n for i, n in enumerate(names) if now & (1 << i)],
        "since_boot": [n for i, n in enumerate(names) if since & (1 << i)],
    }


def parse_unit_list(out: str) -> list[str]:
    names = []
    for line in out.splitlines():
        parts = line.split()
        if parts:
            name = parts[0].lstrip("●*").strip()
            if name:
                names.append(name)
    return names


def parse_show(out: str) -> dict:
    props = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip()
    return props


def parse_systemd_time(text: str) -> datetime | None:
    """'Wed 2026-12-03 03:30:01 CET' -> aware datetime (local zone as given by the system)."""
    if not text or text in ("n/a", "0"):
        return None
    parts = text.split()
    for candidate in (" ".join(parts[1:3]), " ".join(parts[0:2])):
        try:
            naive = datetime.strptime(candidate, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        return naive.astimezone()   # interpret as the Pi's local time
    return None


# ---- collector ------------------------------------------------------------------------------

@dataclass
class HostCollector:
    store: Store
    runner: Runner = field(default_factory=Runner)
    root: Path = Path("/")
    backup_mount: str = ""
    statvfs: Callable = getattr(os, "statvfs", None)
    sleep: Callable[[float], None] = time.sleep
    now: Callable[[], datetime] = utcnow
    hostname: Callable[[], str] = socket.gethostname
    machine: Callable[[], str] = platform.machine
    last_run: float = 0.0
    monotonic: Callable[[], float] = time.monotonic

    def __post_init__(self):
        self.lock = threading.Lock()

    # -- one collection
    def collect(self) -> dict:
        r = self.root
        stat1 = _read(r, "proc/stat")
        self.sleep(0.5)
        stat2 = _read(r, "proc/stat")
        cpu = None
        try:
            if stat1 and stat2:
                cpu = cpu_percent(stat1, stat2)
        except ValueError:
            cpu = None
        up_text = _read(r, "proc/uptime") or ""
        uptime = float(up_text.split()[0]) if up_text.split() else None
        load = (_read(r, "proc/loadavg") or "").split()[:3]
        temp_raw = (_read(r, "sys/class/thermal/thermal_zone0/temp") or "").strip()
        temp = round(int(temp_raw) / 1000.0, 1) if temp_raw.lstrip("-").isdigit() else None
        now = self.now()
        snap = {
            "host": {"name": self.hostname(), "os": os_name(_read(r, "etc/os-release")), "machine": self.machine()},
            "uptime_s": uptime,
            "boot_at": iso(now - timedelta(seconds=uptime)) if uptime is not None else None,
            "cpu_percent": cpu,
            "load": [float(x) for x in load] if len(load) == 3 else None,
            "memory": meminfo(_read(r, "proc/meminfo") or ""),
            "disks": {"root": self._disk("/"), "backup": self._disk(self.backup_mount) if self.backup_mount else None},
            "temp_c": temp,
            "throttled": self._throttled(),
            "failed_units": self._failed_units(),
            "backups": self._backups(now),
        }
        return snap

    def _disk(self, path: str) -> dict | None:
        if not path or self.statvfs is None:
            return None
        try:
            st = self.statvfs(path)
        except OSError:
            return {"path": path, "error": "not mounted or not readable"}
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        used = total - st.f_bfree * st.f_frsize
        return {"path": path, "total": total, "used": used, "free": free,
                "percent": round(100.0 * used / (used + free), 1) if (used + free) else None}

    def _cmd(self, name: str, args=()) -> str | None:
        try:
            res = self.runner.run(name, args)
        except (CommandFailed, CommandNotAllowed):
            return None
        return res.stdout if res.returncode == 0 else None

    def _throttled(self) -> dict:
        out = self._cmd("throttled")
        return parse_throttled(out) if out else {"known": False}

    def _failed_units(self) -> list[str] | None:
        out = self._cmd("failed-units")
        return None if out is None else parse_unit_list(out)

    def _backups(self, now: datetime) -> list[dict] | None:
        out = self._cmd("service-units")
        if out is None:
            return None
        result = []
        for unit in sorted(u for u in parse_unit_list(out) if u.endswith("-backup.service")):
            props = parse_show(self._cmd("backup-result", [unit]) or "")
            ended = parse_systemd_time(props.get("ExecMainExitTimestamp", ""))
            ok = props.get("Result") == "success" and props.get("ExecMainStatus", "0") == "0"
            age_h = round((now - ended).total_seconds() / 3600, 1) if ended else None
            result.append({"unit": unit, "ok": ok, "result": props.get("Result"),
                           "ended_at": iso(ended) if ended else None, "age_hours": age_h})
        return result

    # -- storing
    def run_once(self) -> dict:
        snap = mask_obj(self.collect())
        taken = iso(self.now())
        samples = {
            "cpu": snap["cpu_percent"],
            "mem": snap["memory"].get("percent"),
            "temp": snap["temp_c"],
            "disk_root": (snap["disks"]["root"] or {}).get("percent"),
            "disk_root_used": (snap["disks"]["root"] or {}).get("used"),
            "disk_backup": (snap["disks"]["backup"] or {}).get("percent") if snap["disks"]["backup"] else None,
        }
        cutoff = iso(self.now() - timedelta(days=KEEP_DAYS))
        with self.store.lock:
            conn = self.store.open()
            try:
                cur = conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'host', ?)",
                                   (taken, json.dumps(snap, separators=(",", ":"))))
                conn.executemany("INSERT INTO sample (taken_at, metric, value) VALUES (?, ?, ?)",
                                 [(taken, k, float(v)) for k, v in samples.items() if v is not None])
                conn.execute("DELETE FROM sample WHERE taken_at < ?", (cutoff,))
                # keep only the latest snapshot per kind: history lives in `sample`
                conn.execute("DELETE FROM snapshot WHERE kind = 'host' AND id < ?", (cur.lastrowid,))
                conn.commit()
            finally:
                conn.close()
        return snap

    def refresh(self) -> bool:
        """Runs a collection unless one ran in the last REFRESH_MIN_SECONDS. True if it ran."""
        with self.lock:
            if self.last_run and self.monotonic() - self.last_run < REFRESH_MIN_SECONDS:
                return False
            self.run_once()
            self.last_run = self.monotonic()
            return True

    def start(self) -> threading.Thread:
        def loop():
            while True:
                try:
                    self.refresh()
                except Exception:  # keep the loop alive; the snapshot age shows the problem
                    import logging
                    logging.getLogger("smartdevops.host").exception("host collection failed")
                time.sleep(INTERVAL_SECONDS)

        t = threading.Thread(target=loop, name="collect-host", daemon=True)
        t.start()
        return t


# ---- reading for the API --------------------------------------------------------------------

def attention(snap: dict) -> list[dict]:
    """The 'Needs a look' items derived from one snapshot."""
    items = []
    for unit in snap.get("failed_units") or []:
        items.append({"level": "bad", "area": "Services", "title": "%s failed" % unit,
                      "why": "systemd reports the unit as failed", "kind": "unit-failed", "subject": {"unit": unit}})
    for b in snap.get("backups") or []:
        if not b["ok"] and b.get("ended_at"):
            items.append({"level": "bad", "area": "Backup", "title": "%s did not succeed" % b["unit"],
                          "why": "last result: %s" % (b.get("result") or "unknown"), "kind": "backup-failed", "subject": {"unit": b["unit"], "result": b.get("result")}})
        elif b.get("age_hours") is not None and b["age_hours"] > BACKUP_STALE_HOURS:
            items.append({"level": "warn", "area": "Backup", "title": "%s is old" % b["unit"],
                          "why": "last run %.0f hours ago" % b["age_hours"], "kind": "backup-old", "subject": {"unit": b["unit"], "hours": round(b["age_hours"])}})
        elif b.get("ended_at") is None:
            items.append({"level": "warn", "area": "Backup", "title": "%s has not run since boot" % b["unit"],
                          "why": "no finish time recorded", "kind": "backup-not-run", "subject": {"unit": b["unit"]}})
    for key, label in (("root", "SD card"), ("backup", "Backup stick")):
        d = (snap.get("disks") or {}).get(key)
        if d and d.get("error"):
            items.append({"level": "warn", "area": "Disk", "title": "%s not readable" % label, "why": d["error"],
                          "kind": "disk-unreadable", "subject": {"disk": label, "path": d.get("path")}})
        elif d and level("disk", d.get("percent")) != "ok":
            items.append({"level": level("disk", d["percent"]), "area": "Disk",
                          "title": "%s %.0f %% full" % (label, d["percent"]), "why": "free: %s" % human_bytes(d["free"]),
                          "kind": "disk-full", "subject": {"disk": label, "path": d.get("path"), "percent": round(d["percent"]), "free": human_bytes(d["free"])}})
    t = snap.get("temp_c")
    if level("temp", t) != "ok":
        items.append({"level": level("temp", t), "area": "Pi", "title": "Temperature %.0f °C" % t,
                      "why": "the Pi slows down above 80 °C", "kind": "temperature", "subject": {"celsius": round(t)}})
    m = (snap.get("memory") or {}).get("percent")
    if level("mem", m) != "ok":
        items.append({"level": level("mem", m), "area": "Pi", "title": "Memory %.0f %% used" % m, "why": "",
                      "kind": "memory", "subject": {"percent": round(m)}})
    th = snap.get("throttled") or {}
    if th.get("known") and th.get("now"):
        items.append({"level": "warn", "area": "Pi", "title": "Throttling now", "why": ", ".join(th["now"]),
                      "kind": "throttling-now", "subject": {"flags": list(th["now"])}})
    elif th.get("known") and th.get("since_boot"):
        items.append({"level": "warn", "area": "Pi", "title": "Throttling happened since boot",
                      "why": ", ".join(th["since_boot"]), "kind": "throttling-boot", "subject": {"flags": list(th["since_boot"])}})
    order = {"bad": 0, "warn": 1}
    return sorted(items, key=lambda i: order.get(i["level"], 2))


def human_bytes(n: float | None) -> str:
    if n is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return ("%.0f %s" if unit in ("B", "KB") else "%.1f %s") % (n, unit)
        n /= 1024.0
    return "?"


def overview(store: Store, now: datetime | None = None) -> dict:
    now = now or utcnow()
    conn = store.open()
    try:
        row = conn.execute("SELECT taken_at, json FROM snapshot WHERE kind = 'host' ORDER BY id DESC LIMIT 1").fetchone()
        day_ago = iso(now - timedelta(hours=24))
        week_ago = iso(now - timedelta(days=7))
        series = {}
        for metric in ("cpu", "temp", "mem"):
            series[metric] = [[r[0], r[1]] for r in conn.execute(
                "SELECT taken_at, value FROM sample WHERE metric = ? AND taken_at >= ? ORDER BY taken_at",
                (metric, day_ago))]
        old = conn.execute(
            "SELECT value FROM sample WHERE metric = 'disk_root_used' AND taken_at >= ? ORDER BY taken_at LIMIT 1",
            (week_ago,)).fetchone()
    finally:
        conn.close()
    if not row:
        return {"snapshot": None, "attention": [], "status": "unknown", "series": series}
    snap = json.loads(row[1])
    taken = datetime.strptime(row[0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    items = attention(snap)
    status = "bad" if any(i["level"] == "bad" for i in items) else "warn" if items else "ok"
    root = (snap.get("disks") or {}).get("root") or {}
    growth = (root.get("used") - old[0]) if (old and root.get("used") is not None) else None
    return {
        "snapshot": snap,
        "taken_at": row[0],
        "age_s": int((now - taken).total_seconds()),
        "attention": items,
        "status": status,
        "series": series,
        "disk_root_growth_7d": growth,
        "thresholds": THRESHOLDS,
    }

"""Collector `databases` (S3, S3b): reads the file written by the root databases helper (db_helper.py).

Non-root. About hourly and on Refresh (D26). Stores a masked snapshot (`kind = 'databases'`), samples
`dbsize:<name>` for the 7-day growth, marks tables and columns whose structure changed (kept 30 days),
and marks databases that are new or gone (kept 7 days, D36).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .mask import mask_obj
from .store import Store, iso, utcnow

INTERVAL_SECONDS = 3600
WATCH_SECONDS = 60          # the helper file is checked this often, so a Refresh run shows up within a minute
REFRESH_MIN_SECONDS = 30
KEEP_DAYS = 30
BACKUP_WARN_HOURS = 26
NEW_DAYS = 7
MARKS_VERSION = 2          # snapshots with another (or no) version do not count for new and gone

log = logging.getLogger("smartdevops.databases")


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _sig(col: dict) -> list:
    return [col.get("type"), col.get("notnull"), col.get("default"), col.get("pk")]


def mark_changes(new: list[dict], old: list[dict] | None, taken: str, now: datetime) -> None:
    """Sets `changed_at` on a table (and `changed` on its new or changed columns) that differs from the
    previous snapshot; an earlier mark is carried forward for KEEP_DAYS."""
    if old is None:
        return
    old_db = {d["name"]: d for d in old}
    cutoff = now - timedelta(days=KEEP_DAYS)
    for db in new:
        prev = old_db.get(db["name"])
        if not prev or not prev.get("tables"):
            continue
        prev_t = {t["name"]: t for t in prev["tables"]}
        for t in db.get("tables") or []:
            p = prev_t.get(t["name"])
            prev_cols = {c["name"]: c for c in (p or {}).get("columns", [])}
            changed = p is None
            for c in t.get("columns", []):
                pc = prev_cols.get(c["name"])
                if p is not None and (pc is None or _sig(pc) != _sig(c)):
                    c["changed"] = True
                    changed = True
                elif pc and pc.get("changed") and _parse(p.get("changed_at")) and _parse(p["changed_at"]) > cutoff:
                    c["changed"] = True
            if p is not None and set(prev_cols) - {c["name"] for c in t.get("columns", [])}:
                changed = True            # a column was dropped
            if changed:
                t["changed_at"] = taken
            elif p and p.get("changed_at") and (_parse(p["changed_at"]) or cutoff) > cutoff:
                t["changed_at"] = p["changed_at"]


def mark_new_and_gone(new: list[dict], old: list[dict] | None, taken: str, now: datetime) -> None:
    """`first_seen` on each database (None for those there before S3b or before the first run); a database
    that is no longer found is kept as `gone` for NEW_DAYS."""
    cutoff = now - timedelta(days=NEW_DAYS)
    if old is None:
        for d in new:
            d["first_seen"] = None
        return
    prev = {d["name"]: d for d in old}
    names = {d["name"] for d in new}
    for d in new:
        p = prev.get(d["name"])
        d["first_seen"] = taken if p is None or p.get("gone") else p.get("first_seen")
    for p in old:
        if p["name"] in names:
            continue
        since = p.get("gone_since") or taken
        if (_parse(since) or now) > cutoff:
            new.append({**p, "gone": True, "gone_since": since})


def is_new(d: dict, now: datetime) -> bool:
    seen = _parse(d.get("first_seen"))
    return bool(seen) and not d.get("gone") and now - seen < timedelta(days=NEW_DAYS)


@dataclass
class DatabasesCollector:
    store: Store
    dbs_file: Path = Path("/var/lib/smartdevops-dbs/dbs.json")
    own_store: Path | None = None        # DB-OWN (D118): the board's own store, read by the board itself
    backup_dir: str = ""
    now: Callable[[], datetime] = utcnow
    monotonic: Callable[[], float] = time.monotonic
    last_run: float = 0.0
    seen_mtime: float | None = None

    def __post_init__(self):
        self.lock = threading.Lock()

    def _mtime(self) -> float | None:
        try:
            return self.dbs_file.stat().st_mtime
        except OSError:
            return None

    def read_file(self) -> dict:
        try:
            data = json.loads(self.dbs_file.read_text(encoding="utf-8"))
            written = _parse(data["written_at"])
            data["age_s"] = int((self.now() - written).total_seconds()) if written else None
            data["ok"] = isinstance(data.get("databases"), list)
            return data
        except (OSError, ValueError, KeyError, TypeError):
            return {"ok": False, "databases": [], "copies": [], "errors": ["helper file missing or unreadable"], "age_s": None}

    def _previous(self) -> list[dict] | None:
        conn = self.store.open()
        try:
            row = conn.execute("SELECT json FROM snapshot WHERE kind = 'databases' ORDER BY id DESC LIMIT 1").fetchone()
        finally:
            conn.close()
        if not row:
            return None
        snap = json.loads(row[0])
        # Only a snapshot made from an S3b helper file (it has the search block) with databases in it counts for
        # new and gone; otherwise the first run after an upgrade would mark every database as new.
        snap["_s3b"] = snap.get("marks") == MARKS_VERSION and bool(snap.get("databases"))
        return snap

    def own_entry(self, helper_entry: dict | None) -> dict:
        """DB-OWN (D118): the board's own store, measured by the board. The root helper cannot read it reliably:
        the store is in WAL mode with short connections, and the helper's sandbox may not write `-shm`. The app
        may, so it opens its own file read-only the normal way (never `immutable`) with the helper's limits."""
        from . import db_helper as dh
        import sqlite3
        path = str(self.own_store)
        out = {**(helper_entry or {"name": Path(path).name, "app": "smartdevops", "path": path}),
               "exists": False, "error": None, "size": None, "wal_size": None, "mtime": None, "page_size": None,
               "page_count": None, "journal_mode": None, "encoding": None, "user_version": None,
               "schema_version": None, "integrity": None, "tables": [], "read_mode": "by the board itself"}
        if self.backup_dir:
            out["backup"] = dh.backup_state(self.backup_dir)
        try:
            st = Path(path).stat()
        except OSError as exc:
            out["error"] = "missing" if isinstance(exc, FileNotFoundError) else (exc.strerror or str(exc))
            return out
        out.update(exists=True, size=st.st_size, mtime=dh._mtime(st))
        try:
            out["wal_size"] = Path(path + "-wal").stat().st_size
        except OSError:
            out["wal_size"] = 0
        try:
            conn = dh.open_ro(path, immutable=False)
        except sqlite3.Error as exc:
            out["error"] = "cannot open read-only: %s" % exc
            return out
        try:
            for key in ("page_size", "page_count", "journal_mode", "encoding", "user_version"):
                out[key] = conn.execute("PRAGMA %s" % key).fetchone()[0]
            out["tables"], out["schema_version"] = dh.structure(conn, dh.COUNT_SECONDS)
            try:
                res = dh._limited(conn, dh.CHECK_SECONDS, "PRAGMA quick_check")
                out["integrity"] = "ok" if res and res[0][0] == "ok" else "; ".join(r[0] for r in res[:3])[:300]
            except dh.TooSlow:
                out["integrity"] = "too slow"
        except sqlite3.Error as exc:
            out["error"] = str(exc)[:200]
        finally:
            conn.close()
        return out

    def _replace_own(self, dbs: list[dict]) -> list[dict]:
        if not self.own_store:
            return dbs
        own = str(self.own_store)
        same = lambda d: d.get("path") and Path(d["path"]).as_posix() == Path(own).as_posix()
        helper = next((d for d in dbs if same(d)), None)
        mine = self.own_entry(helper)
        return [mine if same(d) else d for d in dbs] if helper else dbs + [mine]

    def run_once(self) -> dict:
        self.seen_mtime = self._mtime()
        data = self.read_file()
        if data["ok"]:
            data["databases"] = self._replace_own(data.get("databases") or [])
        now = self.now()
        taken = iso(now)
        snap = mask_obj({
            "databases": data.get("databases") or [],
            "copies": data.get("copies") or [],
            "helper": {"ok": data["ok"], "age_s": data.get("age_s"), "written_at": data.get("written_at"),
                       "errors": data.get("errors") or [], "search": data.get("search")},
        })
        if data["ok"]:
            snap["marks"] = MARKS_VERSION
        previous = self._previous()
        mark_changes(snap["databases"], previous["databases"] if previous else None, taken, now)
        if data["ok"]:
            mark_new_and_gone(snap["databases"], previous["databases"] if previous and previous["_s3b"] else None, taken, now)
        samples = [(taken, "dbsize:" + d["name"], float((d.get("size") or 0) + (d.get("wal_size") or 0)))
                   for d in snap["databases"] if d.get("exists") and not d.get("gone")]
        cutoff = iso(now - timedelta(days=KEEP_DAYS))
        with self.store.lock:
            conn = self.store.open()
            try:
                cur = conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'databases', ?)",
                                   (taken, json.dumps(snap, separators=(",", ":"))))
                conn.executemany("INSERT INTO sample (taken_at, metric, value) VALUES (?, ?, ?)", samples)
                conn.execute("DELETE FROM sample WHERE taken_at < ?", (cutoff,))
                conn.execute("DELETE FROM snapshot WHERE kind = 'databases' AND id < ?", (cur.lastrowid,))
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
        """True when the helper wrote a new file since the last run, or an hour has passed."""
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
            while True:
                try:
                    self.tick()
                except Exception:
                    log.exception("databases collection failed")
                time.sleep(WATCH_SECONDS)

        t = threading.Thread(target=loop, name="collect-databases", daemon=True)
        t.start()
        return t


# ---- reading for the API --------------------------------------------------------------------

def growth_7d(store: Store, now: datetime) -> dict[str, float]:
    since = iso(now - timedelta(days=7))
    conn = store.open()
    try:
        rows = conn.execute(
            "SELECT metric, value FROM sample WHERE metric LIKE 'dbsize:%' AND taken_at >= ? ORDER BY taken_at",
            (since,)).fetchall()
    finally:
        conn.close()
    first: dict[str, float] = {}
    last: dict[str, float] = {}
    for metric, value in rows:
        name = metric.split(":", 1)[1]
        first.setdefault(name, value)
        last[name] = value
    return {k: last[k] - first[k] for k in last}


def problems(db: dict, now: datetime) -> list[str]:
    out = []
    if db.get("gone"):
        return out
    if not db.get("exists"):
        out.append("file missing" if db.get("error") == "missing" else "cannot read: %s" % (db.get("error") or "?"))
    elif db.get("error") and not db["error"].startswith(("not opened", "changed while reading")):   # shown, no alarm
        out.append("cannot read: %s" % db["error"])
    if db.get("integrity") not in (None, "ok", "too slow"):
        out.append("integrity: %s" % db["integrity"])
    b = db.get("backup")
    if b:
        latest = _parse(((b.get("latest") or {}).get("mtime")))
        if b.get("error") and not b.get("by_name"):
            out.append("backup folder: %s" % b["error"])
        elif b.get("error"):
            pass
        elif latest is None:
            if not b.get("by_name"):           # a folder set in the list; found by name (D36): no copy is no alarm
                out.append("no backup copy found")
        elif now - latest > timedelta(hours=BACKUP_WARN_HOURS):
            out.append("last backup %d h ago" % ((now - latest).total_seconds() // 3600))
    return out


def has_backup(d: dict) -> bool:
    """A backup folder set in the list, or copies found by name (D36)."""
    b = d.get("backup")
    return bool(b) and (not b.get("by_name") or bool(b.get("latest")))


def databases_view(store: Store, now: datetime | None = None) -> dict:
    now = now or utcnow()
    conn = store.open()
    try:
        row = conn.execute("SELECT taken_at, json FROM snapshot WHERE kind = 'databases' ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    if not row:
        return {"snapshot": None}
    snap = json.loads(row[1])
    grow = growth_7d(store, now)
    for d in snap["databases"]:
        d["growth_7d"] = grow.get(d["name"])
        d["problems"] = problems(d, now)
        d["new"] = is_new(d, now)
    snap.setdefault("copies", snap.pop("not_listed", []))
    alldbs = snap["databases"]
    dbs = [d for d in alldbs if not d.get("gone")]
    taken = _parse(row[0])
    return {
        "snapshot": snap,
        "taken_at": row[0],
        "age_s": int((now - taken).total_seconds()) if taken else None,
        "counts": {
            "databases": len(dbs),
            "apps": len({d["app"] for d in dbs}),
            "size": sum((d.get("size") or 0) + (d.get("wal_size") or 0) for d in dbs),
            "growth_7d": sum(v for v in grow.values() if v is not None),
            "integrity_ok": sum(1 for d in dbs if d.get("integrity") == "ok"),
            "problems": sum(1 for d in dbs if d["problems"]),
            "with_backup": sum(1 for d in dbs if has_backup(d)),
            "backup_old": sum(1 for d in dbs if any(p.startswith(("last backup", "no backup copy")) for p in d["problems"])),
            "copies": len(snap["copies"]),
            "new": sum(1 for d in dbs if d["new"]),
            "in_use": sum(1 for d in dbs if d.get("in_use_by")),
            "gone": len(alldbs) - len(dbs),
        },
    }


def _db_kind(problem: str) -> str:
    """GUIDE-1 (D113): the kind of a database problem text from `problems`."""
    for prefix, kind in (("file missing", "db-missing"), ("cannot", "db-cannot-read"), ("integrity", "db-integrity"),
                         ("backup folder", "db-backup-folder"), ("no backup copy", "db-no-backup"), ("last backup", "db-backup-old")):
        if problem.startswith(prefix):
            return kind
    return "db-other"


def _db_subject(d: dict) -> dict:
    b = d.get("backup") or {}
    return {"db": d.get("name"), "path": d.get("path"), "app": d.get("app"), "folder": b.get("folder"),
            "in_use_by": d.get("in_use_by")}


def attention(view: dict) -> list[dict]:
    items = []
    snap = view.get("snapshot")
    if not snap:
        return items
    for d in snap["databases"]:
        if d.get("new"):
            items.append({"level": "info", "area": "Databases", "title": "New database found: %s" % d["name"],
                          "why": "in use by %s" % d["in_use_by"] if d.get("in_use_by") else "not in use",
                          "kind": "db-new", "subject": _db_subject(d)})
        for p in d.get("problems", []):
            bad = p.startswith(("file missing", "integrity", "cannot read"))
            items.append({"level": "bad" if bad else "warn", "area": "Databases", "title": "%s: %s" % (d["name"], p),
                          "why": "app %s" % d["app"], "kind": _db_kind(p), "subject": _db_subject(d)})
    return items

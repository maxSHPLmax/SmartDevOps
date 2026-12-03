"""Root-only databases helper (S3, D33): metadata of the listed SQLite files, never their rows.

Runs as `smartdevops-dbs.service` (root, oneshot, read-only file system view), hourly and when the app
asks for a refresh. For each database in the list (D34) it opens the file with `mode=ro` and reads only
sizes, settings, the schema, a row count per table and `PRAGMA quick_check`, each under a time limit.
It looks at backup folders by name, size and time only, and lists other SQLite files next to the listed
ones. Everything is masked and written to one JSON file that the app may read.

    python3 -m smartdevops.db_helper            (writes $SDO_DBS_DIR/dbs.json)
"""
from __future__ import annotations

import os
import shlex
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .mask import mask_obj
from .ports_helper import write_atomic
from .store import iso, utcnow

DB_SUFFIXES = (".db", ".sqlite", ".sqlite3")
VERSION_TABLES = ("schema_version", "alembic_version", "migrations", "__migrations", "schema_migrations")
COUNT_SECONDS = 5.0
CHECK_SECONDS = 30.0
STALE_DAYS = 90
COPY_WORDS = ("copy", "bak", "backup", "old", "orig", "tmp")
PROGRESS_STEPS = 20000     # SQLite VM steps between two looks at the clock


class TooSlow(Exception):
    pass


# ---- the list -----------------------------------------------------------------------------

def parse_conf(text: str) -> tuple[list[dict], set[str], list[str]]:
    """Lines `name app path backup-folder-or--`, `ignore <path>`, `#` comments. Returns (dbs, ignored, errors)."""
    dbs, ignored, errors = [], set(), []
    for n, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            parts = shlex.split(line)
        except ValueError as exc:
            errors.append("line %d: %s" % (n, exc))
            continue
        if parts[0] == "ignore" and len(parts) == 2:
            ignored.add(os.path.normpath(parts[1]))
            continue
        if len(parts) != 4 or not os.path.isabs(parts[2]):
            errors.append("line %d: expected `name app /path/to/file backup-folder-or--`" % n)
            continue
        name, app, path, backup = parts
        dbs.append({"name": name, "app": app, "path": os.path.normpath(path),
                    "backup": None if backup == "-" else os.path.normpath(backup)})
    return dbs, ignored, errors


# ---- one database -------------------------------------------------------------------------

def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _mtime(st) -> str:
    return iso(datetime.fromtimestamp(st.st_mtime, timezone.utc))


def _limited(conn: sqlite3.Connection, seconds: float, sql: str):
    deadline = time.monotonic() + seconds

    def check():
        return 1 if time.monotonic() > deadline else 0

    conn.set_progress_handler(check, PROGRESS_STEPS)
    try:
        return conn.execute(sql).fetchall()
    except sqlite3.OperationalError as exc:
        if "interrupt" in str(exc).lower():
            raise TooSlow() from exc
        raise
    finally:
        conn.set_progress_handler(None, 0)


def wal_files_missing(path: str) -> bool:
    """True for a WAL-mode file whose -wal or -shm file is absent (usually: its app is stopped). SQLite
    would create them on open, even with mode=ro, so such a file is not opened at all."""
    try:
        with open(path, "rb") as f:
            head = f.read(20)
    except OSError:
        return False
    if len(head) < 20 or not head.startswith(b"SQLite format 3\x00") or head[18] != 2:
        return False
    return not (os.path.exists(path + "-wal") and os.path.exists(path + "-shm"))


def open_ro(path: str) -> sqlite3.Connection:
    """Read-only, never `immutable=1`: a changing file must not be read as if it were frozen."""
    conn = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=2.0, isolation_level=None)
    conn.execute("PRAGMA query_only = 1")
    return conn


def structure(conn: sqlite3.Connection, count_seconds: float) -> tuple[list[dict], dict | None]:
    objects = conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()
    out, version = [], None
    for kind, name, sql in objects:
        item = {"name": name, "type": kind, "sql": sql or "", "rows": None, "rows_note": None,
                "columns": [], "indexes": [], "fks": []}
        for cid, cname, ctype, notnull, default, pk in conn.execute("PRAGMA table_info(%s)" % _q(name)):
            item["columns"].append({"name": cname, "type": ctype or "", "notnull": bool(notnull),
                                    "default": default, "pk": int(pk)})
        if kind == "table":
            for row in conn.execute("PRAGMA index_list(%s)" % _q(name)):
                iname, unique = row[1], bool(row[2])
                cols = [r[2] for r in conn.execute("PRAGMA index_info(%s)" % _q(iname))]
                item["indexes"].append({"name": iname, "unique": unique, "columns": cols,
                                        "auto": iname.startswith("sqlite_autoindex")})
            for row in conn.execute("PRAGMA foreign_key_list(%s)" % _q(name)):
                item["fks"].append({"from": row[3], "table": row[2], "to": row[4]})
            try:
                item["rows"] = _limited(conn, count_seconds, "SELECT COUNT(*) FROM %s" % _q(name))[0][0]
            except TooSlow:
                item["rows_note"] = "too slow"
            except sqlite3.DatabaseError as exc:
                item["rows_note"] = str(exc)[:120]
            if name.lower() in VERSION_TABLES and version is None:
                version = _schema_version(conn, name, item["columns"])
        out.append(item)
    return out, version


def _schema_version(conn, table: str, columns: list[dict]) -> dict | None:
    """The highest value of the first version-like column of a known schema-version table (one value only)."""
    names = [c["name"] for c in columns]
    col = next((c for c in ("version", "version_num", "id", "name") if c in names), None)
    if not col:
        return None
    try:
        row = conn.execute("SELECT MAX(%s) FROM %s" % (_q(col), _q(table))).fetchone()
    except sqlite3.DatabaseError:
        return None
    return {"table": table, "value": None if row is None or row[0] is None else str(row[0])[:40]}


def backup_state(folder: str | None) -> dict | None:
    if not folder:
        return None
    try:
        files = [e for e in os.scandir(folder) if e.is_file(follow_symlinks=False)]
    except OSError as exc:
        return {"folder": folder, "error": exc.strerror or str(exc), "count": 0, "latest": None}
    latest = max(files, key=lambda e: e.stat().st_mtime, default=None)
    return {"folder": folder, "error": None, "count": len(files),
            "latest": None if latest is None else {"name": latest.name, "size": latest.stat().st_size,
                                                   "mtime": _mtime(latest.stat())}}


def inspect(db: dict, count_seconds: float = COUNT_SECONDS, check_seconds: float = CHECK_SECONDS) -> dict:
    path = db["path"]
    out = {**db, "exists": False, "error": None, "size": None, "wal_size": None, "mtime": None,
           "page_size": None, "page_count": None, "journal_mode": None, "encoding": None, "user_version": None,
           "schema_version": None, "integrity": None, "tables": [], "backup": backup_state(db.get("backup"))}
    try:
        st = os.stat(path)
    except OSError as exc:
        out["error"] = "missing" if isinstance(exc, FileNotFoundError) else (exc.strerror or str(exc))
        return out
    out.update(exists=True, size=st.st_size, mtime=_mtime(st))
    try:
        out["wal_size"] = os.stat(path + "-wal").st_size
    except OSError:
        out["wal_size"] = 0
    if wal_files_missing(path):
        out["journal_mode"] = "wal"
        out["error"] = "not opened: WAL file without its -wal/-shm files (is the app stopped?)"
        return out
    try:
        conn = open_ro(path)
    except sqlite3.Error as exc:
        out["error"] = "cannot open read-only: %s" % exc
        return out
    try:
        for key in ("page_size", "page_count", "journal_mode", "encoding", "user_version"):
            out[key] = conn.execute("PRAGMA %s" % key).fetchone()[0]
        out["tables"], out["schema_version"] = structure(conn, count_seconds)
        try:
            res = _limited(conn, check_seconds, "PRAGMA quick_check")
            out["integrity"] = "ok" if res and res[0][0] == "ok" else "; ".join(r[0] for r in res[:3])[:300]
        except TooSlow:
            out["integrity"] = "too slow"
    except sqlite3.Error as exc:
        out["error"] = str(exc)[:200]
    finally:
        conn.close()
    return out


# ---- files next to the listed ones --------------------------------------------------------

def not_listed(dbs: list[dict], ignored: set[str], now: datetime) -> list[dict]:
    listed = {d["path"] for d in dbs}
    folders = sorted({os.path.dirname(d["path"]) for d in dbs})
    out = []
    for folder in folders:
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            p = os.path.normpath(e.path)
            if not e.name.lower().endswith(DB_SUFFIXES) or p in listed or p in ignored or not e.is_file(follow_symlinks=False):
                continue
            st = e.stat()
            age = (now - datetime.fromtimestamp(st.st_mtime, timezone.utc)).days
            hint = ("empty file" if st.st_size == 0
                    else "looks like a copy" if any(w in e.name.lower() for w in COPY_WORDS)
                    else "not changed for %d days" % age if age >= STALE_DAYS else "")
            out.append({"path": p, "size": st.st_size, "mtime": _mtime(st), "hint": hint})
    return sorted(out, key=lambda r: r["path"])


def collect(conf_text: str, now: datetime | None = None, **limits) -> dict:
    now = now or utcnow()
    dbs, ignored, errors = parse_conf(conf_text)
    result = {"written_at": iso(now), "databases": [inspect(d, **limits) for d in dbs],
              "not_listed": not_listed(dbs, ignored, now), "errors": errors}
    return mask_obj(result)


def main() -> int:
    out_dir = Path(os.environ.get("SDO_DBS_DIR", "/var/lib/smartdevops-dbs"))
    conf = Path(os.environ.get("SDO_DBS_CONF", "/etc/smartdevops/databases.conf"))
    try:
        text = conf.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    data = collect(text)
    if not text:
        data["errors"].append("no list: %s is missing" % conf)
    write_atomic(out_dir / "dbs.json", data)
    bad = [d["name"] for d in data["databases"] if d["error"]]
    print("dbs.json: %d databases, %d not listed%s%s" % (
        len(data["databases"]), len(data["not_listed"]),
        (", unreadable: " + ", ".join(bad)) if bad else "",
        (", list errors: " + "; ".join(data["errors"])) if data["errors"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

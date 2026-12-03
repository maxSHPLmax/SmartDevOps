"""Root-only databases helper (S3, D33; S3b, D36): metadata of SQLite files, never their rows.

Runs as `smartdevops-dbs.service` (root, oneshot, read-only file system view), hourly and when the app
asks for a refresh. It finds SQLite files by itself in /var/lib, /srv, /opt and /home (D36), tells which
service holds each one open (paths of /proc/<pid>/fd and the unit from /proc/<pid>/cgroup only), sorts
copies and leftovers from databases, and opens each database with `mode=ro` to read only sizes, settings,
the schema, a row count per table and `PRAGMA quick_check`, each under a time limit. Backup copies are
looked for by name, size and time only. The optional list file (D34) adds overrides. Everything is masked
and written to one JSON file that the app may read.

    python3 -m smartdevops.db_helper            (writes $SDO_DBS_DIR/dbs.json)
"""
from __future__ import annotations

import os
import re
import shlex
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .mask import mask_obj
from .ports_helper import unit_of, write_atomic
from .store import iso, utcnow

DB_SUFFIXES = (".db", ".sqlite", ".sqlite3", ".db3")
SQLITE_HEADER = b"SQLite format 3" + bytes(1)
ROOTS = ("/var/lib", "/srv", "/opt", "/home")
MAX_DEPTH = 5
WALK_SECONDS = 30.0
MAX_FILES = 2000
SKIP_NAMES = {"cache", "Cache", "caches", "tmp", "temp", "node_modules", "__pycache__", "site-packages", "venv", "lost+found"}
SKIP_PATHS = ("/var/lib/dpkg", "/var/lib/apt", "/var/lib/PackageKit", "/var/lib/snapd", "/var/lib/wtmpdb",
              "/var/lib/systemd", "/var/lib/smartdevops-ports", "/var/lib/smartdevops-dbs", "/var/lib/docker",
              "/var/lib/containerd", "/var/lib/flatpak", "/var/lib/ucf", "/var/lib/polkit-1", "/var/lib/NetworkManager",
              "/var/lib/bluetooth", "/var/lib/fwupd")
UNIT_DIRS = ("/etc/systemd/system", "/lib/systemd/system", "/usr/lib/systemd/system", "/run/systemd/system")
COPY_NAME = re.compile(r"(?:^|[^a-z])(copy|backup|bak|old|orig|before|pre[-_]?update)(?:[^a-z]|$)|(?<!\d)(\d{8}|\d{4}-\d{2}-\d{2})(?!\d)", re.I)
BACKUP_ROOT = "/mnt/backup"
BACKUP_DEPTH = 2
NEW_DAYS = 7
VERSION_TABLES = ("schema_version", "alembic_version", "migrations", "__migrations", "schema_migrations")
COUNT_SECONDS = 5.0
CHECK_SECONDS = 30.0
STALE_DAYS = 90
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


def open_ro(path: str, immutable: bool = False) -> sqlite3.Connection:
    """Read-only. `immutable=1` only for a WAL file whose -wal and -shm are absent (D38): SQLite would create
    them on any other open. Such a read is checked afterwards with `fingerprint` and thrown away if the file
    changed meanwhile."""
    conn = sqlite3.connect(Path(path).as_uri() + ("?mode=ro&immutable=1" if immutable else "?mode=ro"),
                           uri=True, timeout=2.0, isolation_level=None)
    conn.execute("PRAGMA query_only = 1")
    return conn


def fingerprint(path: str) -> tuple:
    st = os.stat(path)
    return (st.st_size, st.st_mtime_ns)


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


def backup_files(root: str | None, depth: int = BACKUP_DEPTH) -> list[os.DirEntry] | None:
    """Every file on the backup mount, up to `depth` folders down. None when the mount cannot be read."""
    if not root:
        return None
    out: list = []

    def walk(folder: str, level: int) -> None:
        try:
            entries = list(os.scandir(folder))
        except OSError:
            if level == 0:
                raise
            return
        for e in entries:
            if e.is_file(follow_symlinks=False):
                out.append(e)
            elif level < depth and e.is_dir(follow_symlinks=False) and not e.name.startswith("."):
                walk(e.path, level + 1)

    try:
        walk(root, 0)
    except OSError:
        return None
    return out


def backup_by_name(path: str, files: list[os.DirEntry] | None, root: str | None) -> dict | None:
    """Copies on the backup mount whose name starts with the database's file stem (D36)."""
    if files is None:
        return {"folder": root, "error": "backup mount not readable", "count": 0, "latest": None, "by_name": True} if root else None
    stem = os.path.basename(path).split(".")[0].lower()
    if len(stem) < 3:
        return None
    hits = [e for e in files if e.name.lower().startswith(stem)]
    if not hits:
        return {"folder": root, "error": None, "count": 0, "latest": None, "by_name": True}
    latest = max(hits, key=lambda e: e.stat().st_mtime)
    folders = {os.path.dirname(e.path) for e in hits}
    return {"folder": folders.pop() if len(folders) == 1 else root, "error": None, "count": len(hits), "by_name": True,
            "latest": {"name": latest.name, "size": latest.stat().st_size, "mtime": _mtime(latest.stat())}}


def inspect(db: dict, count_seconds: float = COUNT_SECONDS, check_seconds: float = CHECK_SECONDS) -> dict:
    path = db["path"]
    out = {**db, "exists": False, "error": None, "size": None, "wal_size": None, "mtime": None,
           "page_size": None, "page_count": None, "journal_mode": None, "encoding": None, "user_version": None,
           "schema_version": None, "integrity": None, "tables": []}
    if "backup" not in db or isinstance(db.get("backup"), (str, type(None))):
        out["backup"] = backup_state(db.get("backup"))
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
    immutable = wal_files_missing(path)
    out["read_mode"] = "immutable" if immutable else "read-only"
    before = fingerprint(path)
    try:
        conn = open_ro(path, immutable)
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
    if immutable:
        try:
            after = fingerprint(path)
        except OSError:
            after = None
        if after != before:            # the app wrote while we read: throw the result away (D38)
            for key in ("page_size", "page_count", "encoding", "user_version", "schema_version", "integrity"):
                out[key] = None
            out["tables"] = []
            out["error"] = "changed while reading; next try in an hour"
    return out


# ---- finding the files (D36) --------------------------------------------------------------

def is_sqlite(path: str, size: int) -> bool:
    if size < 512:
        return False
    try:
        with open(path, "rb") as f:
            return f.read(16) == SQLITE_HEADER
    except OSError:
        return False


def walk(roots=ROOTS, max_depth: int = MAX_DEPTH, seconds: float = WALK_SECONDS, max_files: int = MAX_FILES,
         skip_paths=SKIP_PATHS, clock=time.monotonic) -> tuple[list[dict], dict]:
    """SQLite files (by suffix, then by header) and empty files with a database suffix under the roots.
    Never follows a symlink, never leaves the root's file system, skips hidden, cache and system folders."""
    deadline = clock() + seconds
    found: list[dict] = []
    info = {"roots": list(roots), "stopped": None, "folders": 0}
    skip = tuple(os.path.normpath(p) for p in skip_paths)

    def visit(folder: str, level: int, dev: int) -> None:
        if info["stopped"]:
            return
        if clock() > deadline:
            info["stopped"] = "time limit"
            return
        info["folders"] += 1
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            if info["stopped"]:
                return
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    p = os.path.normpath(e.path)
                    if (level < max_depth and e.name not in SKIP_NAMES and not p.startswith(skip)
                            and os.lstat(e.path).st_dev == dev):
                        visit(e.path, level + 1, dev)
                    continue
                if not e.is_file(follow_symlinks=False) or not e.name.lower().endswith(DB_SUFFIXES):
                    continue
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if st.st_size == 0 or is_sqlite(e.path, st.st_size):
                found.append({"path": os.path.normpath(e.path), "size": st.st_size, "mtime": _mtime(st)})
                if len(found) >= max_files:
                    info["stopped"] = "file limit"
                    return

    for root in roots:
        try:
            dev = os.stat(root).st_dev
        except OSError:
            continue
        visit(root, 1, dev)
    return found, info


def open_files(paths: set[str], proc: Path = Path("/proc"), readlink=os.readlink) -> dict[str, str]:
    """path -> unit of a process that holds it open. Reads only the targets of /proc/<pid>/fd links."""
    held: dict[str, str] = {}
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit()]
    except OSError:
        return held
    for pid in pids:
        try:
            fds = os.listdir(proc / pid / "fd")
        except OSError:
            continue
        for fd in fds:
            try:
                target = readlink(proc / pid / "fd" / fd)
            except OSError:
                continue
            target = os.path.normpath(target)
            if target in paths and target not in held:
                unit = unit_of(int(pid), proc)
                held[target] = unit or "a process outside a service"
    return held


def unit_exists(name: str, unit_dirs=UNIT_DIRS) -> bool:
    name = name.lower()
    for d in unit_dirs:
        try:
            if any(f.lower().startswith(name) and f.endswith((".service", ".timer")) for f in os.listdir(d)):
                return True
        except OSError:
            continue
    return False


def app_folder(path: str, roots=ROOTS) -> tuple[str | None, str | None]:
    """(root, first folder under it) for /var/lib/<x>/..., /srv/<x>/..., /opt/<x>/...; for /home/<user>/<x>/... the <x>."""
    for root in roots:
        root = os.path.normpath(root)
        if path.startswith(root + os.sep):
            parts = path[len(root) + 1:].split(os.sep)
            if os.path.basename(root) == "home":
                parts = parts[1:]
            return root, (parts[0] if len(parts) > 1 else None)
    return None, None


def classify(files: list[dict], held: dict[str, str], listed: dict[str, dict], roots=ROOTS,
             unit_dirs=UNIT_DIRS) -> tuple[list[dict], list[dict]]:
    """Splits found files into databases and copies or leftovers (D36). Copies and leftovers are never opened."""
    dbs, rest = [], []
    for f in files:
        p = f["path"]
        name = os.path.basename(p)
        if p in listed or p in held:
            dbs.append(f)
        elif f["size"] == 0:
            rest.append({**f, "kind": "empty file"})
        elif COPY_NAME.search(name) or COPY_NAME.search(os.path.basename(os.path.dirname(p))):
            text = (name + " " + os.path.basename(os.path.dirname(p))).lower()
            rest.append({**f, "kind": "copy before an update" if re.search(r"pre[-_]?update", text) else "old copy"})
        else:
            root, folder = app_folder(p, roots)
            if root and os.path.basename(root) in ("lib", "opt") and folder and not unit_exists(folder, unit_dirs):
                rest.append({**f, "kind": "leftover of a removed app"})
            else:
                dbs.append(f)
    by_folder: dict[str, list[str]] = {}
    for d in dbs:
        by_folder.setdefault(os.path.dirname(d["path"]), []).append(d["path"])
    for r in rest:
        same = by_folder.get(os.path.dirname(r["path"]), [])
        stem = os.path.basename(r["path"]).lower()
        match = next((x for x in same if stem.startswith(os.path.basename(x).split(".")[0].lower())), None)
        r["belongs_to"] = match or (same[0] if len(same) == 1 and r["kind"] != "empty file" else None)
    return dbs, rest


def unique_names(paths: list[str]) -> dict[str, str]:
    """A short name per database: the file name, or parent/file name where two files share a name."""
    base: dict[str, list[str]] = {}
    for p in paths:
        base.setdefault(os.path.basename(p), []).append(p)
    out = {}
    for b, ps in base.items():
        for p in ps:
            out[p] = b if len(ps) == 1 else "%s/%s" % (os.path.basename(os.path.dirname(p)), b)
    return out


def collect(conf_text: str, now: datetime | None = None, roots=ROOTS, proc: Path = Path("/proc"),
            unit_dirs=UNIT_DIRS, backup_root: str | None = BACKUP_ROOT, skip_paths=SKIP_PATHS,
            walk_seconds: float = WALK_SECONDS, max_files: int = MAX_FILES, max_depth: int = MAX_DEPTH,
            readlink=os.readlink, **limits) -> dict:
    now = now or utcnow()
    conf, ignored, errors = parse_conf(conf_text)
    listed = {d["path"]: d for d in conf}
    found, search = walk(roots, max_depth, walk_seconds, max_files, skip_paths)
    known = {f["path"] for f in found}
    for p in listed:
        if p not in known:                   # listed outside the searched folders, or missing
            found.append({"path": p, "size": None, "mtime": None})
    found = [f for f in found if f["path"] not in ignored]
    held = open_files({f["path"] for f in found}, proc, readlink)
    dbs, rest = classify(found, held, listed, roots, unit_dirs)
    names = unique_names([d["path"] for d in dbs])
    bfiles = backup_files(backup_root)
    databases = []
    for f in dbs:
        p = f["path"]
        over = listed.get(p, {})
        unit = held.get(p)
        _, folder = app_folder(p, roots)
        by_folder = folder and unit_exists(folder, unit_dirs)
        entry = {"name": over.get("name") or names[p], "app": over.get("app") or (unit or "").removesuffix(".service") or folder or "-",
                 "path": p, "found": "listed" if over else "auto", "in_use_by": unit,
                 "app_from": "list" if over.get("app") else "open file" if unit else "folder" if by_folder else None}
        if over.get("backup"):
            entry["backup"] = over["backup"]
        else:
            entry["backup"] = backup_by_name(p, bfiles, backup_root)
        databases.append(inspect(entry, **limits))
    for r in rest:
        if r["belongs_to"]:
            r["belongs_to"] = names.get(r["belongs_to"], os.path.basename(r["belongs_to"]))
    result = {"written_at": iso(now), "databases": sorted(databases, key=lambda d: d["name"]),
              "copies": sorted(rest, key=lambda r: r["path"]), "search": search, "errors": errors}
    return mask_obj(result)


def main() -> int:
    out_dir = Path(os.environ.get("SDO_DBS_DIR", "/var/lib/smartdevops-dbs"))
    conf = Path(os.environ.get("SDO_DBS_CONF", "/etc/smartdevops/databases.conf"))
    try:
        text = conf.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    roots = tuple(r for r in os.environ.get("SDO_DBS_ROOTS", "").split(os.pathsep) if r) or ROOTS
    data = collect(text, roots=roots, proc=Path(os.environ.get("SDO_DBS_PROC", "/proc")),
                   backup_root=os.environ.get("SDO_DBS_BACKUP_ROOT", BACKUP_ROOT) or None)
    write_atomic(out_dir / "dbs.json", data)
    bad = [d["name"] for d in data["databases"] if d["error"]]
    print("dbs.json: %d databases, %d copies or leftovers%s%s%s" % (
        len(data["databases"]), len(data["copies"]),
        (", search stopped: " + data["search"]["stopped"]) if data["search"]["stopped"] else "",
        (", unreadable: " + ", ".join(bad)) if bad else "",
        (", list errors: " + "; ".join(data["errors"])) if data["errors"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

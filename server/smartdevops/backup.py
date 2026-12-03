"""Daily copy of the app's own store to the backup stick (run by smartdevops-backup.timer).

Uses the SQLite backup API on a read-only source connection, checks the copy, keeps the
newest N files. If the target folder is missing (the stick is not mounted), it fails loudly
and writes nothing, so a backup never lands on the SD card by mistake.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from .store import utcnow

PREFIX = "smartdevops-"
SUFFIX = ".sqlite3"


class BackupError(Exception):
    pass


def run_backup(db_path: Path, backup_dir: str, keep: int = 14) -> Path:
    if not backup_dir:
        raise BackupError("SDO_BACKUP_DIR is not set")
    target_dir = Path(backup_dir)
    if not target_dir.is_dir():
        raise BackupError("backup folder %s is missing: is the stick mounted?" % target_dir)
    if not os.access(target_dir, os.W_OK):
        raise BackupError("backup folder %s is not writable by this user" % target_dir)
    if not Path(db_path).is_file():
        raise BackupError("no store at %s yet" % db_path)
    name = "%s%s%s" % (PREFIX, utcnow().strftime("%Y%m%dT%H%M%SZ"), SUFFIX)
    target = target_dir / name
    tmp = target_dir / (name + ".part")
    src = sqlite3.connect("file:%s?mode=ro" % Path(db_path).as_posix(), uri=True)
    try:
        dst = sqlite3.connect(str(tmp))
        try:
            src.backup(dst)
            ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            dst.close()
    finally:
        src.close()
    if ok != "ok":
        tmp.unlink(missing_ok=True)
        raise BackupError("integrity check of the copy failed: %s" % ok)
    os.replace(tmp, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    prune(target_dir, keep)
    return target


def prune(target_dir: Path, keep: int) -> list[Path]:
    files = sorted(p for p in target_dir.glob(PREFIX + "*" + SUFFIX) if p.is_file())
    old = files[:-keep] if keep > 0 else []
    for p in old:
        p.unlink(missing_ok=True)
    return old

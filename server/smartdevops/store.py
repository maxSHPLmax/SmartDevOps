"""The app's own SQLite store and its numbered migrations.

This is the only database the app writes to. Other apps' databases are opened elsewhere,
read-only (mode=ro), and never through this module.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def migration_files(directory: Path = MIGRATIONS_DIR) -> list[tuple[int, Path]]:
    out = []
    for p in sorted(directory.iterdir()):
        m = _NAME.match(p.name)
        if m:
            out.append((int(m.group(1)), p))
    return out


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def applied_versions(conn: sqlite3.Connection) -> list[int]:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    return [r[0] for r in conn.execute("SELECT version FROM schema_version ORDER BY version")]


def migrate(conn: sqlite3.Connection, directory: Path = MIGRATIONS_DIR) -> list[int]:
    """Apply every migration newer than the store, each in its own transaction. Returns the new versions."""
    done = set(applied_versions(conn))
    conn.commit()
    old_level = conn.isolation_level
    conn.isolation_level = None   # explicit BEGIN / COMMIT below
    applied = []
    for version, path in migration_files(directory):
        if version in done:
            continue
        sql = path.read_text(encoding="utf-8")
        try:
            conn.execute("BEGIN")
            for stmt in _statements(sql):
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)", (version, iso(utcnow()))
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        applied.append(version)
    conn.isolation_level = old_level
    return applied


def _statements(sql: str) -> list[str]:
    # Migrations keep "--" comments out of string literals, so cutting at "--" is safe.
    lines = [ln.split("--", 1)[0] for ln in sql.splitlines()]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


class Store:
    """Opens a short-lived connection per call; one lock serialises writers."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.lock = threading.Lock()

    def open(self) -> sqlite3.Connection:
        return connect(self.path)

    def setup(self) -> list[int]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock:
            conn = self.open()
            try:
                return migrate(conn)
            finally:
                conn.close()

    def get_setting(self, key: str) -> str | None:
        conn = self.open()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def set_setting(self, key: str, value: str) -> None:
        with self.lock:
            conn = self.open()
            try:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
                conn.commit()
            finally:
                conn.close()

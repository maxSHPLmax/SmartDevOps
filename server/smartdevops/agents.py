"""AG-2 (D86 to D96): agent tokens, the checks on every /mcp request, and the call log.

Tokens are made and removed only on the Pi (`smartdevops-agent-token`), shown once and stored as SHA-256
hashes. The board lists them but cannot make them. The call log keeps time, token name, method, tool,
argument names and the result for 7 days; never an answer or an argument value.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timedelta

from .store import Store, iso, utcnow

NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,40}")
TOKEN_BYTES = 32
RATE_PER_MINUTE = 60
BAD_LIMIT = 5
LOCK_SECONDS = 300
LOG_DAYS = 7


class TokenError(Exception):
    pass


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---- tokens (D88) ---------------------------------------------------------------------------

def add_token(store: Store, name: str, now: datetime | None = None) -> str:
    if not NAME_RE.fullmatch(name or ""):
        raise TokenError("A name is 1 to 40 letters, digits, dots, dashes or underscores.")
    token = secrets.token_urlsafe(TOKEN_BYTES)
    with store.lock:
        conn = store.open()
        try:
            if conn.execute("SELECT 1 FROM agent_token WHERE name = ?", (name,)).fetchone():
                raise TokenError("A token named %s exists already; remove it first." % name)
            conn.execute("INSERT INTO agent_token (name, token_hash, created_at) VALUES (?, ?, ?)",
                         (name, token_hash(token), iso(now or utcnow())))
            conn.commit()
        finally:
            conn.close()
    return token


def remove_token(store: Store, name: str) -> bool:
    with store.lock:
        conn = store.open()
        try:
            n = conn.execute("DELETE FROM agent_token WHERE name = ?", (name,)).rowcount
            conn.commit()
        finally:
            conn.close()
    return n > 0


def list_tokens(store: Store, now: datetime | None = None) -> list[dict]:
    now = now or utcnow()
    conn = store.open()
    try:
        rows = conn.execute("SELECT name, created_at, last_used_at FROM agent_token ORDER BY name").fetchall()
        calls = dict(conn.execute("SELECT token_name, COUNT(*) FROM agent_call WHERE at >= ? AND result = 'ok' GROUP BY token_name",
                                  (iso(now - timedelta(hours=24)),)).fetchall())
    finally:
        conn.close()
    return [{"name": n, "created_at": c, "last_used_at": u, "calls_24h": calls.get(n, 0)} for n, c, u in rows]


def recent_calls(store: Store, limit: int = 50) -> list[dict]:
    conn = store.open()
    try:
        rows = conn.execute("SELECT at, token_name, method, tool, args, result FROM agent_call ORDER BY id DESC LIMIT ?",
                            (limit,)).fetchall()
    finally:
        conn.close()
    # "agent", not "token": a key that looks secret would be masked on the way to the page
    return [dict(zip(("at", "agent", "method", "tool", "args", "result"), r)) for r in rows]


def find_token(store: Store, token: str) -> str | None:
    """The token's name, or None. The stored hash is compared in constant time."""
    if not token or len(token) > 200:
        return None
    h = token_hash(token)
    conn = store.open()
    try:
        row = conn.execute("SELECT name, token_hash FROM agent_token WHERE token_hash = ?", (h,)).fetchone()
    finally:
        conn.close()
    return row[0] if row and hmac.compare_digest(row[1], h) else None


def log_call(store: Store, token_name: str, method: str | None, tool: str | None, args: list[str] | None,
             result: str, now: datetime | None = None) -> None:
    now = now or utcnow()
    with store.lock:
        conn = store.open()
        try:
            conn.execute("INSERT INTO agent_call (at, token_name, method, tool, args, result) VALUES (?, ?, ?, ?, ?, ?)",
                         (iso(now), token_name, (method or "")[:60] or None, (tool or "")[:60] or None,
                          ",".join(sorted(str(a)[:40] for a in (args or [])))[:200] or None, result[:80]))
            conn.execute("DELETE FROM agent_call WHERE at < ?", (iso(now - timedelta(days=LOG_DAYS)),))
            if result == "ok" and token_name != "unknown":
                conn.execute("UPDATE agent_token SET last_used_at = ? WHERE name = ?", (iso(now), token_name))
            conn.commit()
        finally:
            conn.close()


# ---- request checks (D89) -------------------------------------------------------------------

class Guard:
    """Rate limit per token (60 a minute) and a lock after 5 bad tokens within a minute (5 minutes)."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.calls: dict[str, deque] = {}
        self.bad: deque = deque()
        self.locked_until = 0.0

    def locked(self) -> int:
        with self.lock:
            left = self.locked_until - self.clock()
            return int(left) + 1 if left > 0 else 0

    def bad_token(self) -> None:
        with self.lock:
            now = self.clock()
            self.bad.append(now)
            while self.bad and now - self.bad[0] > 60:
                self.bad.popleft()
            if len(self.bad) >= BAD_LIMIT:
                self.locked_until = now + LOCK_SECONDS
                self.bad.clear()

    def allow(self, name: str) -> int:
        """0 when the call may go ahead, else seconds to wait."""
        with self.lock:
            now = self.clock()
            q = self.calls.setdefault(name, deque())
            while q and now - q[0] >= 60:
                q.popleft()
            if len(q) >= RATE_PER_MINUTE:
                return int(60 - (now - q[0])) + 1
            q.append(now)
            return 0


def origin_ok(origin: str | None, host: str | None) -> bool:
    """D89: an Origin header, when sent, must be the board's own address (MCP's guard against DNS rebinding)."""
    if not origin:
        return True
    if not host:
        return False
    return origin in ("https://" + host, "http://" + host)

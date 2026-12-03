"""Single-user sign-in (D6, D21): one password, sessions, lock-out.

The password hash is PBKDF2-SHA256 with a random salt, kept in the settings table.
Session tokens are random; only their SHA-256 is stored. Nothing about a password is logged.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from datetime import timedelta

from .store import Store, iso, utcnow

ITERATIONS = 600_000
MIN_PASSWORD = 10
MAX_PASSWORD = 1024
SESSION_DAYS = 14
MAX_FAILURES = 5
LOCK_SECONDS = 300
SETTING_KEY = "password_hash"


class PasswordRuleError(Exception):
    pass


def hash_password(password: str, iterations: int = ITERATIONS, salt: bytes | None = None) -> str:
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise PasswordRuleError("The password needs %d to %d characters." % (MIN_PASSWORD, MAX_PASSWORD))
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    b64 = lambda b: base64.b64encode(b).decode("ascii")
    return "pbkdf2_sha256$%d$%s$%s" % (iterations, b64(salt), b64(dk))


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_b64, hash_b64 = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8")[:MAX_PASSWORD * 4], salt, int(iters))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(dk, expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Limiter:
    """MAX_FAILURES wrong tries lock sign-in for LOCK_SECONDS. One user, so one counter."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.failures: list[float] = []
        self.locked_until = 0.0
        self.lock = threading.Lock()

    def seconds_left(self) -> int:
        with self.lock:
            left = self.locked_until - self.clock()
            return int(left) + 1 if left > 0 else 0

    def fail(self) -> None:
        with self.lock:
            now = self.clock()
            self.failures = [t for t in self.failures if now - t < LOCK_SECONDS] + [now]
            if len(self.failures) >= MAX_FAILURES:
                self.locked_until = now + LOCK_SECONDS
                self.failures = []

    def reset(self) -> None:
        with self.lock:
            self.failures = []
            self.locked_until = 0.0


class Auth:
    def __init__(self, store: Store, limiter: Limiter | None = None):
        self.store = store
        self.limiter = limiter or Limiter()

    def password_set(self) -> bool:
        return bool(self.store.get_setting(SETTING_KEY))

    def set_password(self, password: str, iterations: int = ITERATIONS) -> None:
        self.store.set_setting(SETTING_KEY, hash_password(password, iterations))
        self.end_all_sessions()

    def sign_in(self, password: str) -> tuple[str | None, str]:
        """Returns (token, "") on success, else (None, reason): 'locked:<s>', 'no-password', 'wrong'."""
        left = self.limiter.seconds_left()
        if left:
            return None, "locked:%d" % left
        stored = self.store.get_setting(SETTING_KEY)
        if not stored:
            return None, "no-password"
        if not isinstance(password, str) or not verify_password(password, stored):
            self.limiter.fail()
            left = self.limiter.seconds_left()
            return None, ("locked:%d" % left) if left else "wrong"
        self.limiter.reset()
        return self.new_session(), ""

    def new_session(self) -> str:
        token = secrets.token_urlsafe(32)
        now = utcnow()
        with self.store.lock:
            conn = self.store.open()
            try:
                conn.execute("DELETE FROM sessions WHERE expires_at < ?", (iso(now),))
                conn.execute(
                    "INSERT INTO sessions (token_hash, created_at, expires_at) VALUES (?, ?, ?)",
                    (_token_hash(token), iso(now), iso(now + timedelta(days=SESSION_DAYS))),
                )
                conn.commit()
            finally:
                conn.close()
        return token

    def check(self, token: str | None) -> bool:
        if not token or len(token) > 200:
            return False
        conn = self.store.open()
        try:
            row = conn.execute(
                "SELECT expires_at FROM sessions WHERE token_hash = ?", (_token_hash(token),)
            ).fetchone()
        finally:
            conn.close()
        return bool(row) and row[0] > iso(utcnow())

    def sign_out(self, token: str | None) -> None:
        if not token:
            return
        with self.store.lock:
            conn = self.store.open()
            try:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
                conn.commit()
            finally:
                conn.close()

    def end_all_sessions(self) -> None:
        with self.store.lock:
            conn = self.store.open()
            try:
                conn.execute("DELETE FROM sessions")
                conn.commit()
            finally:
                conn.close()

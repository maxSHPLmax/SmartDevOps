"""ALERT-1 (D99 to D107): a Telegram message when something needs a look.

The source is the overview's "Needs a look" list (`handbook.attention_items`): a problem (level bad) is an
alert, a warning goes into the morning summary. A message carries counts and area names only, from fixed
templates; no title, name, port, path or address ever leaves the Pi. The only outside call the board makes is
one HTTPS POST to api.telegram.org with that text. Mutes change only the board's own store.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from typing import Callable

from . import guide as guide_mod
from . import handbook
from .store import Store, iso, utcnow

AREAS = ("Pi", "Services", "Backup", "Disk", "Databases", "Apps", "Network", "Logs")
API = "https://api.telegram.org/bot%s/sendMessage"
TIMEOUT = 5.0
READ_LIMIT = 4096
KEEP_DAYS = 7
REMIND_HOURS = 24
EVERY_SECONDS = 60
MUTE_DAYS_MAX = 30

log = logging.getLogger("smartdevops.alerts")


def item_key(area: str, title: str) -> str:
    """D99/brief rule 1: area and title with every run of digits as '#', so changing counts stay one item."""
    return "%s|%s" % (area or "Other", re.sub(r"\d+", "#", title or ""))


def area_name(area: str | None) -> str:
    return area if area in AREAS else "Other"


def _n(n: int, word: str) -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _areas(areas) -> str:
    names = {area_name(a) for a in areas}
    return ", ".join([a for a in AREAS if a in names] + (["Other"] if "Other" in names else []))


# ---- templates (D100) -----------------------------------------------------------------------

def t_new(n: int, areas, warnings: int) -> str:
    text = "SmartDevOps: %s (%s)." % (_n(n, "new problem"), _areas(areas))
    return text + (" %s open." % _n(warnings, "warning") if warnings else "")


def t_reminder(n: int, areas) -> str:
    return "SmartDevOps: %s still open (%s)." % (_n(n, "problem"), _areas(areas))


def t_cleared(areas, problems: int, warnings: int) -> str:
    state = "Nothing open." if not problems and not warnings else "%s, %s open." % (_n(problems, "problem"), _n(warnings, "warning"))
    return "SmartDevOps: problem cleared (%s). %s" % (_areas(areas), state)


def t_summary(problems: int, warnings: int, areas) -> str:
    return "SmartDevOps morning: %s, %s (%s)." % (_n(problems, "problem"), _n(warnings, "warning"), _areas(areas))


def t_first(problems: int, warnings: int) -> str:
    return "SmartDevOps alerts on: %s, %s open." % (_n(problems, "problem"), _n(warnings, "warning"))


TEST_TEXT = "SmartDevOps test message. Alerts work."
_AREA_LIST = r"(?:%s)(?:, (?:%s))*" % ("|".join(AREAS + ("Other",)), "|".join(AREAS + ("Other",)))
TEMPLATES = [re.compile(p) for p in (
    r"SmartDevOps: \d+ new problems? \(%s\)\.(?: \d+ warnings? open\.)?" % _AREA_LIST,
    r"SmartDevOps: \d+ problems? still open \(%s\)\." % _AREA_LIST,
    r"SmartDevOps: problem cleared \(%s\)\. (?:Nothing open\.|\d+ problems?, \d+ warnings? open\.)" % _AREA_LIST,
    r"SmartDevOps morning: \d+ problems?, \d+ warnings? \((?:%s)?\)\." % _AREA_LIST,
    r"SmartDevOps alerts on: \d+ problems?, \d+ warnings? open\.",
    re.escape(TEST_TEXT),
)]
HELD = re.compile(r" \(\+\d+ held\)$")


def is_template(text: str) -> bool:
    """Every text that may leave the Pi matches one of the fixed templates (with an optional '+k held')."""
    return any(p.fullmatch(HELD.sub("", text)) for p in TEMPLATES)


# ---- sender (D101, D102) --------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def telegram_send(token: str, chat: str, text: str, opener=None) -> tuple[bool, str]:
    """One POST to api.telegram.org. Returns (ok, short reason). The token never appears in the reason."""
    if not is_template(text):
        return False, "refused: text is not a template"
    opener = opener or urllib.request.build_opener(_NoRedirect)
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(API % urllib.parse.quote(token, safe=":"), data=data, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with opener.open(req, timeout=TIMEOUT) as r:
            status = r.status
            body = r.read(READ_LIMIT)
    except urllib.error.HTTPError as exc:
        return False, "HTTP %d" % exc.code
    except TimeoutError:
        return False, "timeout"
    except urllib.error.URLError as exc:
        return False, "timeout" if "timed out" in str(exc.reason) else "no network"
    except OSError:
        return False, "no network"
    try:
        ok = status == 200 and json.loads(body.decode("utf-8", "replace")).get("ok") is True
    except ValueError:
        ok = False
    return (True, "sent") if ok else (False, "HTTP %d, not ok" % status)


# ---- the engine (D103, D104) ----------------------------------------------------------------

def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        from datetime import timezone
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _hm(text: str) -> tuple[int, int]:
    h, m = text.split(":")
    return int(h), int(m)


def in_quiet(local: datetime, quiet: str) -> bool:
    if not quiet:
        return False
    a, b = quiet.split("-")
    start, end = _hm(a), _hm(b)
    now = (local.hour, local.minute)
    return (start <= now < end) if start <= end else (now >= start or now < end)


class Engine:
    def __init__(self, store: Store, token: str = "", chat: str = "", summary: str = "07:00", quiet: str = "23:00-07:00",
                 max_per_day: int = 6, send: Callable[[str, str, str], tuple[bool, str]] = telegram_send,
                 now: Callable[[], datetime] = utcnow, tz=None, gather=None):
        self.store = store
        self.token, self.chat = token, chat
        self.summary, self.quiet, self.max_per_day = summary, quiet, max_per_day
        self.send_fn = send
        self.now = now
        self.tz = tz                       # None: the Pi's local time
        self.gather = gather or (lambda now: handbook.gather(self.store, now))
        self.lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.token and self.chat)

    def local(self, t: datetime) -> datetime:
        return t.astimezone(self.tz) if self.tz is not None else t.astimezone()

    # store helpers (callers hold store.lock, so settings go through the open connection)
    @staticmethod
    def _get(conn, key: str) -> str | None:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _set(conn, key: str, value: str) -> None:
        conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def _rows(self, conn) -> dict[str, dict]:
        cols = ("key", "area", "level", "title", "first_seen", "last_sent", "muted_until", "open")
        return {r[0]: dict(zip(cols, r)) for r in conn.execute("SELECT %s FROM alert_item" % ", ".join(cols))}

    def _sent_today(self, conn, now: datetime) -> int:
        local = self.local(now)
        start = local.replace(hour=0, minute=0, second=0, microsecond=0)
        return conn.execute("SELECT COUNT(*) FROM alert_sent WHERE at >= ? AND kind != 'test' AND result = 'sent'",
                            (iso(start),)).fetchone()[0]

    def _deliver(self, conn, now: datetime, kind: str, text: str) -> None:
        """Send one message within the daily cap; a held one is counted into the next message."""
        held = int(self._get(conn, "alerts_held") or 0)
        if self._sent_today(conn, now) >= self.max_per_day:
            self._set(conn, "alerts_held", str(held + 1))
            conn.execute("INSERT INTO alert_sent (at, kind, text, result) VALUES (?, ?, ?, ?)", (iso(now), kind, text, "held: daily cap"))
            return
        if held:
            text += " (+%d held)" % held
        ok, reason = self.send_fn(self.token, self.chat, text)
        if ok and held:
            self._set(conn, "alerts_held", "0")
        conn.execute("INSERT INTO alert_sent (at, kind, text, result) VALUES (?, ?, ?, ?)", (iso(now), kind, text, reason))

    def evaluate(self) -> list[str]:
        """One pass: update the item table and send what is due. Returns the kinds sent or held (for tests)."""
        now = self.now()
        local = self.local(now)
        views = self.gather(now)
        items = handbook.attention_items(views["host"], views["services"], views["databases"], views["apps"],
                                         views["network"], views["logs"])
        current: dict[str, dict] = {}
        for i in items:
            if i.get("level") not in ("bad", "warn"):
                continue
            k = item_key(i.get("area"), i.get("title"))
            if k not in current or i["level"] == "bad":
                current[k] = {"area": area_name(i.get("area")), "level": i["level"], "title": i.get("title") or ""}
        out: list[str] = []
        with self.lock, self.store.lock:
            conn = self.store.open()
            try:
                rows = self._rows(conn)
                for r in rows.values():                    # expired mutes
                    if r["muted_until"] and (_parse(r["muted_until"]) or now) <= now:
                        conn.execute("UPDATE alert_item SET muted_until = NULL WHERE key = ?", (r["key"],))
                        r["muted_until"] = None
                started = bool(self._get(conn, "alerts_started"))
                new_bad, reminders, cleared = [], [], []
                for k, c in current.items():
                    r = rows.get(k)
                    muted = bool(r and r["muted_until"])
                    if r is None or not r["open"]:
                        conn.execute("INSERT INTO alert_item (key, area, level, title, first_seen, open) VALUES (?, ?, ?, ?, ?, 1) "
                                     "ON CONFLICT(key) DO UPDATE SET area = excluded.area, level = excluded.level, title = excluded.title, "
                                     "first_seen = excluded.first_seen, last_sent = NULL, open = 1",
                                     (k, c["area"], c["level"], c["title"], iso(now)))
                        if c["level"] == "bad" and not muted:
                            new_bad.append(k)
                        continue
                    conn.execute("UPDATE alert_item SET area = ?, level = ?, title = ? WHERE key = ?", (c["area"], c["level"], c["title"], k))
                    if muted or c["level"] != "bad":
                        continue
                    if r["level"] != "bad":                # a warning that became a problem
                        new_bad.append(k)
                    elif r["last_sent"] and now - (_parse(r["last_sent"]) or now) >= timedelta(hours=REMIND_HOURS):
                        reminders.append(k)
                for k, r in rows.items():
                    if r["open"] and k not in current:
                        conn.execute("UPDATE alert_item SET open = 0 WHERE key = ?", (k,))
                        if r["level"] == "bad" and r["last_sent"] and not r["muted_until"]:
                            cleared.append(k)
                open_now = {k: c for k, c in current.items() if not (rows.get(k) or {}).get("muted_until")}
                problems = sum(1 for c in open_now.values() if c["level"] == "bad")
                warnings = sum(1 for c in open_now.values() if c["level"] == "warn")
                if not self.configured:
                    conn.commit()
                    return out
                if not started:
                    # First run with a channel: one message, and what is open now counts as known (no flood).
                    self._deliver(conn, now, "first", t_first(problems, warnings))
                    conn.execute("UPDATE alert_item SET last_sent = ? WHERE open = 1 AND level = 'bad'", (iso(now),))
                    self._set(conn, "alerts_started", iso(now))
                    self._set(conn, "alerts_summary_day", local.date().isoformat() if self._past_summary(local) else "")
                    conn.commit()
                    return ["first"]
                quiet = in_quiet(local, self.quiet)
                if new_bad:
                    self._deliver(conn, now, "problem", t_new(len(new_bad), [current[k]["area"] for k in new_bad], warnings))
                    conn.executemany("UPDATE alert_item SET last_sent = ? WHERE key = ?", [(iso(now), k) for k in new_bad])
                    out.append("problem")
                if cleared:
                    self._deliver(conn, now, "cleared", t_cleared([rows[k]["area"] for k in cleared], problems, warnings))
                    out.append("cleared")
                if reminders and not quiet:
                    self._deliver(conn, now, "reminder", t_reminder(len(reminders), [current[k]["area"] for k in reminders]))
                    conn.executemany("UPDATE alert_item SET last_sent = ? WHERE key = ?", [(iso(now), k) for k in reminders])
                    out.append("reminder")
                if not quiet and self._past_summary(local) and self._get(conn, "alerts_summary_day") != local.date().isoformat():
                    self._set(conn, "alerts_summary_day", local.date().isoformat())
                    if problems or warnings:
                        self._deliver(conn, now, "summary", t_summary(problems, warnings, [c["area"] for c in open_now.values()]))
                        out.append("summary")
                conn.execute("DELETE FROM alert_sent WHERE at < ?", (iso(now - timedelta(days=KEEP_DAYS)),))
                conn.commit()
            finally:
                conn.close()
        return out

    def _past_summary(self, local: datetime) -> bool:
        return (local.hour, local.minute) >= _hm(self.summary)

    def test(self) -> tuple[bool, str]:
        """D106: one test message, logged as kind 'test'."""
        if not self.configured:
            return False, "alerts off: SDO_TELEGRAM_TOKEN and SDO_TELEGRAM_CHAT are not set"
        ok, reason = self.send_fn(self.token, self.chat, TEST_TEXT)
        with self.store.lock:
            conn = self.store.open()
            try:
                conn.execute("INSERT INTO alert_sent (at, kind, text, result) VALUES (?, ?, ?, ?)", (iso(self.now()), "test", TEST_TEXT, reason))
                conn.commit()
            finally:
                conn.close()
        return ok, reason

    def mute(self, key: str, days: int = 7) -> bool:
        days = max(1, min(int(days), MUTE_DAYS_MAX))
        return self._set_mute(key, iso(self.now() + timedelta(days=days)))

    def unmute(self, key: str) -> bool:
        return self._set_mute(key, None)

    def _set_mute(self, key: str, until: str | None) -> bool:
        with self.store.lock:
            conn = self.store.open()
            try:
                n = conn.execute("UPDATE alert_item SET muted_until = ? WHERE key = ? AND open = 1", (until, key)).rowcount
                conn.commit()
            finally:
                conn.close()
        return n > 0

    def start(self) -> threading.Thread:
        def loop():
            time.sleep(EVERY_SECONDS)
            while True:
                try:
                    self.evaluate()
                except Exception:          # the sender never raises with the token in the text
                    log.exception("alerts evaluation failed")
                time.sleep(EVERY_SECONDS)

        t = threading.Thread(target=loop, name="alerts", daemon=True)
        t.start()
        return t

    # ---- the page (D105) ----
    def view(self) -> dict:
        now = self.now()
        # GUIDE-1: guidance for the open items, from the current "Needs a look" list (matched by key)
        guides: dict[str, dict | None] = {}
        try:
            v = self.gather(now)
            for i in handbook.attention_items(v["host"], v["services"], v["databases"], v["apps"], v["network"], v["logs"]):
                guides.setdefault(item_key(i.get("area"), i.get("title")), guide_mod.guide(i))
        except Exception:          # a broken view must not hide the alerts page
            log.exception("guidance for the alerts page failed")
        conn = self.store.open()
        try:
            rows = list(self._rows(conn).values())
            sent = [dict(zip(("at", "kind", "text", "result"), r)) for r in conn.execute(
                "SELECT at, kind, text, result FROM alert_sent WHERE at >= ? ORDER BY id DESC", (iso(now - timedelta(days=KEEP_DAYS)),))]
        finally:
            conn.close()
        open_rows = sorted([r for r in rows if r["open"]], key=lambda r: (r["level"] != "bad", r["first_seen"]))
        last_ok = next((s for s in sent if s["result"] == "sent"), None)
        last_err = next((s for s in sent if s["result"] not in ("sent",) and not s["result"].startswith("held")), None)
        return {
            "configured": self.configured,
            "started": bool(self.store.get_setting("alerts_started")),
            "settings": {"summary": self.summary, "quiet": self.quiet or None, "max_per_day": self.max_per_day},
            # "id", not "key": a key named like a secret is masked on the way to the page (lesson of D54)
            "open": [{"id": r["key"], "area": r["area"], "level": r["level"], "title": r["title"], "since": r["first_seen"],
                      "last_sent": r["last_sent"], "muted_until": r["muted_until"], "guide": guides.get(r["key"])} for r in open_rows],
            "sent": sent,
            "counts": {"problems": sum(1 for r in open_rows if r["level"] == "bad" and not r["muted_until"]),
                       "warnings": sum(1 for r in open_rows if r["level"] == "warn" and not r["muted_until"]),
                       "muted": sum(1 for r in open_rows if r["muted_until"]),
                       "sent_7d": sum(1 for s in sent if s["result"] == "sent" and s["kind"] != "test")},
            "last_sent": last_ok["at"] if last_ok else None,
            "last_error": {"at": last_err["at"], "reason": last_err["result"]} if last_err else None,
        }

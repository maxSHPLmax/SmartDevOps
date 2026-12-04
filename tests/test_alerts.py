"""ALERT-1 (D99 to D107): Telegram alerts with counts and area names only. Synthetic data; no test calls Telegram."""
import support  # noqa: F401
import io
import json
import sqlite3
import unittest
import urllib.error
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

from smartdevops import alerts, config, run
from smartdevops.store import Store

T0 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)       # local time = UTC in these tests
LEAKS = ("app-four", "7101", "/var/lib", "192.0.2.40", "hunter2xyz", "pi-test")


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def item(level, area, title, why="why with /var/lib/app-four and 192.0.2.40 and password=hunter2xyz"):
    return {"level": level, "area": area, "title": title, "why": why}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()
        self.items = []
        self.sent = []
        self.clock = Clock(T0)
        self.ok = True
        self.engine = self.make()

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, token="123:abc-token-value", chat="42", **kw):
        def send(token, chat, text):
            self.sent.append(text)
            return (True, "sent") if self.ok else (False, "HTTP 401")

        def gather(now):
            empty = {"snapshot": None}
            return {"host": {"attention": list(self.items)}, "services": empty, "databases": empty, "apps": empty,
                    "network": empty, "logs": empty}
        return alerts.Engine(self.store, token=token, chat=chat, send=send, now=self.clock, tz=timezone.utc, gather=gather, **kw)

    def run_at(self, delta=timedelta(0)):
        self.clock.t = self.clock.t + delta
        return self.engine.evaluate()

    def start(self):
        """The first evaluation with a channel: the 'alerts on' message."""
        self.assertEqual(self.engine.evaluate(), ["first"])
        self.sent.clear()


class KeyAndTemplateTests(unittest.TestCase):
    def test_numbers_ignored_in_keys(self):
        self.assertEqual(alerts.item_key("Logs", "app-four: 6 errors in 24 h"), alerts.item_key("Logs", "app-four: 9 errors in 24 h"))
        self.assertNotEqual(alerts.item_key("Logs", "a"), alerts.item_key("Network", "a"))

    def test_templates(self):
        cases = [alerts.t_new(1, ["Pi"], 0), alerts.t_new(2, ["Logs", "Pi"], 3), alerts.t_reminder(1, ["Disk"]),
                 alerts.t_cleared(["Services"], 0, 0), alerts.t_cleared(["Services"], 1, 2), alerts.t_summary(0, 3, ["Logs", "Network", "Databases"]),
                 alerts.t_first(0, 1), alerts.TEST_TEXT, alerts.t_new(1, ["Weird area"], 0) + " (+3 held)"]
        self.assertEqual(cases[0], "SmartDevOps: 1 new problem (Pi).")
        self.assertEqual(cases[1], "SmartDevOps: 2 new problems (Pi, Logs). 3 warnings open.")
        self.assertEqual(cases[4], "SmartDevOps: problem cleared (Services). 1 problem, 2 warnings open.")
        self.assertEqual(cases[5], "SmartDevOps morning: 0 problems, 3 warnings (Databases, Network, Logs).")
        self.assertIn("(Other)", cases[8])
        for c in cases:
            self.assertTrue(alerts.is_template(c), c)
        for bad in ("SmartDevOps: 1 new problem (app-four).", "hello", "SmartDevOps: 1 new problem (Pi). password=x"):
            self.assertFalse(alerts.is_template(bad), bad)

    def test_sender_refuses_non_template_text(self):
        ok, reason = alerts.telegram_send("t", "c", "SmartDevOps: 1 new problem (app-four).", opener=object())
        self.assertEqual((ok, reason), (False, "refused: text is not a template"))


class TimingTests(Base):
    def test_first_run_no_flood(self):
        self.items = [item("bad", "Pi", "Kernel: under-voltage"), item("warn", "Logs", "x: 3 errors")]
        self.assertEqual(self.engine.evaluate(), ["first"])
        self.assertEqual(self.sent, ["SmartDevOps alerts on: 1 problem, 1 warning open."])
        self.sent.clear()
        self.assertEqual(self.run_at(timedelta(minutes=1)), [])
        self.assertEqual(self.sent, [])

    def test_new_problems_in_one_message(self):
        self.start()
        self.items = [item("bad", "Pi", "a"), item("bad", "Services", "b failed"), item("warn", "Logs", "c")]
        self.assertEqual(self.run_at(timedelta(minutes=1)), ["problem"])
        self.assertEqual(self.sent, ["SmartDevOps: 2 new problems (Pi, Services). 1 warning open."])
        self.assertEqual(self.run_at(timedelta(minutes=1)), [])         # already known

    def test_count_change_is_not_new(self):
        self.start()
        self.items = [item("bad", "Logs", "app: 6 errors")]
        self.run_at(timedelta(minutes=1))
        self.items = [item("bad", "Logs", "app: 9 errors")]
        self.assertEqual(self.run_at(timedelta(minutes=1)), [])

    def test_reminder_and_cleared(self):
        self.start()
        self.items = [item("bad", "Disk", "Root disk 96 % used")]
        self.run_at(timedelta(minutes=1))
        self.assertNotIn("reminder", self.run_at(timedelta(hours=23)))   # the next morning's summary may go out
        self.assertEqual(self.run_at(timedelta(hours=1, minutes=1)), ["reminder"])
        self.assertEqual(self.sent[-1], "SmartDevOps: 1 problem still open (Disk).")
        self.items = []
        self.assertEqual(self.run_at(timedelta(minutes=1)), ["cleared"])
        self.assertEqual(self.sent[-1], "SmartDevOps: problem cleared (Disk). Nothing open.")

    def test_summary_once_a_day_only_when_open(self):
        self.clock.t = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)
        self.start()
        self.items = [item("warn", "Databases", "x.db: no backup copy found")]
        self.assertEqual(self.run_at(timedelta(minutes=30)), [])       # 06:30, quiet
        self.assertEqual(self.run_at(timedelta(minutes=31)), ["summary"])   # 07:01
        self.assertEqual(self.sent[-1], "SmartDevOps morning: 0 problems, 1 warning (Databases).")
        self.assertEqual(self.run_at(timedelta(hours=2)), [])
        self.items = []
        self.assertEqual(self.run_at(timedelta(days=1)), [])            # nothing open: no summary

    def test_quiet_hours_hold_reminders_not_new_problems(self):
        self.clock.t = datetime(2026, 12, 4, 22, 0, tzinfo=timezone.utc)
        self.start()
        self.items = [item("bad", "Pi", "a")]
        self.run_at(timedelta(minutes=1))                              # 22:01, sent
        self.items = [item("bad", "Pi", "a"), item("bad", "Services", "b")]
        self.assertEqual(self.run_at(timedelta(hours=2)), ["problem"])    # 00:01, quiet: a new problem still goes out
        self.clock.t = datetime(2026, 12, 5, 23, 30, tzinfo=timezone.utc)
        self.assertNotIn("reminder", self.engine.evaluate())             # reminder due, but 23:30 is quiet
        self.clock.t = datetime(2026, 12, 6, 7, 30, tzinfo=timezone.utc)
        self.assertIn("reminder", self.engine.evaluate())

    def test_daily_cap_and_held_count(self):
        self.engine = self.make(max_per_day=2)
        self.start()                                                     # 1 sent today
        self.items = [item("bad", "Pi", "a")]
        self.run_at(timedelta(minutes=1))                                # 2 sent
        self.items.append(item("bad", "Services", "b"))
        self.run_at(timedelta(minutes=1))                                # held
        self.assertEqual(len(self.sent), 1)
        self.items.append(item("bad", "Disk", "c"))
        self.clock.t = datetime(2026, 12, 5, 0, 30, tzinfo=timezone.utc)    # next day
        self.engine.evaluate()
        self.assertTrue(self.sent[-1].endswith("(+1 held)"), self.sent[-1])
        self.assertTrue(alerts.is_template(self.sent[-1]))

    def test_nothing_leaves_the_pi_but_templates(self):
        self.start()
        self.items = [item("bad", "Apps", "app-four: health 500 on 127.0.0.1:7101 /var/lib/x"), item("warn", "Network", "pi-test 192.0.2.40")]
        self.run_at(timedelta(minutes=1))
        self.items = []
        self.run_at(timedelta(minutes=1))
        for text in self.sent:
            self.assertTrue(alerts.is_template(text), text)
            for leak in LEAKS:
                self.assertNotIn(leak, text)

    def test_off_without_settings(self):
        self.engine = self.make(token="", chat="")
        self.items = [item("bad", "Pi", "a")]
        self.assertEqual(self.engine.evaluate(), [])
        self.assertEqual(self.sent, [])
        v = self.engine.view()
        self.assertFalse(v["configured"])
        self.assertEqual(len(v["open"]), 1)

    def test_failed_send_is_recorded_without_token(self):
        self.ok = False
        self.start()
        v = self.engine.view()
        self.assertEqual(v["last_error"]["reason"], "HTTP 401")
        self.assertNotIn("abc-token-value", json.dumps(v))


class MuteTests(Base):
    def test_mute_and_unmute(self):
        self.start()
        self.items = [item("bad", "Pi", "a")]
        self.run_at(timedelta(minutes=1))
        key = alerts.item_key("Pi", "a")
        self.assertTrue(self.engine.mute(key, 7))
        self.assertEqual(self.run_at(timedelta(days=2)), [])              # no reminder while muted
        v = self.engine.view()
        self.assertEqual((v["counts"]["muted"], v["counts"]["problems"]), (1, 0))
        self.assertTrue(self.engine.unmute(key))
        self.assertEqual(self.run_at(timedelta(minutes=1)), ["reminder"])
        self.assertFalse(self.engine.mute("Pi|nothing", 7))

    def test_mute_expires(self):
        self.start()
        self.items = [item("bad", "Pi", "a")]
        self.run_at(timedelta(minutes=1))
        self.engine.mute(alerts.item_key("Pi", "a"), 1)
        self.run_at(timedelta(days=1, minutes=1))
        self.assertIsNone(self.engine.view()["open"][0]["muted_until"])


class SenderTests(unittest.TestCase):
    class Resp:
        def __init__(self, status, body):
            self.status, self.body = status, body

        def read(self, n):
            return self.body[:n]

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Opener:
        def __init__(self, result):
            self.result, self.seen = result, []

        def open(self, req, timeout):
            self.seen.append((req.full_url, req.data, timeout))
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

    def test_ok_and_request(self):
        op = self.Opener(self.Resp(200, b'{"ok":true,"result":{}}'))
        self.assertEqual(alerts.telegram_send("123:abc", "42", alerts.TEST_TEXT, opener=op), (True, "sent"))
        url, data, timeout = op.seen[0]
        self.assertTrue(url.startswith("https://api.telegram.org/bot123:abc/sendMessage"))
        self.assertIn(b"chat_id=42", data)
        self.assertEqual(timeout, 5.0)

    def test_errors_have_no_token(self):
        cases = [(urllib.error.HTTPError("https://api.telegram.org/bot123:abc/x", 401, "Unauthorized", {}, None), "HTTP 401"),
                 (urllib.error.URLError("timed out"), "timeout"), (urllib.error.URLError("Name or service not known"), "no network"),
                 (TimeoutError(), "timeout"), (self.Resp(200, b'{"ok":false}'), "HTTP 200, not ok")]
        for result, want in cases:
            ok, reason = alerts.telegram_send("123:abc", "42", alerts.TEST_TEXT, opener=self.Opener(result))
            self.assertFalse(ok)
            self.assertEqual(reason, want)
            self.assertNotIn("abc", reason)


class ApiAndCommandTests(unittest.TestCase):
    def setUp(self):
        from smartdevops.__main__ import build_app
        from smartdevops.collect_services import ServicesCollector
        self.tmp = support.TempDir()
        cfg = config.load({"SDO_DATA_DIR": str(self.tmp.path), "SDO_WEB_DIR": str(support.ROOT / "web"),
                           "SDO_PORTS_FILE": str(self.tmp.path / "n.json"), "SDO_DBS_FILE": str(self.tmp.path / "n2.json"),
                           "SDO_LOGS_FILE": str(self.tmp.path / "n3.json"), "SDO_TELEGRAM_TOKEN": "123:abc-token-value",
                           "SDO_TELEGRAM_CHAT": "42"})
        self.cfg = cfg
        store = Store(cfg.db_path)
        store.setup()
        quiet = run.Runner(run.ALLOWED, lambda argv, timeout: (0, b"", b""))
        svc = ServicesCollector(store, quiet, ports_file=self.tmp.path / "none.json", ports_request=cfg.ports_request)
        self.sent = []
        eng = alerts.Engine(store, token=cfg.telegram_token, chat=cfg.telegram_chat, tz=timezone.utc,
                            send=lambda t, c, text: (self.sent.append(text) or (True, "sent")),
                            gather=lambda now: {"host": {"attention": [item("bad", "Pi", "Kernel: under-voltage")]},
                                                "services": {"snapshot": None}, "databases": {"snapshot": None},
                                                "apps": {"snapshot": None}, "network": {"snapshot": None}, "logs": {"snapshot": None}})
        self.app = build_app(cfg, services=svc, apps=support.quiet_apps(store, self.tmp.path), alerts=eng)
        eng.evaluate()
        self.app.auth.set_password("correct horse battery", iterations=1000)
        self.live = support.LiveServer(self.app)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_view_mute_need_sign_in(self):
        for method, path in (("GET", "/api/alerts"), ("POST", "/api/alerts/mute"), ("POST", "/api/alerts/unmute")):
            r, _ = self.live.request(method, path, body={} if method == "POST" else None)
            self.assertEqual(r.status, 401, path)
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        cookie = r.getheader("Set-Cookie").split(";", 1)[0]
        r, raw = self.live.request("GET", "/api/alerts", cookie=cookie)
        d = json.loads(raw)
        self.assertTrue(d["configured"])
        self.assertNotIn("abc-token-value", raw.decode())
        self.assertNotIn('"42"', raw.decode())
        key = d["open"][0]["id"]
        self.assertEqual(key, "Pi|Kernel: under-voltage")
        r, _ = self.live.request("POST", "/api/alerts/mute", {"id": key, "days": 7}, cookie=cookie)
        self.assertEqual(r.status, 200)
        r, raw = self.live.request("GET", "/api/alerts", cookie=cookie)
        self.assertIsNotNone(json.loads(raw)["open"][0]["muted_until"])
        r, _ = self.live.request("POST", "/api/alerts/unmute", {"id": key}, cookie=cookie)
        self.assertEqual(r.status, 200)
        r, _ = self.live.request("POST", "/api/alerts/mute", {"id": key, "days": "7"}, cookie=cookie)
        self.assertEqual(r.status, 400)
        r, _ = self.live.request("POST", "/api/alerts/mute", {"id": "Pi|none"}, cookie=cookie)
        self.assertEqual(r.status, 404)

    def test_alert_test_command(self):
        from smartdevops import __main__ as m
        calls = []
        orig = alerts.telegram_send
        alerts.Engine.__init__.__defaults__   # noqa: B018 (the default sender is looked up at construction)
        try:
            m_make = m.make_alerts

            def fake_make(config, store):
                e = m_make(config, store)
                e.send_fn = lambda t, c, text: (calls.append(text) or (True, "sent"))
                return e
            m.make_alerts = fake_make
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(m.alert_test(self.cfg), 0)
            self.assertEqual(out.getvalue().strip(), "sent")
            self.assertEqual(calls, [alerts.TEST_TEXT])
            off = config.load({"SDO_DATA_DIR": str(self.tmp.path)})
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(m.alert_test(off), 1)
            self.assertIn("alerts off", out.getvalue())
        finally:
            m.make_alerts = m_make
            alerts.telegram_send = orig


class ConfigAndDeployTests(unittest.TestCase):
    def test_settings(self):
        c = config.load({"SDO_ALERT_SUMMARY": "08:15", "SDO_ALERT_QUIET": "", "SDO_ALERT_MAX_PER_DAY": "3"})
        self.assertEqual((c.alert_summary, c.alert_quiet, c.alert_max_per_day), ("08:15", "", 3))
        self.assertNotIn("abc", repr(config.load({"SDO_TELEGRAM_TOKEN": "abc-token"})))
        for bad in ({"SDO_ALERT_SUMMARY": "7"}, {"SDO_ALERT_QUIET": "late"}):
            with self.assertRaises(config.ConfigError):
                config.load(bad)

    def test_migration_and_wrapper(self):
        tmp = support.TempDir()
        try:
            Store(tmp.path / "s.sqlite3").setup()
            conn = sqlite3.connect(tmp.path / "s.sqlite3")
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            conn.close()
            self.assertTrue({"alert_item", "alert_sent"} <= names)
        finally:
            tmp.cleanup()
        text = (support.ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
        self.assertIn("ALERTBIN=/usr/local/bin/smartdevops-alert-test", text)
        self.assertIn("--preserve-env=SDO_TELEGRAM_TOKEN,SDO_TELEGRAM_CHAT", text)
        self.assertNotRegex(text, r"SDO_TELEGRAM_TOKEN=\"\\\$")          # never on the command line
        env = (support.ROOT / "deploy" / "smartdevops.env.example").read_text(encoding="utf-8")
        for key in ("SDO_TELEGRAM_TOKEN=\n", "SDO_TELEGRAM_CHAT=\n", "SDO_ALERT_SUMMARY=07:00", "SDO_ALERT_QUIET=23:00-07:00", "SDO_ALERT_MAX_PER_DAY=6"):
            self.assertIn(key, env)


if __name__ == "__main__":
    unittest.main()

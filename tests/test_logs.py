"""S6 (D61 to D69): the logs helper, the logs collector, /api/logs and "Needs a look". Synthetic data only."""
import support  # noqa: F401
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from smartdevops import collect_logs as cl
from smartdevops import config, mask, run
from smartdevops import logs_helper as lh
from smartdevops.store import Store, iso

NOW = datetime(2026, 12, 4, 12, 0, 0, tzinfo=timezone.utc)
OWN = ("app-one", "app-two", "app-four-collector")


def us(t: datetime) -> int:
    return int(t.timestamp() * 1_000_000)


def jline(t, prio, unit, msg, transport=None, cursor=None):
    d = {"__CURSOR": cursor or "c-%s-%s-%s" % (us(t), unit, abs(hash(msg)) % 10**8), "__REALTIME_TIMESTAMP": str(us(t)),
         "__MONOTONIC_TIMESTAMP": "1", "_BOOT_ID": "b0", "PRIORITY": str(prio), "MESSAGE": msg}
    if transport == "kernel":
        d["_TRANSPORT"] = "kernel"
    else:
        d["_SYSTEMD_UNIT"] = unit
        d["SYSLOG_IDENTIFIER"] = unit.removesuffix(".service")
    return json.dumps(d)


TRACE = [
    "Traceback (most recent call last):",
    '  File "/opt/app-four/collector/read.py", line 88, in poll',
    "    frame = bus.read(addr, timeout=5)",
    '  File "/opt/app-four/collector/bus.py", line 141, in read',
    '    raise ReadTimeout(f"bus adapter at {host}:{port} did not answer in {t} s")',
    "ReadTimeout: bus adapter at 192.0.2.40:9999 did not answer in 5 s",
]


def journal_all():
    """Warning and above for every unit (what `logs-all` returns)."""
    t = NOW - timedelta(hours=8)
    return [
        jline(t, 2, "kernel", "hwmon hwmon1: Undervoltage detected!", transport="kernel"),
        jline(t + timedelta(minutes=5), 4, "kernel", "mmc0: Card stuck being busy! __mmc_poll_for_busy", transport="kernel"),
        jline(t + timedelta(hours=1), 4, "tailscaled.service", "magicsock: disco: node now using 198.51.100.7:41641"),
        jline(t + timedelta(hours=2), 4, "tailscaled.service", "magicsock: disco: node now using 198.51.100.9:41642"),
        jline(t + timedelta(hours=3), 3, "app-two.service", "notify failed: 401 from api.example.net token=abcd1234secret"),
    ]


def journal_unit(unit):
    t = NOW - timedelta(hours=2)
    if unit == "app-four-collector.service":
        lines = [jline(t + timedelta(milliseconds=10 * i), 6, unit, ln) for i, ln in enumerate(TRACE)]
        # another unit's line in between does not break the traceback
        lines.insert(3, jline(t + timedelta(milliseconds=15), 6, "app-one.service", "INFO unrelated"))
        lines.append(jline(t + timedelta(minutes=1), 6, unit, "INFO collector cycle done in 3.2 s"))
        lines.append(jline(t + timedelta(minutes=2), 6, unit, "2026-12-04 10:02:00 WARNING upstream slow: 4.8 s (limit 3 s)"))
        return lines
    if unit == "app-two.service":
        return [jline(NOW - timedelta(hours=5), 3, unit, "notify failed: 401 from api.example.net token=abcd1234secret"),
                jline(NOW - timedelta(hours=1), 6, unit, "ERROR:notify:POST /api/notify failed: 500 Bearer abcdefghijklmnop"),
                jline(NOW - timedelta(minutes=50), 6, unit, "CRITICAL database gone")]
    return []


def fake_exec(seen, env_units=OWN, fail=()):
    def ex(argv, timeout):
        seen.append(argv)
        unit = next((a[len("--unit="):] for a in argv if a.startswith("--unit=")), None)
        if (unit or "all") in fail:
            return 1, b"", b"no"
        out = journal_unit(unit) if unit else journal_all()
        return 0, ("\n".join(out) + "\n").encode(), b""
    return ex


def write_env(path, units="app-one,app-two.service,app-four-collector,bad name,-x"):
    path.write_text("# SmartDevOps settings\nSDO_PORT=8097\nSDO_SECRET_KEY=s3cr3t-value-123\nSDO_DB_PASSWORD='hunter2-xyz'\n"
                    "SDO_OWN_UNITS=%s\n" % units, encoding="utf-8")
    return path


class AllowListTests(unittest.TestCase):
    def setUp(self):
        self.r = run.Runner(run.LOGS_ALLOWED, lambda a, t: (0, b"", b""))

    def test_logs_all_takes_no_argument(self):
        argv = self.r.argv_for("logs-all")
        self.assertEqual(argv[0], "/usr/bin/journalctl")
        self.assertIn("--priority=warning", argv)
        self.assertIn("--output-fields=PRIORITY,_SYSTEMD_UNIT,_SYSTEMD_USER_UNIT,USER_UNIT,SYSLOG_IDENTIFIER,MESSAGE,_TRANSPORT", argv)
        with self.assertRaises(run.CommandNotAllowed):
            self.r.argv_for("logs-all", ["--unit=app-one.service"])

    def test_logs_unit_takes_exactly_one_unit(self):
        self.assertEqual(self.r.argv_for("logs-unit", ["--unit=app-one.service"])[-1], "--unit=app-one.service")
        self.assertNotIn("--priority=warning", self.r.argv_for("logs-unit", ["--unit=app-one.service"]))
        for bad in (["--unit=app-one"], ["--unit=-x.service"], ["-n", "99"], ["--unit=a.service", "--unit=b.service"],
                    ["--unit=a.service --since=-100d"], ["--grep=x"]):
            with self.assertRaises(run.CommandNotAllowed, msg=bad):
                self.r.argv_for("logs-unit", bad)

    def test_logs_entries_not_in_app_lists(self):
        for name in ("logs-all", "logs-unit"):
            self.assertNotIn(name, run.ALLOWED)
            self.assertNotIn(name, run.HELPER_ALLOWED)

    def test_output_limit_per_entry(self):
        big = b"x" * (300 * 1024)
        r = run.Runner(run.LOGS_ALLOWED, lambda a, t: (0, big, b""))
        res = r.run("logs-all")
        self.assertFalse(res.truncated)
        self.assertEqual(len(res.stdout), len(big))
        r2 = run.Runner(run.ALLOWED, lambda a, t: (0, big, b""))
        self.assertTrue(r2.run("timers").truncated)


class S6bLimitTests(unittest.TestCase):
    """D71: 20000 lines and 16 MiB per call; a call that reaches its limit is named."""

    def test_limits_in_both_entries(self):
        r = run.Runner(run.LOGS_ALLOWED, lambda a, t: (0, b"", b""))
        for name, args in (("logs-all", []), ("logs-unit", ["--unit=app-one.service"])):
            argv = r.argv_for(name, args)
            self.assertEqual(argv[argv.index("-n") + 1], "20000")
            self.assertEqual(run.LOGS_ALLOWED[name].max_output, 16 * 1024 * 1024)
        with self.assertRaises(run.CommandNotAllowed):
            r.argv_for("logs-unit", ["--unit=a.service", "--unit=b.service"])

    def flood(self, n, cut=False):
        t = NOW - timedelta(hours=1)
        lines = "\n".join(jline(t + timedelta(seconds=i), 4, "tailscaled.service", "warn %d" % i, cursor="c%d" % i)
                          for i in range(n)).encode()

        class Big(run.Runner):
            def run(self, name, args=()):
                res = super().run(name, args)
                res.truncated = cut and name == "logs-all"
                return res
        return lh.collect(Big(run.LOGS_ALLOWED, lambda a, to: (0, lines if "--priority=warning" in a else b"", b"")),
                          env_file=Path("none.env"))

    def test_limit_reached_at_exactly_the_line_limit(self):
        self.assertEqual(self.flood(20000)["limit"], ["all units"])
        self.assertEqual(self.flood(19999)["limit"], [])
        self.assertEqual(self.flood(10, cut=True)["limit"], ["all units"])

    def test_view_passes_limit_on(self):
        tmp = support.TempDir()
        try:
            store = Store(tmp.path / "s.sqlite3")
            store.setup()
            f = tmp.path / "logs.json"
            f.write_text(json.dumps({"written_at": iso(NOW), "groups": [], "lines": 20000, "limit": ["all units"], "errors": []}), encoding="utf-8")
            cl.LogsCollector(store, logs_file=f, now=lambda: NOW).run_once()
            v = cl.logs_view(store, now=NOW)
            self.assertEqual(v["counts"]["limit"], ["all units"])
            self.assertEqual(v["snapshot"]["helper"]["limit"], ["all units"])
            # an S6 file with the old `truncated` list still shows
            f.write_text(json.dumps({"written_at": iso(NOW), "groups": [], "truncated": ["app-one.service"], "errors": []}), encoding="utf-8")
            cl.LogsCollector(store, logs_file=f, now=lambda: NOW).run_once()
            self.assertEqual(cl.logs_view(store, now=NOW)["counts"]["limit"], ["app-one.service"])
        finally:
            tmp.cleanup()


def uline(t, unit, user_unit, msg, prio=3, cursor=None):
    d = json.loads(jline(t, prio, unit, msg, cursor=cursor))
    if user_unit is not None:
        d["_SYSTEMD_USER_UNIT"] = user_unit
    return json.dumps(d)


class S6bUserUnitTests(unittest.TestCase):
    """D72: a user service gets its own group under its user manager."""

    def test_two_user_services_two_groups(self):
        t = NOW - timedelta(hours=1)
        text = "\n".join([
            uline(t, "user@1000.service", "app-five-vnc.service", "Failed with result 'exit-code'.", cursor="a"),
            uline(t + timedelta(seconds=40), "user@1000.service", "app-five-vnc.service", "Failed with result 'exit-code'.", cursor="b"),
            uline(t, "user@1000.service", "app-six-sync.service", "Failed with result 'exit-code'.", cursor="c"),
        ])
        groups = lh.group(lh.entries(lh.parse_journal(text), set()))
        self.assertEqual(sorted((g["user_unit"], g["count"]) for g in groups),
                         [("app-five-vnc.service", 2), ("app-six-sync.service", 1)])
        self.assertTrue(all(g["unit"] == "user@1000.service" for g in groups))

    def test_bad_or_stray_user_unit_ignored(self):
        t = NOW
        recs = lh.parse_journal("\n".join([
            uline(t, "user@1000.service", "-bad name", "x", cursor="a"),
            uline(t, "app-one.service", "app-five-vnc.service", "x", cursor="b"),
            uline(t, "user@1000.service", None, "x", cursor="c"),
        ]))
        self.assertEqual([r["user_unit"] for r in recs], [None, None, None])

    def test_collector_and_view(self):
        tmp = support.TempDir()
        try:
            store = Store(tmp.path / "s.sqlite3")
            store.setup()
            f = tmp.path / "logs.json"
            g1 = group("u1", "user@1000.service", "err", {cl.hour_key(NOW): 5}, iso(NOW))
            g1["user_unit"] = "app-five-vnc.service"
            g2 = group("u2", "user@1000.service", "warn", {cl.hour_key(NOW): 5}, iso(NOW))
            g2["user_unit"] = "app-five-vnc.service"
            g3 = group("u3", "user@1000.service", "err", {cl.hour_key(NOW): 1}, iso(NOW), message="other")
            g3["user_unit"] = "app-six-sync.service"
            f.write_text(json.dumps({"written_at": iso(NOW), "groups": [g1, g2, g3], "limit": [], "errors": []}), encoding="utf-8")
            col = cl.LogsCollector(store, own_units=("user@1000",), logs_file=f, now=lambda: NOW)
            col.run_once()
            v = cl.logs_view(store, now=NOW)
            self.assertTrue(all(g["kind"] == "system" for g in v["snapshot"]["groups"]))   # never one of your apps
            rows = {(u["unit"], u["user_unit"]): u for u in v["snapshot"]["by_service"]}
            self.assertEqual(rows[("user@1000.service", "app-five-vnc.service")]["e24"], 5)
            self.assertEqual(rows[("user@1000.service", "app-five-vnc.service")]["w24"], 5)
            self.assertEqual(rows[("user@1000.service", "app-six-sync.service")]["e24"], 1)
            self.assertEqual(v["counts"]["error_units"], 2)
            self.assertEqual(cl.attention(v), [])
            conn = store.open()
            metrics = {m for (m,) in conn.execute("SELECT metric FROM sample WHERE metric LIKE 'logs:%'")}
            conn.close()
            self.assertIn("logs:err:user@1000.service/app-five-vnc.service", metrics)
        finally:
            tmp.cleanup()


def mline(t, msg, fields, cursor, prio=3):
    """A journal line in the layout journalctl -o json gives for the user manager (seen on a Pi, names invented)."""
    d = {"__CURSOR": cursor, "__REALTIME_TIMESTAMP": str(us(t)), "__MONOTONIC_TIMESTAMP": "1", "_BOOT_ID": "b0",
         "__SEQNUM": "1", "__SEQNUM_ID": "s0", "PRIORITY": str(prio), "_SYSTEMD_UNIT": "user@1000.service",
         "SYSLOG_IDENTIFIER": "systemd", "MESSAGE": msg}
    d.update(fields)
    return json.dumps(d)


class S6cUserUnitTests(unittest.TestCase):
    """D74: the user manager names the unit it reports on in USER_UNIT."""

    def parse(self, *lines):
        return lh.parse_journal(chr(10).join(lines))

    def test_seven_fields_in_both_entries(self):
        r = run.Runner(run.LOGS_ALLOWED, lambda a, t: (0, b"", b""))
        want = "--output-fields=PRIORITY,_SYSTEMD_UNIT,_SYSTEMD_USER_UNIT,USER_UNIT,SYSLOG_IDENTIFIER,MESSAGE,_TRANSPORT"
        self.assertIn(want, r.argv_for("logs-all"))
        self.assertIn(want, r.argv_for("logs-unit", ["--unit=app-one.service"]))

    def test_manager_lines_use_user_unit(self):
        recs = self.parse(
            mline(NOW, "Failed to start app-five-vnc.service - remote screen.", {"USER_UNIT": "app-five-vnc.service"}, "a"),
            mline(NOW, "app-five-vnc.service: Failed with result 'exit-code'.",
                  {"_SYSTEMD_USER_UNIT": "init.scope", "USER_UNIT": "app-five-vnc.service"}, "b", prio=4))
        self.assertEqual([r["user_unit"] for r in recs], ["app-five-vnc.service", "app-five-vnc.service"])

    def test_own_line_of_the_service_wins(self):
        recs = self.parse(
            mline(NOW, "cannot open display", {"_SYSTEMD_USER_UNIT": "app-five-vnc.service"}, "a"),
            mline(NOW, "cannot open display", {"_SYSTEMD_USER_UNIT": "app-five-vnc.service", "USER_UNIT": "other.service"}, "b"))
        self.assertEqual([r["user_unit"] for r in recs], ["app-five-vnc.service", "app-five-vnc.service"])

    def test_other_unit_types_and_bad_values(self):
        recs = self.parse(
            mline(NOW, "x", {"USER_UNIT": "app-five-sync.timer"}, "a"),
            mline(NOW, "x", {"USER_UNIT": "not a unit"}, "b"),
            mline(NOW, "x", {"_SYSTEMD_USER_UNIT": "init.scope", "USER_UNIT": "init.scope"}, "c"),
            mline(NOW, "x", {"USER_UNIT": "-x.service"}, "d"))
        self.assertEqual([r["user_unit"] for r in recs], ["app-five-sync.timer", None, None, None])
        sysline = json.loads(jline(NOW, 3, "app-one.service", "x"))
        sysline["USER_UNIT"] = "app-five-vnc.service"
        self.assertIsNone(lh.parse_journal(json.dumps(sysline))[0]["user_unit"])

    def test_two_messages_two_groups_one_service_row(self):
        lines = []
        for i in range(10):
            t = NOW - timedelta(seconds=35 * i)
            lines.append(mline(t, "Failed to start app-five-vnc.service - remote screen.",
                               {"_SYSTEMD_USER_UNIT": "init.scope", "USER_UNIT": "app-five-vnc.service"}, "s%d" % i))
            lines.append(mline(t, "app-five-vnc.service: Failed with result 'exit-code'.",
                               {"_SYSTEMD_USER_UNIT": "init.scope", "USER_UNIT": "app-five-vnc.service"}, "r%d" % i, prio=4))
        groups = lh.group(lh.entries(lh.parse_journal(chr(10).join(lines)), set()))
        self.assertEqual(sorted((g["level"], g["count"], g["user_unit"]) for g in groups),
                         [("err", 10, "app-five-vnc.service"), ("warn", 10, "app-five-vnc.service")])
        tmp = support.TempDir()
        try:
            store = Store(tmp.path / "s.sqlite3")
            store.setup()
            f = tmp.path / "logs.json"
            f.write_text(json.dumps({"written_at": iso(NOW), "groups": groups, "limit": [], "errors": []}), encoding="utf-8")
            cl.LogsCollector(store, logs_file=f, now=lambda: NOW).run_once()
            rows = cl.logs_view(store, now=NOW)["snapshot"]["by_service"]
            self.assertEqual([(r["unit"], r["user_unit"], r["e24"], r["w24"]) for r in rows],
                             [("user@1000.service", "app-five-vnc.service", 10, 10)])
        finally:
            tmp.cleanup()


class EnvTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_own_units_line_is_used(self):
        env = write_env(self.tmp.path / "smartdevops.env")
        self.assertEqual(lh.own_units_from_env(env), ["app-one.service", "app-two.service", "app-four-collector.service"])
        seen = []
        data = lh.collect(run.Runner(run.LOGS_ALLOWED, fake_exec(seen)), env_file=env)
        text = json.dumps(data)
        for secret in ("s3cr3t-value-123", "hunter2-xyz", "SDO_SECRET_KEY", "SDO_DB_PASSWORD", "8097"):
            self.assertNotIn(secret, text)
        units = [a for argv in seen for a in argv if a.startswith("--unit=")]
        self.assertEqual(units, ["--unit=app-one.service", "--unit=app-two.service", "--unit=app-four-collector.service"])

    def test_missing_env_file_reads_all_units_only(self):
        seen = []
        data = lh.collect(run.Runner(run.LOGS_ALLOWED, fake_exec(seen)), env_file=self.tmp.path / "none.env")
        self.assertEqual(data["own_units"], [])
        self.assertEqual(len(seen), 1)
        self.assertIsNotNone(data["groups"])

    def test_export_and_quotes(self):
        p = self.tmp.path / "e.env"
        p.write_text('export SDO_OWN_UNITS="app-one, app-two"\n', encoding="utf-8")
        self.assertEqual(lh.own_units_from_env(p), ["app-one.service", "app-two.service"])


class LevelTests(unittest.TestCase):
    OWN = {"app-one.service"}

    def rec(self, prio, unit, msg):
        return {"prio": prio, "unit": unit, "msg": msg, "us": 0, "cursor": ""}

    def test_levels_and_why(self):
        c = lh.classify
        self.assertEqual(c(self.rec(2, "kernel", "x"), self.OWN), ("err", "priority 2 (crit)"))
        self.assertEqual(c(self.rec(3, "smbd.service", "x"), self.OWN)[0], "err")
        self.assertEqual(c(self.rec(4, "tailscaled.service", "x"), self.OWN), ("warn", "priority 4 (warning)"))
        lvl, why = c(self.rec(6, "app-one.service", "Traceback (most recent call last):"), self.OWN)
        self.assertEqual(lvl, "err")
        self.assertIn("traceback", why)
        self.assertEqual(c(self.rec(6, "app-one.service", "ERROR:root:boom"), self.OWN)[0], "err")
        self.assertIn("CRITICAL", c(self.rec(5, "app-one.service", "12:00 CRITICAL disk"), self.OWN)[1])
        self.assertEqual(c(self.rec(6, "app-one.service", "WARNING slow"), self.OWN)[0], "warn")
        self.assertEqual(c(self.rec(7, "app-one.service", "[WARN] slow"), self.OWN)[0], "warn")

    def test_ignored(self):
        c = lh.classify
        self.assertIsNone(c(self.rec(6, "smbd.service", "ERROR from a host unit at info"), self.OWN))
        self.assertIsNone(c(self.rec(6, "app-one.service", "INFO all good"), self.OWN))
        self.assertIsNone(c(self.rec(6, "app-one.service", "processed ERRORS_TABLE"), self.OWN))
        self.assertIsNone(c(self.rec(6, "app-one.service", "x" * 90 + " ERROR late in the line"), self.OWN))


class GroupingTests(unittest.TestCase):
    def test_repeats_form_one_group(self):
        recs = []
        for i in range(300):
            t = NOW - timedelta(minutes=i)
            recs.append({"cursor": str(i), "us": us(t), "prio": 3, "unit": "app-one.service",
                         "msg": "timeout after %d ms talking to 192.0.2.%d:%d request %x on /var/lib/app-one/q%d.db" % (
                             100 + i, i % 250, 8000 + i, 0xabcdef00 + i, i)})
        recs.append({"cursor": "x", "us": us(NOW), "prio": 3, "unit": "app-one.service", "msg": "disk full"})
        groups = lh.group(lh.entries(recs, {"app-one.service"}))
        self.assertEqual(sorted(g["count"] for g in groups), [1, 300])
        big = [g for g in groups if g["count"] == 300][0]
        self.assertEqual(sum(big["hours"].values()), 300)
        self.assertEqual(len(big["recent"]), 5)
        self.assertEqual(big["first"], iso(NOW - timedelta(minutes=299)))

    def test_traceback_is_one_entry(self):
        recs = lh.parse_journal("\n".join(journal_unit("app-four-collector.service")))
        items = lh.entries(recs, {"app-four-collector.service"})
        errs = [e for e in items if e["level"] == "err"]
        self.assertEqual(len(errs), 1)
        self.assertEqual(len(errs[0]["lines"]), 6)
        groups = lh.group(items)
        g = [g for g in groups if g["level"] == "err"][0]
        self.assertEqual(g["message"], TRACE[-1])
        self.assertTrue(g["text"].startswith("Traceback"))
        self.assertEqual(len([g for g in groups if g["level"] == "warn"]), 1)

    def test_parse_drops_unknown_fields_and_bytes_message(self):
        line = json.dumps({"__REALTIME_TIMESTAMP": "1", "PRIORITY": "3", "_SYSTEMD_UNIT": "a.service",
                           "MESSAGE": [104, 105], "_CMDLINE": "secret --token x", "_EXE": "/usr/bin/a"})
        r = lh.parse_journal(line + "\nnot json\n")
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]["msg"], "hi")
        self.assertEqual(set(r[0]), {"cursor", "us", "prio", "unit", "user_unit", "msg"})

    def test_collect_dedupes_and_counts(self):
        seen = []
        tmp = support.TempDir()
        try:
            env = write_env(tmp.path / "e.env")
            data = lh.collect(run.Runner(run.LOGS_ALLOWED, fake_exec(seen)), env_file=env)
        finally:
            tmp.cleanup()
        by_msg = {g["message"]: g for g in data["groups"]}
        # the app-two priority 3 line comes from both calls but counts once
        dup = [g for g in data["groups"] if g["unit"] == "app-two.service" and "401" in g["message"]][0]
        self.assertEqual(dup["count"], 1)
        self.assertIn("hwmon hwmon1: Undervoltage detected!", by_msg)
        self.assertEqual([g for g in data["groups"] if g["unit"] == "tailscaled.service"][0]["count"], 2)
        self.assertEqual(data["errors"], [])

    def test_failed_all_call_gives_no_groups(self):
        seen = []
        tmp = support.TempDir()
        try:
            data = lh.collect(run.Runner(run.LOGS_ALLOWED, fake_exec(seen, fail=("all",))), env_file=write_env(tmp.path / "e.env"))
        finally:
            tmp.cleanup()
        self.assertIsNone(data["groups"])
        self.assertTrue(data["errors"])


class MaskTests(unittest.TestCase):
    def test_every_pattern_is_masked(self):
        secrets = {
            "kv": "password=hunter2xyz",
            "bearer": "Authorization: Bearer abcDEF123456",
            "url": "postgres://user:pa55word@db.example.com/x",
            "hex": "id 0123456789abcdef0123456789abcdef01234567 used",
            "jwt": "got eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJl here",
            "mail": "sent to someone.person@example.org today",
            "b64": "key AbCdEfGh1234567890IjKlMnOpQrStUvWx99 end",
        }
        leaks = ("hunter2xyz", "abcDEF123456", "pa55word", "0123456789abcdef0123456789abcdef01234567",
                 "eyJhbGciOiJIUzI1NiJ9", "someone.person@example.org", "AbCdEfGh1234567890IjKlMnOpQrStUvWx99")
        for name, text in secrets.items():
            out = mask.mask_log(text)
            self.assertIn("***", out, name)
            for leak in leaks:
                self.assertNotIn(leak, out, name)

    def test_paths_and_words_stay(self):
        for text in ('File "/opt/app-four/collector/read_from_the_bus_adapter.py", line 88',
                     "ReadTimeout: bus adapter did not answer", "systemd-journald.service: watchdog_timeout_reached_for_unit"):
            self.assertEqual(mask.mask_log(text), text)

    def test_helper_output_has_no_secret(self):
        seen = []
        tmp = support.TempDir()
        try:
            data = lh.collect(run.Runner(run.LOGS_ALLOWED, fake_exec(seen)), env_file=write_env(tmp.path / "e.env"))
        finally:
            tmp.cleanup()
        text = json.dumps(data)
        self.assertNotIn("abcd1234secret", text)
        self.assertNotIn("abcdefghijklmnop", text)
        self.assertEqual(mask.find_unmasked(text), [])


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def group(gid, unit, level, hours, last, message="m", first=None):
    return {"id": gid, "unit": unit, "level": level, "why": "priority 3 (err)", "message": message, "text": message,
            "count": sum(hours.values()), "first": first or last, "last": last, "hours": hours, "recent": [last]}


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()
        self.file = self.tmp.path / "logs.json"
        self.clock = Clock(NOW)
        self.col = cl.LogsCollector(self.store, own_units=OWN, logs_file=self.file, now=self.clock, monotonic=lambda: 0.0)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, groups, ok=True):
        self.file.write_text(json.dumps({"written_at": iso(self.clock()), "own_units": [], "groups": groups if ok else None,
                                         "lines": 10, "truncated": [], "errors": [] if ok else ["logs-all exited 1"]}), encoding="utf-8")

    def h(self, t):
        return cl.hour_key(t)

    def view(self):
        return cl.logs_view(self.store, now=self.clock())

    def test_baseline_then_new(self):
        self.write([group("a1", "app-one.service", "err", {self.h(NOW - timedelta(hours=3)): 2}, iso(NOW - timedelta(hours=3)))])
        self.col.run_once()
        g = self.view()["snapshot"]["groups"][0]
        self.assertIsNone(g["first_seen"])
        self.assertFalse(g["new"])
        self.clock.t = NOW + timedelta(hours=1)
        self.write([group("a1", "app-one.service", "err", {self.h(NOW - timedelta(hours=3)): 2}, iso(NOW - timedelta(hours=3))),
                    group("b2", "app-two.service", "warn", {self.h(NOW): 1}, iso(NOW + timedelta(minutes=30)))])
        self.col.run_once()
        gs = {g["id"]: g for g in self.view()["snapshot"]["groups"]}
        self.assertFalse(gs["a1"]["new"])
        self.assertTrue(gs["b2"]["new"])
        self.assertEqual(gs["b2"]["kind"], "own")

    def test_counts_add_up_over_runs_without_double_counting(self):
        h0, h1, h2 = (self.h(NOW - timedelta(hours=k)) for k in (20, 10, 0))
        self.write([group("a1", "app-one.service", "err", {h0: 3, h1: 1}, iso(NOW - timedelta(hours=10)))])
        self.col.run_once()
        # an hour later: the same hours again (one more in h1), and a new hour
        self.clock.t = NOW + timedelta(hours=1)
        self.write([group("a1", "app-one.service", "err", {h0: 3, h1: 2, h2: 4}, iso(NOW))])
        self.col.run_once()
        g = self.view()["snapshot"]["groups"][0]
        self.assertEqual(g["n7"], 9)
        self.assertEqual(g["n24"], 9)
        # 30 hours later the first hours are older than 24 h but still in 7 days
        self.clock.t = NOW + timedelta(hours=30)
        self.write([])
        self.col.run_once()
        g = self.view()["snapshot"]["groups"][0]
        self.assertEqual((g["n24"], g["n7"]), (0, 9))
        self.assertEqual(self.view()["counts"]["groups"], 0)
        self.assertEqual(self.view()["snapshot"]["by_service"][0]["e7"], 9)

    def test_group_unseen_for_7_days_is_dropped(self):
        self.write([group("a1", "app-one.service", "err", {self.h(NOW): 1}, iso(NOW))])
        self.col.run_once()
        self.clock.t = NOW + timedelta(days=7, hours=2)
        self.write([])
        self.col.run_once()
        self.assertEqual(self.view()["snapshot"]["groups"], [])

    def test_missing_or_failed_file_keeps_groups(self):
        self.write([group("a1", "app-one.service", "err", {self.h(NOW): 1}, iso(NOW))])
        self.col.run_once()
        self.file.unlink()
        self.col.run_once()
        v = self.view()
        self.assertEqual(len(v["snapshot"]["groups"]), 1)
        self.assertFalse(v["snapshot"]["helper"]["ok"])
        self.write(None, ok=False)
        self.col.run_once()
        self.assertEqual(len(self.view()["snapshot"]["groups"]), 1)

    def test_no_reading_yet_keeps_baseline(self):
        self.col.run_once()                  # no file at all
        self.write([group("a1", "app-one.service", "err", {self.h(NOW): 1}, iso(NOW))])
        self.col.run_once()
        self.assertIsNone(self.view()["snapshot"]["groups"][0]["first_seen"])

    def test_samples_per_unit(self):
        self.write([group("a1", "app-one.service", "err", {self.h(NOW): 2}, iso(NOW)),
                    group("a2", "app-one.service", "err", {self.h(NOW): 1}, iso(NOW), message="other"),
                    group("k1", "kernel", "warn", {self.h(NOW): 1}, iso(NOW))])
        self.col.run_once()
        conn = self.store.open()
        rows = dict(conn.execute("SELECT metric, value FROM sample WHERE metric LIKE 'logs:%'").fetchall())
        conn.close()
        self.assertEqual(rows, {"logs:err:app-one.service": 3.0, "logs:warn:kernel": 1.0})

    def test_collector_masks_again(self):
        g = group("a1", "app-one.service", "err", {self.h(NOW): 1}, iso(NOW), message="login with password=hunter2xyz")
        self.write([g])
        self.col.run_once()
        self.assertNotIn("hunter2xyz", json.dumps(self.view()))

    def test_view_counts(self):
        self.write([group("a1", "app-four-collector.service", "err", {self.h(NOW): 6}, iso(NOW)),
                    group("a2", "app-two.service", "err", {self.h(NOW - timedelta(hours=4)): 2}, iso(NOW - timedelta(hours=4))),
                    group("k1", "kernel", "err", {self.h(NOW): 1}, iso(NOW), message="hwmon hwmon1: Undervoltage detected!"),
                    group("t1", "tailscaled.service", "warn", {self.h(NOW): 7}, iso(NOW)),
                    group("w1", "app-two.service", "warn", {self.h(NOW): 2}, iso(NOW))])
        self.col.run_once()
        c = self.view()["counts"]
        self.assertEqual((c["errors"], c["warnings"], c["error_groups"], c["warning_groups"]), (9, 9, 3, 2))
        self.assertEqual(c["own_apps_with_errors"], ["app-four-collector", "app-two"])
        self.assertEqual(c["own_apps"], 3)
        self.assertEqual((c["system_errors"], c["own"], c["system"]), (1, 3, 2))
        self.assertEqual(c["errors_per_day"][-1], 9)
        self.assertEqual(len(c["errors_per_day"]), 7)
        self.assertEqual(len(self.view()["snapshot"]["groups"][0]["hours24"]), 24)


class AttentionTests(CollectorTests):
    def test_items(self):
        self.write([group("a1", "app-four-collector.service", "err", {self.h(NOW): 6}, iso(NOW), message="ReadTimeout: x"),
                    group("k1", "kernel", "err", {self.h(NOW): 1}, iso(NOW), message="hwmon hwmon1: Undervoltage detected!"),
                    group("k2", "kernel", "err", {self.h(NOW): 1}, iso(NOW), message="Out of memory: Killed process 1234 (python3)"),
                    group("k3", "kernel", "err", {self.h(NOW): 1}, iso(NOW), message="usb 1-1: device descriptor read error"),
                    group("t1", "tailscaled.service", "warn", {self.h(NOW): 7}, iso(NOW)),
                    group("w1", "app-one.service", "warn", {self.h(NOW): 2}, iso(NOW))])
        self.col.run_once()
        items = cl.attention(self.view())
        bad = [i for i in items if i["level"] == "bad"]
        warn = [i for i in items if i["level"] == "warn"]
        self.assertEqual(len(bad), 2)
        self.assertEqual([i["title"] for i in warn], ["app-four-collector: 6 errors in 24 h"])
        self.assertTrue(all(i["area"] == "Logs" for i in items))

    def test_warnings_only_raise_nothing(self):
        self.write([group("t1", "tailscaled.service", "warn", {self.h(NOW): 7}, iso(NOW)),
                    group("w1", "app-one.service", "warn", {self.h(NOW): 2}, iso(NOW))])
        self.col.run_once()
        self.assertEqual(cl.attention(self.view()), [])

    def test_old_errors_raise_nothing(self):
        self.write([group("a1", "app-one.service", "err", {self.h(NOW - timedelta(hours=30)): 3}, iso(NOW - timedelta(hours=30)))])
        self.col.run_once()
        self.assertEqual(cl.attention(self.view()), [])


class ApiTests(unittest.TestCase):
    def setUp(self):
        from smartdevops.__main__ import build_app
        from smartdevops.collect_services import ServicesCollector
        self.tmp = support.TempDir()
        logs = self.tmp.path / "logs.json"
        t = datetime.now(timezone.utc)
        logs.write_text(json.dumps({"written_at": iso(t), "own_units": [], "lines": 3, "truncated": [], "errors": [], "groups": [
            group("a1", "app-one.service", "err", {cl.hour_key(t): 2}, iso(t), message="boom token=***"),
            group("k1", "kernel", "err", {cl.hour_key(t): 1}, iso(t), message="hwmon hwmon1: Undervoltage detected!")]}), encoding="utf-8")
        cfg = config.load({"SDO_DATA_DIR": str(self.tmp.path), "SDO_WEB_DIR": str(support.ROOT / "web"),
                           "SDO_PORTS_FILE": str(self.tmp.path / "none-ports.json"), "SDO_DBS_FILE": str(self.tmp.path / "none-dbs.json"),
                           "SDO_LOGS_FILE": str(logs), "SDO_OWN_UNITS": "app-one,app-two"})
        store = Store(cfg.db_path)
        store.setup()
        quiet = run.Runner(run.ALLOWED, lambda argv, timeout: (0, b"", b""))
        svc = ServicesCollector(store, quiet, ports_file=self.tmp.path / "none.json", ports_request=cfg.ports_request)
        self.app = build_app(cfg, services=svc, apps=support.quiet_apps(store, self.tmp.path))
        self.app.logs.run_once()
        self.app.auth.set_password("correct horse battery", iterations=1000)
        self.live = support.LiveServer(self.app)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_needs_sign_in_then_logs_and_overview(self):
        r, _ = self.live.request("GET", "/api/logs")
        self.assertEqual(r.status, 401)
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        cookie = r.getheader("Set-Cookie").split(";", 1)[0]
        r, raw = self.live.request("GET", "/api/logs", cookie=cookie)
        self.assertEqual(r.status, 200)
        d = json.loads(raw)
        self.assertEqual(d["counts"]["error_groups"], 2)
        self.assertEqual(mask.find_unmasked(raw.decode()), [])
        r, raw = self.live.request("GET", "/api/overview", cookie=cookie)
        o = json.loads(raw)
        self.assertEqual(o["logs"]["counts"]["errors"], 3)
        self.assertEqual(o["logs"]["top"][0]["kind"], "own")
        titles = [i["title"] for i in o["attention"] if i["area"] == "Logs"]
        self.assertIn("app-one: 2 errors in 24 h", titles)
        self.assertTrue(any(t.startswith("Kernel: hwmon") for t in titles))


class DeployTests(unittest.TestCase):
    def test_units_installed_and_hardened(self):
        root = support.ROOT / "deploy"
        install = (root / "install.sh").read_text(encoding="utf-8")
        for name in ("smartdevops-logs.service", "smartdevops-logs.timer", "smartdevops-logs.path"):
            self.assertIn(name, install)
            self.assertTrue((root / name).exists(), name)
        svc = (root / "smartdevops-logs.service").read_text(encoding="utf-8")
        for line in ("User=root", "Group=smartdevops", "PrivateNetwork=true", "ProtectSystem=strict", "NoNewPrivileges=true",
                     "ExecStart=/usr/bin/python3 -m smartdevops.logs_helper"):
            self.assertIn(line, svc)
        self.assertIn("PathModified=/var/lib/smartdevops/ports.request", (root / "smartdevops-logs.path").read_text(encoding="utf-8"))
        self.assertIn("smartdevops-logs", (root / "check.sh").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

"""S2: services collector, ports helper, restarts in 24 h, /api/services. Synthetic data only."""
import support  # noqa: F401
import inspect
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from smartdevops import collect_services as cs
from smartdevops import config, mask, ports_helper as ph, run
from smartdevops.store import Store, iso

NOW = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)
PROPS = ("Id,Description,LoadState,ActiveState,SubState,ActiveEnterTimestamp,NRestarts,MemoryCurrent,MemoryPeak,"
         "User,Restart,Result,ExecMainStatus,ExecMainExitTimestamp,FragmentPath,UnitFileState,WorkingDirectory")

UNITS = (
    "app-one.service loaded active running App one\n"
    "app-two.service loaded failed failed App two\n"
    "app-three.service loaded inactive dead App three\n"
    "sys-daemon.service loaded active running System daemon\n"
    "sys-idle.service loaded inactive dead Idle system unit\n"
    "gone.service not-found inactive dead gone.service\n"
    "job-sync.service loaded inactive dead Sync job\n"
    "systemd-fsck@dev-disk-by\\x2duuid-0000.service loaded active exited File system check\n"
    "odd;name.service loaded active running Odd\n"
)


def block(unit, desc, active, sub, restarts="0", mem="20971520", user="", result="success", status="0", api_token=None):
    lines = [
        "Id=" + unit, "Description=" + desc, "LoadState=loaded", "ActiveState=" + active, "SubState=" + sub,
        "ActiveEnterTimestamp=Wed 2026-12-02 07:00:00 UTC", "NRestarts=" + restarts, "MemoryCurrent=" + mem,
        "MemoryPeak=41943040", "User=" + user, "Restart=on-failure", "Result=" + result, "ExecMainStatus=" + status,
        "ExecMainExitTimestamp=", "FragmentPath=/etc/systemd/system/" + unit, "UnitFileState=enabled",
    ]
    if api_token:  # a Description that looks like a secret must still come out masked
        lines[1] = "Description=API_TOKEN=" + api_token
    return "\n".join(lines) + "\n"


SHOW = {
    "app-one.service": block("app-one.service", "App one", "active", "running", restarts="2", user="appuser"),
    "app-two.service": block("app-two.service", "App two", "failed", "failed", result="exit-code", status="1",
                             mem="18446744073709551615"),
    "app-three.service": block("app-three.service", "App three", "inactive", "dead", mem="[not set]"),
    "sys-daemon.service": block("sys-daemon.service", "System daemon", "active", "running"),
    "job-sync.service": block("job-sync.service", "Sync job", "inactive", "dead", result="exit-code", status="2"),
}

TIMERS = (
    "Thu 2026-12-03 09:00:00 UTC 59min left Thu 2026-12-03 08:00:00 UTC 1min ago job-sync.timer job-sync.service\n"
    "Fri 2026-12-04 03:10:00 UTC 19h left - - nightly.timer nightly.service\n"
)

SS = (
    'tcp   LISTEN 0      4096       127.0.0.1:7101      0.0.0.0:*    users:(("app-one",pid=1201,fd=7))\n'
    'tcp   LISTEN 0      4096           [::1]:7101         [::]:*    users:(("app-one",pid=1201,fd=8))\n'
    'tcp   LISTEN 0      128          0.0.0.0:9201      0.0.0.0:*    users:(("sysd",pid=1301,fd=3))\n'
    'udp   UNCONN 0      0                  *:9301            *:*    users:(("sysd",pid=1301,fd=4))\n'
    'tcp   LISTEN 0      128      100.64.0.7:7201      0.0.0.0:*    users:(("app-one",pid=1201,fd=9))\n'
    'tcp   LISTEN 0      128   [fd7a:115c:a1e0::7]:7202   [::]:*    users:(("app-one",pid=1201,fd=10))\n'
    'tcp   LISTEN 0      128   192.0.2.10%tailscale0:7203 0.0.0.0:*  users:(("app-one",pid=1201,fd=11))\n'
    'tcp   LISTEN 0      128      192.0.2.10:9401      0.0.0.0:*    users:(("sysd",pid=1301,fd=5))\n'
    'tcp   LISTEN 0      128       127.0.0.1:7999      0.0.0.0:*\n'
)

SERVE = json.dumps({
    "TCP": {"9443": {"HTTPS": True}, "7446": {"HTTPS": True}},
    "Web": {
        "pi-test.example.ts.net:9443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:7101"}}},
        "pi-test.example.ts.net:7446": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:7999"}}},
    },
    "AllowFunnel": {"pi-test.example.ts.net:9443": True},
})


def make_proc(root: Path) -> Path:
    proc = root / "proc"
    for pid, unit, comm in ((1201, "app-one.service", "app-one"), (1301, "sys-daemon.service", "sysd")):
        d = proc / str(pid)
        d.mkdir(parents=True)
        (d / "cgroup").write_text("0::/system.slice/%s\n" % unit, encoding="utf-8")
        (d / "comm").write_text(comm + "\n", encoding="utf-8")
        (d / "cmdline").write_text("app --token=SECRET", encoding="utf-8")
        (d / "environ").write_text("API_TOKEN=SECRET", encoding="utf-8")
    return proc


class FakeExec:
    def __init__(self, show=None):
        self.calls = []
        self.show = show or SHOW

    def __call__(self, argv, timeout):
        self.calls.append(argv)
        if argv[0] == "/usr/bin/ss":
            return 0, SS.encode(), b""
        if argv[0] == "/usr/bin/tailscale":
            return 0, SERVE.encode(), b""
        if argv[1] == "list-units":
            return 0, UNITS.encode(), b""
        if argv[1] == "list-timers":
            return 0, TIMERS.encode(), b""
        if argv[1] == "show":
            out = "\n".join(self.show[u] for u in argv[3:] if u in self.show)
            return 0, out.encode(), b""
        raise AssertionError(argv)


class ScopeTests(unittest.TestCase):
    def test_every_scope_case(self):
        cases = {
            "127.0.0.1:80": ("127.0.0.1", "", "localhost"),
            "[::1]:80": ("::1", "", "localhost"),
            "100.64.0.7:80": ("100.64.0.7", "", "tailnet"),
            "100.127.255.1:80": ("100.127.255.1", "", "tailnet"),
            "[fd7a:115c:a1e0::7]:80": ("fd7a:115c:a1e0::7", "", "tailnet"),
            "192.0.2.10%tailscale0:80": ("192.0.2.10", "tailscale0", "tailnet"),
            "[fe80::1]%tailscale0:80": ("fe80::1", "tailscale0", "tailnet"),
            "0.0.0.0:80": ("0.0.0.0", "", "all"),
            "[::]:80": ("::", "", "all"),
            "*:80": ("*", "", "all"),
            "192.0.2.10:80": ("192.0.2.10", "", "lan"),
            "[2001:db8::1]:80": ("2001:db8::1", "", "lan"),
            "100.128.0.1:80": ("100.128.0.1", "", "lan"),
            "[fe80::1]%eth0:80": ("fe80::1", "eth0", "lan"),
        }
        for text, (host, iface, want) in cases.items():
            h, i, port = ph.split_address(text)
            self.assertEqual((h, i, port), (host, iface, 80), text)
            self.assertEqual(ph.scope(h, i), want, text)


class PortsHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.proc = make_proc(self.tmp.path)
        self.spool = self.tmp.path / "crontabs"
        self.spool.mkdir()
        (self.spool / "user-a").write_text("# comment\n\n0 * * * * /bin/true\n*/5 * * * * /bin/false\n", encoding="utf-8")
        (self.spool / "user-b").write_text("# only comments\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def collect(self):
        return ph.collect(run.Runner(run.HELPER_ALLOWED, FakeExec()), proc=self.proc, spool=self.spool)

    def test_sockets_with_owner_unit_and_process(self):
        data = self.collect()
        socks = {(s["proto"], s["address"], s["port"]): s for s in data["sockets"]}
        one = socks[("tcp", "127.0.0.1", 7101)]
        self.assertEqual((one["scope"], one["process"], one["unit"]), ("localhost", "app-one", "app-one.service"))
        self.assertEqual(socks[("udp", "*", 9301)]["unit"], "sys-daemon.service")
        self.assertEqual(socks[("tcp", "192.0.2.10", 7203)]["iface"], "tailscale0")
        self.assertEqual(socks[("tcp", "192.0.2.10", 7203)]["scope"], "tailnet")
        orphan = socks[("tcp", "127.0.0.1", 7999)]
        self.assertIsNone(orphan["unit"])
        self.assertIsNone(orphan["process"])
        self.assertEqual(data["errors"], [])

    def test_serve_entries_drop_host_names(self):
        data = self.collect()
        self.assertEqual(data["serve"], [
            {"https_port": 7446, "path": "/", "target": "http://127.0.0.1:7999", "target_port": 7999, "funnel": False},
            {"https_port": 9443, "path": "/", "target": "http://127.0.0.1:7101", "target_port": 7101, "funnel": True},
        ])
        self.assertNotIn("example.ts.net", json.dumps(data))

    def test_cron_lines_counted_not_read_out(self):
        data = self.collect()
        self.assertEqual(data["cron"], {"user-a": 2, "user-b": 0})
        self.assertNotIn("/bin/true", json.dumps(data))

    def test_never_reads_cmdline_or_environ(self):
        opened = []
        real = Path.read_text

        def spy(self, *a, **k):
            opened.append(self.name)
            return real(self, *a, **k)

        with mock.patch.object(Path, "read_text", spy), mock.patch("builtins.open", side_effect=AssertionError("open")):
            data = self.collect()
        # S5: the two config files are opened by name (network.conf, apps.conf); nothing else of a process
        self.assertTrue(set(opened) <= {"cgroup", "comm", "user-a", "user-b", "network.conf", "apps.conf"}, opened)
        self.assertNotIn("SECRET", json.dumps(data))
        src = inspect.getsource(ph)
        self.assertNotIn('"cmdline"', src)
        self.assertNotIn('"environ"', src)

    def test_write_is_atomic_and_group_readable(self):
        out = self.tmp.path / "out" / "ports.json"
        ph.write_atomic(out, {"a": 1})
        ph.write_atomic(out, {"a": 2})
        self.assertEqual(json.loads(out.read_text()), {"a": 2})
        self.assertEqual([p.name for p in out.parent.iterdir()], ["ports.json"])  # no temporary file left
        with mock.patch("smartdevops.ports_helper.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                ph.write_atomic(out, {"a": 3})
        self.assertEqual(json.loads(out.read_text()), {"a": 2})
        self.assertEqual([p.name for p in out.parent.iterdir()], ["ports.json"])

    def test_failed_command_is_reported(self):
        def broken(argv, timeout):
            if argv[0] == "/usr/bin/tailscale":
                return 1, b"", b"not running"
            return FakeExec()(argv, timeout)

        data = ph.collect(run.Runner(run.HELPER_ALLOWED, broken), proc=self.proc, spool=self.spool)
        self.assertIsNone(data["serve"])
        self.assertEqual(data["errors"], ["serve-status exited 1"])

    def test_helper_list_is_separate_from_the_app_list(self):
        self.assertFalse(set(run.HELPER_ALLOWED) & set(run.ALLOWED))
        with self.assertRaises(run.CommandNotAllowed):
            run.Runner(run.ALLOWED, FakeExec()).run("sockets")


class ParseTests(unittest.TestCase):
    def test_timers_read_from_the_right(self):
        rows = cs.parse_timers(TIMERS)
        self.assertEqual([r["timer"] for r in rows], ["job-sync.timer", "nightly.timer"])
        self.assertIsNotNone(rows[0]["next_at"])
        self.assertIsNotNone(rows[0]["last_at"])
        self.assertIsNone(rows[1]["last_at"])
        rows = cs.parse_timers("- - Thu 2026-12-03 03:10:00 UTC 4h ago a.timer a.service\n")
        self.assertIsNone(rows[0]["next_at"])
        self.assertIsNotNone(rows[0]["last_at"])

    def test_show_blocks(self):
        blocks = cs.parse_show_blocks(SHOW["app-one.service"] + "\n" + SHOW["app-two.service"])
        self.assertEqual([b["Id"] for b in blocks], ["app-one.service", "app-two.service"])

    def test_list_units_skips_bullets_and_non_services(self):
        rows = cs.parse_list_units("● app-two.service loaded failed failed App two\nx.socket loaded active listening X\n")
        self.assertEqual(rows, [{"unit": "app-two.service", "load": "loaded", "active": "failed", "sub": "failed"}])


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()
        self.exec = FakeExec()
        self.ports_file = self.tmp.path / "ports.json"
        proc = make_proc(self.tmp.path)
        data = ph.collect(run.Runner(run.HELPER_ALLOWED, FakeExec()), proc=proc, spool=self.tmp.path / "none")
        data["written_at"] = iso(NOW - timedelta(minutes=10))
        ph.write_atomic(self.ports_file, data)
        self.clock = [NOW]
        self.mono = [1000.0]
        self.col = cs.ServicesCollector(
            self.store, run.Runner(run.ALLOWED, self.exec), own_units=("app-one", "app-two", "app-three"),
            ports_file=self.ports_file, ports_request=self.tmp.path / "ports.request",
            now=lambda: self.clock[0], monotonic=lambda: self.mono[0])

    def tearDown(self):
        self.tmp.cleanup()

    def test_fixed_property_list_only(self):
        self.assertEqual(run.SERVICE_PROPERTIES, PROPS)
        self.col.collect()
        shows = [c for c in self.exec.calls if c[1] == "show"]
        self.assertTrue(shows)
        for c in shows:
            self.assertEqual(c[:3], ["/usr/bin/systemctl", "show", "--property=" + PROPS])
            self.assertTrue(all(a.endswith(".service") for a in c[3:]))
        # D55 is the one exception: the ports helper reads ExecStart of cloudflared.service only, and keeps
        # nothing of it but a quick tunnel's --url (tests/test_quick_tunnel.py).
        self.assertEqual(run.HELPER_ALLOWED["quick-tunnel-cmd"].argv,
                         ("/usr/bin/systemctl", "show", "-p", "ExecStart", "--value", "cloudflared.service"))
        everything = json.dumps([s.argv for n, s in list(run.ALLOWED.items()) + list(run.HELPER_ALLOWED.items())
                                 if n != "quick-tunnel-cmd"])
        for banned in ("Environment", "ExecStart"):
            self.assertNotIn(banned, everything)
            self.assertNotIn(banned, inspect.getsource(cs))
        with self.assertRaises(run.CommandNotAllowed):
            run.Runner(run.ALLOWED, self.exec).run("service-show", ["--property=Environment"])
        with self.assertRaises(run.CommandNotAllowed):
            run.Runner(run.ALLOWED, self.exec).run("service-show", ["a.service"] * 101)
        for bad in ("--global.service", "-x.service", "a b.service", "a;b.service"):
            with self.assertRaises(run.CommandNotAllowed, msg=bad):
                run.Runner(run.ALLOWED, self.exec).run("service-show", [bad])

    def test_units_shown_own_and_ports(self):
        snap = self.col.collect()
        units = {u["unit"]: u for u in snap["units"]}
        # inactive system units and not-found units are left out; own units stay whatever their state
        self.assertEqual(sorted(units), ["app-one.service", "app-three.service", "app-two.service", "odd;name.service",
                                         "sys-daemon.service",
                                         "systemd-fsck@dev-disk-by\\x2duuid-0000.service"])
        # escaped names reach systemctl; a name the allow-list refuses is skipped, not the whole batch
        shows = [c for c in self.exec.calls if c[1] == "show"]
        self.assertIn("systemd-fsck@dev-disk-by\\x2duuid-0000.service", shows[0])
        self.assertEqual(units["app-one.service"]["active"], "active")
        self.assertIsNone(units["odd;name.service"]["active"])          # listed, details unknown
        self.assertNotIn("odd;name.service", sum(shows, []))
        self.assertTrue(units["app-three.service"]["own"])
        self.assertFalse(units["sys-daemon.service"]["own"])
        self.assertEqual(units["sys-daemon.service"]["user"], "root")
        self.assertEqual(units["app-one.service"]["user"], "appuser")
        self.assertIsNone(units["app-two.service"]["memory"])        # "not available" in systemd
        self.assertIsNone(units["app-three.service"]["memory"])
        self.assertEqual(units["app-one.service"]["memory"], 20971520)
        scopes = {(p["scope"], p["port"]) for p in units["app-one.service"]["listens"]}
        self.assertIn(("localhost", 7101), scopes)
        self.assertIn(("public", 9443), scopes)                      # funnel serve entry -> public
        self.assertIn(("tailnet", 7201), scopes)
        self.assertEqual(units["app-one.service"]["listens"][0]["scope"], "public")   # public first
        self.assertEqual(sum(1 for p in units["app-one.service"]["listens"] if p["port"] == 9443), 1)
        self.assertEqual({p["scope"] for p in units["sys-daemon.service"]["listens"]}, {"all", "lan"})
        self.assertTrue(snap["ports"]["ok"])
        self.assertEqual(snap["ports"]["age_s"], 600)

    def test_timers_with_last_result(self):
        snap = self.col.collect()
        t = {r["timer"]: r for r in snap["timers"]}
        self.assertFalse(t["job-sync.timer"]["ok"])
        self.assertEqual(t["job-sync.timer"]["result"], "exit-code")
        self.assertTrue(t["nightly.timer"]["ok"])                    # never ran: nothing to report

    def test_missing_old_or_broken_ports_file(self):
        for content in (None, "{not json", json.dumps({"sockets": []})):
            if content is None:
                self.ports_file.unlink(missing_ok=True)
            else:
                self.ports_file.write_text(content, encoding="utf-8")
            snap = self.col.collect()
            self.assertFalse(snap["ports"]["ok"], content)
            self.assertIsNone(snap["ports"]["age_s"])
            self.assertTrue(all(u["listens"] == [] for u in snap["units"]))
        old = {"written_at": iso(NOW - timedelta(hours=5)), "sockets": [], "serve": [], "cron": {}}
        self.ports_file.write_text(json.dumps(old), encoding="utf-8")
        snap = self.col.collect()
        self.assertTrue(snap["ports"]["ok"])
        self.assertEqual(snap["ports"]["age_s"], 5 * 3600)

    def test_restarts_in_24_hours_from_samples(self):
        conn = self.store.open()
        rows = [
            (NOW - timedelta(hours=30), 1.0),   # outside the window
            (NOW - timedelta(hours=20), 2.0),
            (NOW - timedelta(hours=10), 4.0),
            (NOW - timedelta(hours=5), 0.0),    # Pi rebooted: counter starts again
            (NOW - timedelta(hours=1), 3.0),
        ]
        conn.executemany("INSERT INTO sample (taken_at, metric, value) VALUES (?, 'restarts:app-one.service', ?)",
                         [(iso(t), v) for t, v in rows])
        conn.executemany("INSERT INTO sample (taken_at, metric, value) VALUES (?, 'restarts:sys-daemon.service', ?)",
                         [(iso(NOW - timedelta(hours=h)), 5.0) for h in (20, 10, 1)])
        conn.commit()
        conn.close()
        r = cs.restarts_24h(self.store, NOW)
        self.assertEqual(r["app-one.service"], 2 + 3)
        self.assertEqual(r["sys-daemon.service"], 0)

    def test_run_once_view_and_attention(self):
        self.col.run_once()
        self.clock[0] = NOW + timedelta(hours=1)
        self.exec.show = dict(SHOW, **{"app-one.service": block("app-one.service", "App one", "active", "running",
                                                                 restarts="6", user="appuser")})
        self.mono[0] += 3600
        self.assertTrue(self.col.refresh())
        view = cs.services_view(self.store, NOW + timedelta(hours=1))
        self.assertEqual(view["age_s"], 0)
        c = view["counts"]
        self.assertEqual((c["running"], c["own"], c["failed"], c["timers"], c["lan"]), (2, 3, 1, 2, 1))
        self.assertEqual(c["restarts_24h"], 4)
        items = cs.attention(view)
        self.assertEqual([i["title"] for i in items], ["app-one restarted 4 times in 24 h"])
        conn = self.store.open()
        n = conn.execute("SELECT count(*) FROM snapshot WHERE kind = 'services'").fetchone()[0]
        conn.close()
        self.assertEqual(n, 1)

    def test_refresh_rate_limited_and_requests_ports(self):
        req = self.tmp.path / "ports.request"
        self.assertTrue(self.col.refresh(request_ports=True))
        self.assertTrue(req.exists())
        self.mono[0] += 10
        self.assertFalse(self.col.refresh(request_ports=True))
        self.mono[0] += 30
        self.assertTrue(self.col.refresh())

    def test_snapshot_is_masked(self):
        self.exec.show = dict(SHOW, **{"sys-daemon.service": block("sys-daemon.service", "x", "active", "running",
                                                                    api_token="abcd1234efgh")})
        self.col.run_once()
        raw = json.dumps(cs.services_view(self.store, NOW))
        self.assertNotIn("abcd1234efgh", raw)
        self.assertEqual(mask.find_unmasked(raw), [])

    def test_empty_view(self):
        self.assertEqual(cs.services_view(self.store, NOW), {"snapshot": None})
        self.assertEqual(cs.attention({"snapshot": None}), [])


class ConfigTests(unittest.TestCase):
    def test_own_units_and_ports_file(self):
        cfg = config.load({"SDO_DATA_DIR": "/data", "SDO_OWN_UNITS": " app-one, app-two.service ,,",
                           "SDO_PORTS_FILE": "/x/ports.json"})
        self.assertEqual(cfg.own_units, ("app-one", "app-two"))
        self.assertEqual(cfg.ports_file, Path("/x/ports.json"))
        self.assertEqual(cfg.ports_request, Path("/data") / "ports.request")
        self.assertEqual(config.load({"SDO_DATA_DIR": "/data"}).own_units, ())


class ServicesApiTests(unittest.TestCase):
    def setUp(self):
        from smartdevops.__main__ import build_app
        from test_collect_host import FakeExec as HostExec, statvfs, FIX
        import shutil
        from smartdevops import collect_host as ch
        self.tmp = support.TempDir()
        root = self.tmp.path / "root"
        shutil.copytree(FIX, root)
        cfg = config.load({"SDO_DATA_DIR": str(self.tmp.path), "SDO_WEB_DIR": str(support.ROOT / "web")})
        store = Store(cfg.db_path)
        store.setup()
        host = ch.HostCollector(store, run.Runner(run.ALLOWED, HostExec()), root=root, statvfs=statvfs,
                                sleep=lambda s: None, hostname=lambda: "pi-test")
        svc = cs.ServicesCollector(store, run.Runner(run.ALLOWED, FakeExec()), own_units=("app-one",),
                                   ports_file=self.tmp.path / "missing.json", ports_request=cfg.ports_request)
        self.app = build_app(cfg, collector=host, services=svc, apps=support.quiet_apps(store, self.tmp.path))
        self.app.auth.set_password("correct horse battery", iterations=1000)
        self.live = support.LiveServer(self.app)
        self.cfg = cfg

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_refused_when_signed_out(self):
        r, _ = self.live.request("GET", "/api/services")
        self.assertEqual(r.status, 401)

    def test_refresh_then_services_and_overview_tile(self):
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        cookie = r.getheader("Set-Cookie").split(";")[0]
        r, raw = self.live.request("GET", "/api/services", cookie=cookie)
        self.assertEqual(json.loads(raw), {"snapshot": None})
        r, _ = self.live.request("POST", "/api/refresh", {}, cookie=cookie)
        self.assertEqual(r.status, 200)
        self.assertTrue(self.cfg.ports_request.exists())
        r, raw = self.live.request("GET", "/api/services", cookie=cookie)
        d = json.loads(raw)
        self.assertEqual(r.status, 200)
        self.assertFalse(d["snapshot"]["ports"]["ok"])
        self.assertEqual(mask.find_unmasked(raw.decode()), [])
        r, raw = self.live.request("GET", "/api/overview", cookie=cookie)
        o = json.loads(raw)
        self.assertEqual(o["services"]["top"][0]["name"], "app-two")     # failed first
        self.assertLessEqual(len(o["services"]["top"]), 4)


if __name__ == "__main__":
    unittest.main()

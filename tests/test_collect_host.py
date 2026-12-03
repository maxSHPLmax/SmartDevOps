import support  # noqa: F401
import inspect
import json
import shutil
import unittest
from collections import namedtuple
from datetime import datetime, timedelta, timezone

from smartdevops import collect_host as ch
from smartdevops import mask, run
from smartdevops.store import Store, iso

FIX = support.FIXTURES / "host"
VFS = namedtuple("VFS", "f_blocks f_frsize f_bavail f_bfree")
NOW = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)

UNITS = (
    "ebusd.service loaded active running eBUS daemon\n"
    "app-backup.service loaded inactive dead App backup\n"
    "other-backup.service loaded failed failed Other backup\n"
)
SHOW = {
    "app-backup.service": "Result=success\nExecMainStatus=0\nExecMainExitTimestamp=Thu 2026-12-03 03:00:02 UTC\n",
    "other-backup.service": "Result=exit-code\nExecMainStatus=1\nExecMainExitTimestamp=Thu 2026-12-03 03:30:05 UTC\n",
}


class FakeExec:
    def __init__(self, throttled="throttled=0x0\n", fail_throttled=False):
        self.calls = []
        self.throttled = throttled
        self.fail_throttled = fail_throttled

    def __call__(self, argv, timeout):
        self.calls.append(argv)
        if argv[0] == "/usr/bin/vcgencmd":
            if self.fail_throttled:
                raise OSError(13, "Permission denied")
            return 0, self.throttled.encode(), b""
        if "--state=failed" in argv:
            return 0, b"other-backup.service loaded failed failed Other backup\n", b""
        if argv[1] == "list-units":
            return 0, UNITS.encode(), b""
        if argv[1] == "show":
            return 0, SHOW[argv[-1]].encode(), b""
        raise AssertionError(argv)


def statvfs(path):
    if path == "/":
        return VFS(f_blocks=7_000_000, f_frsize=4096, f_bavail=3_500_000, f_bfree=3_570_000)
    if path == "/mnt/stick":
        return VFS(f_blocks=3_900_000, f_frsize=4096, f_bavail=3_800_000, f_bfree=3_800_000)
    raise OSError(2, "missing")


class HostCollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.root = self.tmp.path / "root"
        shutil.copytree(FIX, self.root)
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()
        self.exec = FakeExec()
        self.clock = [NOW]
        self.mono = [1000.0]

        def sleep(_s):  # the second /proc/stat read sees the later counters
            shutil.copy(self.root / "proc" / "stat.next", self.root / "proc" / "stat")

        self.col = ch.HostCollector(
            self.store, run.Runner(run.ALLOWED, self.exec), root=self.root, backup_mount="/mnt/stick",
            statvfs=statvfs, sleep=sleep, now=lambda: self.clock[0], hostname=lambda: "pi-test",
            machine=lambda: "aarch64", monotonic=lambda: self.mono[0])

    def tearDown(self):
        self.tmp.cleanup()

    def test_cpu_percent_hand_computed(self):
        a = (FIX / "proc" / "stat").read_text()
        b = (FIX / "proc" / "stat.next").read_text()
        # busy 200 -> 300, total 1000 -> 1200: 100 / 200
        self.assertEqual(ch.cpu_percent(a, b), 50.0)

    def test_collect_reads_fixture_tree(self):
        s = self.col.collect()
        self.assertEqual(s["cpu_percent"], 50.0)
        self.assertEqual(s["host"], {"name": "pi-test", "os": "Debian GNU/Linux 13 (trixie)", "machine": "aarch64"})
        self.assertEqual(s["load"], [0.14, 0.19, 0.18])
        self.assertAlmostEqual(s["uptime_s"], 583200.5)
        self.assertEqual(s["temp_c"], 52.1)
        self.assertEqual(s["memory"]["percent"], 55.0)
        self.assertEqual(s["memory"]["swap_percent"], 12.0)
        self.assertEqual(s["disks"]["root"]["percent"], 49.5)
        self.assertEqual(s["throttled"]["now"], [])
        self.assertEqual(s["failed_units"], ["other-backup.service"])
        names = [b["unit"] for b in s["backups"]]
        self.assertEqual(names, ["app-backup.service", "other-backup.service"])
        self.assertTrue(s["backups"][0]["ok"])
        self.assertFalse(s["backups"][1]["ok"])

    def test_backup_check_reads_only_the_fixed_properties(self):
        self.col.collect()
        shows = [c for c in self.exec.calls if c[1] == "show"]
        self.assertEqual(len(shows), 2)
        for c in shows:
            self.assertEqual(c[:3], ["/usr/bin/systemctl", "show", "--property=Result,ExecMainStatus,ExecMainExitTimestamp"])
            self.assertEqual(len(c), 4)
        everything = json.dumps([s.argv for s in run.ALLOWED.values()])
        self.assertNotIn("Environment", everything)
        self.assertNotIn("ExecStart", everything)
        self.assertNotIn("Environment", inspect.getsource(ch))
        # a unit name cannot smuggle a property in
        with self.assertRaises(run.CommandNotAllowed):
            run.Runner(run.ALLOWED, self.exec).run("backup-result", ["--property=Environment"])

    def test_throttling_unknown_without_device_access(self):
        self.exec.fail_throttled = True
        self.assertEqual(self.col.collect()["throttled"], {"known": False})

    def test_throttling_bits(self):
        t = ch.parse_throttled("throttled=0x50005\n")
        self.assertEqual(t["now"], ["under-voltage", "throttled"])
        self.assertEqual(t["since_boot"], ["under-voltage", "throttled"])

    def test_attention_items(self):
        s = self.col.collect()
        s["temp_c"] = 77.0
        s["disks"]["root"]["percent"] = 96.0
        items = ch.attention(s)
        titles = [i["title"] for i in items]
        self.assertIn("other-backup.service failed", titles)
        self.assertIn("other-backup.service did not succeed", titles)
        self.assertTrue(any(t.startswith("SD card 96") for t in titles))
        self.assertTrue(any(t.startswith("Temperature 77") for t in titles))
        self.assertEqual(items[0]["level"], "bad")

    def test_samples_pruned_after_30_days_and_refresh_rate_limited(self):
        conn = self.store.open()
        conn.execute("INSERT INTO sample VALUES (?, 'cpu', 1.0)", (iso(NOW - timedelta(days=31)),))
        conn.execute("INSERT INTO sample VALUES (?, 'cpu', 2.0)", (iso(NOW - timedelta(days=29)),))
        conn.commit()
        conn.close()
        self.assertTrue(self.col.refresh())
        self.mono[0] += 10
        self.assertFalse(self.col.refresh())
        self.mono[0] += 25
        shutil.copy(FIX / "proc" / "stat", self.root / "proc" / "stat")
        self.assertTrue(self.col.refresh())
        conn = self.store.open()
        cpu = [r[0] for r in conn.execute("SELECT value FROM sample WHERE metric='cpu' ORDER BY taken_at")]
        snaps = conn.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0]
        conn.close()
        self.assertEqual(cpu[0], 2.0)
        self.assertNotIn(1.0, cpu)
        self.assertEqual(snaps, 1)

    def test_overview_payload(self):
        self.col.run_once()
        d = ch.overview(self.store, now=NOW + timedelta(minutes=2))
        self.assertEqual(d["age_s"], 120)
        self.assertEqual(d["status"], "bad")
        self.assertEqual(len(d["series"]["cpu"]), 1)
        self.assertEqual(mask.find_unmasked(json.dumps(d)), [])

    def test_overview_without_snapshot(self):
        self.assertIsNone(ch.overview(self.store)["snapshot"])

    def test_snapshot_is_masked_before_store(self):
        self.col.hostname = lambda: "API_TOKEN=abcdef123456"
        self.col.run_once()
        raw = self.store.open().execute("SELECT json FROM snapshot").fetchone()[0]
        self.assertNotIn("abcdef123456", raw)


class OverviewApiTests(unittest.TestCase):
    def setUp(self):
        from smartdevops import config
        from smartdevops.__main__ import build_app
        self.tmp = support.TempDir()
        self.root = self.tmp.path / "root"
        shutil.copytree(FIX, self.root)
        cfg = config.load({"SDO_DATA_DIR": str(self.tmp.path), "SDO_WEB_DIR": str(support.ROOT / "web")})
        store = Store(cfg.db_path)
        store.setup()
        col = ch.HostCollector(store, run.Runner(run.ALLOWED, FakeExec()), root=self.root, statvfs=statvfs,
                               sleep=lambda s: None, hostname=lambda: "pi-test")
        from smartdevops.collect_services import ServicesCollector
        quiet = run.Runner(run.ALLOWED, lambda argv, timeout: (0, b"", b""))   # no real systemctl in tests
        svc = ServicesCollector(store, quiet, ports_file=self.tmp.path / "none.json", ports_request=cfg.ports_request)
        self.app = build_app(cfg, collector=col, services=svc, apps=support.quiet_apps(store, self.tmp.path))
        self.app.auth.set_password("correct horse battery", iterations=1000)
        self.live = support.LiveServer(self.app)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_refused_when_signed_out(self):
        for m, p in (("GET", "/api/overview"), ("POST", "/api/refresh")):
            r, _ = self.live.request(m, p, {} if m == "POST" else None)
            self.assertEqual(r.status, 401, p)

    def test_refresh_then_overview(self):
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        cookie = r.getheader("Set-Cookie").split(";")[0]
        r, raw = self.live.request("POST", "/api/refresh", {}, cookie=cookie)
        self.assertEqual(r.status, 200)
        self.assertTrue(json.loads(raw)["ran"])
        r, raw = self.live.request("GET", "/api/overview", cookie=cookie)
        d = json.loads(raw)
        self.assertEqual(d["snapshot"]["host"]["name"], "pi-test")
        self.assertEqual(mask.find_unmasked(raw.decode()), [])


if __name__ == "__main__":
    unittest.main()

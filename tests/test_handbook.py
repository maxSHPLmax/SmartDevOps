"""AG-1 (D76 to D84): the infrastructure handbook. Synthetic data only."""
import support  # noqa: F401
import json
import re
import shutil
import unittest
from datetime import datetime, timedelta, timezone

from smartdevops import collect_logs as cl
from smartdevops import collect_network as cn
from smartdevops import config, handbook, mask, run
from smartdevops.store import Store, iso

import test_collect_host as th
import test_logs as tl
import test_network as tn

NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
TITLES = ["This Pi", "Apps", "Ports in use and free", "Exposure", "Databases and backups", "Host services",
          "Adding a new app", "Needs a look now", "About this handbook"]


def unit(name, user, *listens, own=True):
    return {"unit": name + ".service", "name": name, "own": own, "active": "active", "since": None, "restarts": 0, "user": user,
            "listens": [dict(zip(("proto", "address", "port", "scope"), x)) for x in listens]}


SERVICES = {"units": [
    unit("app-one", "app-one", ("tcp", "127.0.0.1", 7101, "localhost"), ("https", "", 443, "public")),
    unit("app-two", "app-two", ("tcp", "0.0.0.0", 7201, "all")),
    unit("app-three", "root", ("tcp", "127.0.0.1", 7301, "localhost")),
    unit("app-four", "app-four", ("tcp", "127.0.0.1", 7401, "localhost")),
    unit("ssh", "root", ("tcp", "0.0.0.0", 22, "all"), own=False),
    unit("app-x", "root", ("tcp", "127.0.0.1", 7501, "localhost"), own=False),     # busy, not an app port
], "timers": [], "cron": {}, "ports": {"ok": True}}

DATABASES = {"databases": [
    {"name": "app-one.db", "app": "app-one", "path": "/var/lib/app-one/app-one.db", "size": 4096, "exists": True,
     "integrity": "ok", "backup": {"folder": "/mnt/backup/app-one", "error": None, "count": 3,
                                   "latest": {"name": "a.db", "size": 4096, "mtime": iso(NOW - timedelta(hours=2))}}},
    {"name": "data.db", "app": "app-three", "path": "/srv/app-three/data.db", "size": 2048, "exists": True,
     "integrity": "ok", "backup": None},
], "copies": []}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, kind, snap):
        conn = self.store.open()
        conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, ?, ?)", (iso(NOW), kind, json.dumps(snap)))
        conn.commit()
        conn.close()

    def fill(self):
        root = self.tmp.path / "root"
        shutil.copytree(th.FIX, root)
        from smartdevops import collect_host as ch
        ch.HostCollector(self.store, run.Runner(run.ALLOWED, th.FakeExec()), root=root, statvfs=th.statvfs,
                         sleep=lambda s: None, hostname=lambda: "pi-test", now=lambda: NOW).run_once()
        self.put("services", SERVICES)
        self.put("databases", DATABASES)
        apps = json.loads(json.dumps(tn.APPS_SNAPSHOT))
        apps["apps"][0]["reached"] = [{"proto": "https", "address": "", "port": 443, "scope": "public"}]
        apps["apps"][0]["databases"] = [{"name": "app-one.db", "size": 4096}]
        apps["apps"][2]["databases"] = [{"name": "data.db", "size": 2048}]
        apps["apps"][0]["version"] = {"text": "v1.2.0", "repo": "/opt/app-one"}
        apps["host"] = [{"unit": "ssh.service", "name": "ssh", "label": "SSH", "active": "active", "version": "10.0p1",
                         "listens": [{"proto": "tcp", "address": "0.0.0.0", "port": 22, "scope": "all"}], "used_by": [], "note": None}]
        self.put("apps", apps)
        ports = self.tmp.path / "ports.json"
        data = tn.helper_data(self.tmp.path)
        data["written_at"] = iso(NOW)
        ports.write_text(json.dumps(data), encoding="utf-8")
        cn.NetworkCollector(self.store, own_units=("app-one", "app-two", "app-three", "app-four"), ports_file=ports,
                            http_get=lambda p, path, t: 200, ready_get=lambda h, p, t: (200, b'{"status":200,"readyConnections":1}'),
                            now=lambda: NOW).run_once()
        logs = self.tmp.path / "logs.json"
        logs.write_text(json.dumps({"written_at": iso(NOW), "groups": [
            tl.group("a1", "app-four.service", "err", {cl.hour_key(NOW): 3}, iso(NOW), message="boom")], "limit": [], "errors": []}),
            encoding="utf-8")
        cl.LogsCollector(self.store, own_units=("app-four",), logs_file=logs, now=lambda: NOW).run_once()


class FreePortTests(unittest.TestCase):
    def test_step_pattern(self):
        self.assertEqual(handbook.free_app_ports([7101, 7201, 7301], {7101, 7201, 7301})[0], [7401, 7501, 7601])
        self.assertEqual(handbook.free_app_ports([7101, 7201, 7301], {7401, 7601})[0], [7501, 7701, 7801])

    def test_fallback_above_highest(self):
        ports, why = handbook.free_app_ports([5000, 5003], {5000, 5003, 5004})
        self.assertEqual(ports, [5005, 5006, 5007])
        self.assertIn("5003", why)
        self.assertEqual(handbook.free_app_ports([], set())[0], [8000, 8001, 8002])
        self.assertTrue(all(p >= 1024 for p in handbook.free_app_ports([80, 443], set())[0]))

    def test_serve_and_funnel(self):
        self.assertEqual(handbook.free_serve_ports({443, 8443, 8444}, {8446}), [8445, 8447, 8448])
        self.assertEqual(handbook.free_funnel_ports({443, 10000}), [8443])
        self.assertEqual(handbook.free_funnel_ports({443, 8443, 10000}), [])


class BuildTests(Base):
    def test_nine_sections_without_any_reading(self):
        doc = handbook.build(self.store, None, now=NOW)
        self.assertEqual([s["title"] for s in doc["sections"]], TITLES)
        for s in doc["sections"][:6]:
            self.assertIn({"note": "No reading yet."}, s["blocks"], s["title"])
        md = handbook.to_markdown(doc)
        for n, t in enumerate(TITLES, 1):
            self.assertIn("\n## %d. %s\n" % (n, t), md)

    def test_full_build(self):
        self.fill()
        doc = handbook.build(self.store, self.tmp.path / "none.md", now=NOW)
        secs = {s["id"]: s for s in doc["sections"]}
        self.assertEqual(doc["host"], "pi-test")
        apps_rows = secs["apps"]["blocks"][1]["table"]["rows"]
        self.assertEqual([r[0] for r in apps_rows], ["**app-one**", "**app-two**", "**app-three**", "**app-four**"])
        self.assertIn("funnel :443", apps_rows[0][4])
        free = secs["ports"]["blocks"][-1]["ul"]
        self.assertTrue(free[0].startswith("Local app port: **7601**"), free[0])     # 7501 is busy
        self.assertIn("**8444**", free[1])
        db_rows = secs["databases"]["blocks"][0]["table"]["rows"]
        self.assertEqual(db_rows[1][-1], "**none**")
        steps = secs["new-app"]["blocks"][1]["ol"]
        self.assertEqual(len(steps), 7)
        self.assertIn("3 of 4 apps run as their own user", steps[0])
        self.assertIn("`7601`", steps[1])
        self.assertIn("1 of 2 apps with a database have a backup", steps[5])
        att = secs["attention"]["blocks"][0]["ul"]
        self.assertTrue(any("app-four: 3 errors in 24 h" in x for x in att))
        self.assertEqual(secs["attention"]["count"], len(att))
        self.assertTrue(any("Add your own rules" in b.get("note", "") for b in secs["new-app"]["blocks"]))

    def test_markdown_and_json_hold_the_same_facts(self):
        self.fill()
        doc = handbook.build(self.store, None, now=NOW)
        md = handbook.to_markdown(doc)
        for s in doc["sections"]:
            for b in s["blocks"]:
                for row in (b.get("table") or {}).get("rows", []):
                    for cell in row:
                        self.assertIn(str(cell).replace("|", "\\|"), md)
        # every table line has the same number of cells as its header
        for blockmd in re.findall(r"(?m)((?:^\|.*\|\n)+)", md):
            rows = blockmd.strip().split("\n")
            counts = {len(re.split(r"(?<!\\)\|", r)) for r in rows}
            self.assertEqual(len(counts), 1, blockmd)

    def test_pipe_in_cell_is_escaped(self):
        doc = {"host": "h", "written_at": iso(NOW), "privacy": "p", "sections": [
            {"id": "x", "title": "X", "as_of": None, "count": None, "blocks": [{"table": {"head": ["a", "b"], "rows": [["x|y", "z"]]}}]}]}
        self.assertIn("| x\\|y | z |", handbook.to_markdown(doc))


class HouseRulesTests(Base):
    def test_present_masked_and_cut(self):
        f = self.tmp.path / "handbook.md"
        f.write_text("Deploy with git pull.\n\nAPI_TOKEN=abc123secretvalue for the bot\n", encoding="utf-8")
        blocks = handbook.house_rules(f)
        self.assertEqual(blocks[0], {"quote": "Deploy with git pull."})
        doc = handbook.build(self.store, f, now=NOW)
        text = json.dumps(doc) + handbook.to_markdown(doc)
        self.assertNotIn("abc123secretvalue", text)
        self.assertIn("Deploy with git pull.", text)
        f.write_bytes(b"x" * (30 * 1024))
        blocks = handbook.house_rules(f)
        self.assertEqual(len(blocks[0]["quote"]), 20 * 1024)
        self.assertTrue(blocks[-1]["note"].startswith("Cut at 20 KB"))

    def test_missing_and_empty(self):
        self.assertIn("Add your own rules", handbook.house_rules(self.tmp.path / "none.md")[0]["note"])
        e = self.tmp.path / "empty.md"
        e.write_text("\n\n", encoding="utf-8")
        self.assertIn("is empty", handbook.house_rules(e)[0]["note"])

    def test_nothing_secret_in_outputs(self):
        self.fill()
        doc = handbook.build(self.store, None, now=NOW)
        text = json.dumps(doc) + handbook.to_markdown(doc)
        self.assertEqual(mask.find_unmasked(text), [])


class ApiTests(unittest.TestCase):
    def setUp(self):
        from smartdevops.__main__ import build_app
        from smartdevops.collect_services import ServicesCollector
        self.tmp = support.TempDir()
        rules = self.tmp.path / "handbook.md"
        rules.write_text("Deploy with git pull.\n", encoding="utf-8")
        cfg = config.load({"SDO_DATA_DIR": str(self.tmp.path), "SDO_WEB_DIR": str(support.ROOT / "web"),
                           "SDO_PORTS_FILE": str(self.tmp.path / "none-ports.json"), "SDO_DBS_FILE": str(self.tmp.path / "none-dbs.json"),
                           "SDO_LOGS_FILE": str(self.tmp.path / "none-logs.json"), "SDO_HANDBOOK_FILE": str(rules)})
        store = Store(cfg.db_path)
        store.setup()
        quiet = run.Runner(run.ALLOWED, lambda argv, timeout: (0, b"", b""))
        svc = ServicesCollector(store, quiet, ports_file=self.tmp.path / "none.json", ports_request=cfg.ports_request)
        self.app = build_app(cfg, services=svc, apps=support.quiet_apps(store, self.tmp.path))
        self.app.auth.set_password("correct horse battery", iterations=1000)
        self.live = support.LiveServer(self.app)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_sign_in_json_and_markdown(self):
        for path in ("/api/handbook", "/api/handbook.md"):
            r, _ = self.live.request("GET", path)
            self.assertEqual(r.status, 401, path)
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        cookie = r.getheader("Set-Cookie").split(";", 1)[0]
        r, raw = self.live.request("GET", "/api/handbook", cookie=cookie)
        self.assertEqual(r.status, 200)
        d = json.loads(raw)
        self.assertEqual(len(d["sections"]), 9)
        self.assertGreater(d["lines"], 20)
        r, raw = self.live.request("GET", "/api/handbook.md", cookie=cookie)
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "text/markdown; charset=utf-8")
        self.assertEqual(r.getheader("Cache-Control"), "no-store")
        self.assertRegex(r.getheader("Content-Disposition"), r'^attachment; filename="handbook-[A-Za-z0-9-]+-\d{4}-\d{2}-\d{2}\.md"$')
        text = raw.decode("utf-8")
        self.assertIn("## 7. Adding a new app", text)
        self.assertIn("> Deploy with git pull.", text)
        self.assertEqual(mask.find_unmasked(text), [])


class DeployTests(unittest.TestCase):
    def test_install_copies_example_only(self):
        text = (support.ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
        self.assertIn('"$HERE/handbook.md.example" "$ETC/handbook.md.example"', text)
        self.assertNotRegex(text, r'(>|install[^\n]*)\s*"?\$ETC/handbook\.md"?(\s|$)')
        ex = (support.ROOT / "deploy" / "handbook.md.example").read_text(encoding="utf-8")
        self.assertEqual(mask.find_unmasked(ex), [])


if __name__ == "__main__":
    unittest.main()

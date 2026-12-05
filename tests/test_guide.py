"""GUIDE-1 (D110 to D117): what to do for each "Needs a look" item. Synthetic data only."""
import support  # noqa: F401
import json
import re
import shlex
import unittest

from smartdevops import collect_host as ch
from smartdevops import guide, mask
from smartdevops.mask import SECRET_KEY

import test_handbook as th

KIND_RE = re.compile(r'"((?:unit|backup|disk|db|app|net|logs|kernel|throttling)-[a-z-]+|temperature|memory)"')
NOT_KINDS = {"backup-result"}          # an allow-list command name, not an item kind
COLLECTORS = ("collect_host.py", "collect_services.py", "collect_databases.py", "collect_apps.py", "collect_network.py", "collect_logs.py")

SUBJECTS = {
    "unit-failed": {"unit": "app-one-backup.service"}, "backup-failed": {"unit": "app-one-backup.service"},
    "backup-old": {"unit": "app-one-backup.service"}, "backup-not-run": {"unit": "app-one-backup.service"},
    "disk-unreadable": {"disk": "Backup stick", "path": "/mnt/stick"}, "disk-full": {"disk": "SD card", "path": "/"},
    "temperature": {}, "memory": {}, "throttling-now": {}, "throttling-boot": {}, "unit-restarts": {"unit": "app-two.service"},
    "db-new": {"db": "x.db", "path": "/srv/x.db", "app": "app-one", "folder": None},
    "db-missing": {"db": "x.db", "path": "/srv/x.db", "app": "app-one"}, "db-cannot-read": {"db": "x.db", "path": "/srv/x.db"},
    "db-integrity": {"db": "x.db", "path": "/srv/x.db", "folder": "/mnt/stick/x"},
    "db-backup-folder": {"db": "x.db", "folder": "/mnt/stick/x"}, "db-no-backup": {"db": "x.db", "app": "app-one", "folder": None},
    "db-backup-old": {"db": "x.db", "app": "app-one", "folder": "/mnt/stick/x"},
    "app-stopped": {"app": "app-four", "services": ["app-four-api.service", "app-four-collector.service"]},
    "app-health": {"app": "app-three", "services": ["app-three.service"], "port": 7301, "status": 404, "path": "/api/health"},
    "app-not-restarted": {"app": "app-one", "services": ["app-one.service"]},
    "app-restarts": {"app": "app-two", "services": ["app-two.service"]},
    "net-new-public": {"entry": ":8443 /", "app": "app-four", "kind_of_entry": "funnel", "port": 8443},
    "net-quick-tunnel": {"app": "app-three", "port": 7301}, "net-bypass": {"app": "app-two", "port": 7201, "proto": "tcp", "unit": "app-two.service"},
    "net-tunnel-down": {"port": 20241}, "net-outside-not-seen": {"app": "app-one", "name": "Payment API", "host": "api.pay.example.com"},
    "logs-app-errors": {"app": "app-four", "units": ["app-four-collector.service"]}, "kernel-power": {}, "kernel-oom": {},
}


def raised_kinds() -> set[str]:
    out = set()
    for name in COLLECTORS:
        text = (support.ROOT / "server" / "smartdevops" / name).read_text(encoding="utf-8")
        out |= {k for k in KIND_RE.findall(text) if not k.endswith("-other") and k not in NOT_KINDS}
    return out


class CoverageTests(unittest.TestCase):
    def test_every_kind_the_board_raises_has_guidance(self):
        kinds = raised_kinds()
        self.assertGreaterEqual(len(kinds), 29, sorted(kinds))
        self.assertEqual(sorted(k for k in kinds if k not in guide.GUIDES), [])
        self.assertEqual(sorted(k for k in guide.GUIDES if k not in SUBJECTS), [])

    def test_every_guide_is_complete(self):
        for kind, subject in SUBJECTS.items():
            g = guide.guide({"kind": kind, "subject": subject, "area": "Services"})
            self.assertTrue(g["means"], kind)
            self.assertTrue(g["check"] or g["fix"], kind)
            for c in g["check"] + g["fix"]:
                self.assertTrue(c.get("cmd") or c.get("note"), kind)
            for f in g["fix"]:
                if f.get("cmd"):
                    self.assertEqual(f["changes"], f["cmd"].startswith("sudo "), kind)
            for k in ("means", "check", "fix", "caution", "page"):
                self.assertIn(k, g)

    def test_names_are_filled_in(self):
        g = guide.guide({"kind": "backup-failed", "subject": {"unit": "app-one-backup.service"}, "area": "Backup"})
        self.assertIn("app-one-backup.service", g["means"])
        self.assertEqual(g["check"][0]["cmd"], "journalctl -u app-one-backup.service -n 40 --no-pager")
        self.assertTrue(g["fix"][0]["changes"])
        g = guide.guide({"kind": "net-bypass", "subject": SUBJECTS["net-bypass"], "area": "Network"})
        self.assertIn("'( sport = :7201 )'", g["check"][0]["cmd"])
        self.assertTrue(g["caution"])
        self.assertEqual(g["page"], "network")

    def test_unknown_kind(self):
        self.assertIsNone(guide.guide({"kind": "something-new", "subject": {}}))
        self.assertIsNone(guide.guide({"title": "no kind"}))


class SafetyTests(unittest.TestCase):
    def test_values_are_one_quoted_argument(self):
        evil = "x; rm -rf / #'\"$(id).service"
        g = guide.guide({"kind": "unit-failed", "subject": {"unit": evil}})
        for c in g["check"] + g["fix"]:
            if not c.get("cmd"):
                continue
            words = shlex.split(c["cmd"].split(" && ")[0].split(" | ")[0])
            self.assertIn(evil, words, c["cmd"])

    def test_port_must_be_a_number(self):
        with self.assertRaises((ValueError, TypeError)):
            guide.guide({"kind": "net-bypass", "subject": {"port": "1; reboot", "app": "a"}})


class ItemTests(unittest.TestCase):
    def test_host_items_carry_kind_and_subject(self):
        snap = {"failed_units": ["x.service"], "backups": [{"unit": "b.service", "ok": False, "ended_at": "t", "result": "exit-code"}],
                "disks": {"root": {"path": "/", "percent": 97.0, "free": 1}}, "temp_c": 85.0, "memory": {"percent": 98.0},
                "throttled": {"known": True, "now": ["under-voltage"]}}
        items = ch.attention(snap)
        self.assertEqual({i["kind"] for i in items}, {"unit-failed", "backup-failed", "disk-full", "temperature", "memory", "throttling-now"})
        for i in items:
            self.assertIsInstance(i["subject"], dict)
            for k in i["subject"]:
                self.assertIsNone(SECRET_KEY.search(k), k)       # no field name the masking would hide

    def test_all_subject_field_names_survive_masking(self):
        for subject in SUBJECTS.values():
            self.assertEqual(mask.mask_obj(subject), subject)


class ApiTests(th.Base):
    def test_overview_alerts_and_tool_carry_guidance(self):
        from smartdevops import config, mcp, run
        from smartdevops.__main__ import build_app
        from smartdevops.collect_services import ServicesCollector
        self.fill()
        tmp = self.tmp.path
        cfg = config.load({"SDO_DATA_DIR": str(tmp), "SDO_WEB_DIR": str(support.ROOT / "web"),
                           "SDO_PORTS_FILE": str(tmp / "ports.json"), "SDO_DBS_FILE": str(tmp / "none-dbs.json"),
                           "SDO_LOGS_FILE": str(tmp / "logs.json")})
        import shutil
        shutil.copy(self.store.path, cfg.db_path) if self.store.path != cfg.db_path else None
        from smartdevops.store import Store
        store = Store(cfg.db_path)
        quiet = run.Runner(run.ALLOWED, lambda argv, timeout: (0, b"", b""))
        svc = ServicesCollector(store, quiet, ports_file=tmp / "none.json", ports_request=cfg.ports_request)
        app = build_app(cfg, services=svc, apps=support.quiet_apps(store, tmp))
        live = support.LiveServer(app)
        try:
            app.auth.set_password("correct horse battery", iterations=1000)
            r, _ = live.request("POST", "/api/signin", {"password": "correct horse battery"})
            cookie = r.getheader("Set-Cookie").split(";", 1)[0]
            r, raw = live.request("GET", "/api/overview", cookie=cookie)
            items = json.loads(raw).get("attention") or []
            self.assertTrue(items)
            self.assertTrue(all("guide" in i for i in items))
            self.assertTrue(any(i["guide"] and i["guide"]["means"] for i in items))
            self.assertEqual(mask.find_unmasked(raw.decode()), [])
            res = mcp.tool_needs_a_look(store, th.NOW)
            self.assertIn("what_to_do", res["content"][0]["text"])
        finally:
            live.stop()


if __name__ == "__main__":
    unittest.main()

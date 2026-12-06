"""GUIDE-1 (D110 to D117) and GUIDE-1b (D121 to D128): plain guidance for every item and every page mark. Synthetic data only."""
import support  # noqa: F401
import json
import re
import shlex
import unittest

from smartdevops import collect_host as ch
from smartdevops import guide, marks, mask
from smartdevops.mask import SECRET_KEY

import test_handbook as th

KIND_RE = re.compile(r'"((?:unit|backup|disk|db|app|net|logs|kernel|throttling|host|helper|proj)-[a-z-]+|temperature|memory)"')
NOT_KINDS = {"backup-result"}          # an allow-list command name, not an item kind
SOURCES = ("collect_host.py", "collect_services.py", "collect_databases.py", "collect_apps.py", "collect_network.py", "collect_logs.py",
           "marks.py", "projects.py")
LEVELS = {"now", "soon", "fine", "info"}

SUBJECTS = {
    "unit-failed": {"unit": "app-one.service"}, "backup-failed": {"unit": "app-one-backup.service", "result": "exit-code"},
    "backup-old": {"unit": "app-one-backup.service", "hours": 30}, "backup-not-run": {"unit": "app-one-backup.service"},
    "disk-unreadable": {"disk": "Backup stick", "path": "/mnt/stick"}, "disk-full": {"disk": "SD card", "path": "/", "percent": 96, "free": "1.2 GB"},
    "temperature": {"celsius": 82}, "memory": {"percent": 97}, "throttling-now": {"flags": ["under-voltage"]}, "throttling-boot": {"flags": []},
    "unit-restarts": {"unit": "app-two.service", "n": 4},
    "host-not-running": {"unit": "smbd.service", "label": "Samba", "active": "inactive"},
    "db-new": {"db": "x.db", "path": "/srv/x.db", "app": "app-one", "folder": None},
    "db-missing": {"db": "x.db", "path": "/srv/x.db", "app": "app-one"}, "db-cannot-read": {"db": "x.db", "path": "/srv/x.db", "error": "unable to open"},
    "db-integrity": {"db": "x.db", "path": "/srv/x.db", "folder": "/mnt/stick/x"},
    "db-backup-folder": {"db": "x.db", "folder": "/mnt/stick/x"}, "db-no-backup": {"db": "x.db", "app": "app-one", "folder": None},
    "db-backup-old": {"db": "x.db", "app": "app-one", "folder": "/mnt/stick/x"},
    "db-changed-while-reading": {"db": "x.db", "app": "app-one"}, "db-not-opened": {"db": "x.db", "path": "/srv/x.db"},
    "db-too-slow": {"db": "x.db", "path": "/srv/x.db"}, "db-gone": {"db": "x.db", "since": "2026-12-01 10:00"},
    "db-leftover": {"path": "/srv/old/y.db", "belongs_to": "app-gone"}, "db-column-changed": {"db": "x.db", "app": "app-one", "tables": ["users"]},
    "app-stopped": {"app": "app-four", "services": ["app-four-api.service", "app-four-collector.service"]},
    "app-health": {"app": "app-three", "services": ["app-three.service"], "port": 7301, "status": 404, "path": "/"},
    "app-not-restarted": {"app": "app-one", "services": ["app-one.service"], "version": "v1.2 · abc1234"},
    "app-restarts": {"app": "app-two", "services": ["app-two.service"], "n": 5},
    "net-new-public": {"entry": ":8443 /", "app": "app-four", "kind_of_entry": "funnel", "port": 8443, "target": "http://127.0.0.1:7401"},
    "net-quick-tunnel": {"app": "app-three", "port": 7301}, "net-bypass": {"app": "app-two", "port": 7201, "proto": "tcp", "unit": "app-two.service"},
    "net-lan-own": {"app": "app-five", "port": 7501, "proto": "tcp", "unit": "app-five.service"},
    "net-answer": {"entry": "funnel :443 /", "app": "app-one", "port": 7101, "status": 502, "ms": 30, "path": "/", "unit": "app-one.service"},
    "net-entry-gone": {"entry": "funnel :8443 /", "since": "2026-12-01 10:00"},
    "net-tunnel-down": {"port": 20241}, "net-outside-not-seen": {"app": "app-one", "name": "Payment API", "host": "api.pay.example.com"},
    "net-outside-error": {"app": "app-one", "name": "Payment API", "host": "api.pay.example.com", "error": "name not found"},
    "logs-app-errors": {"app": "app-four", "units": ["app-four-collector.service"], "unit": "app-four-collector.service", "n24": 40,
                        "message": "ConnectionRefusedError: [Errno 111] Connection refused"},
    "logs-group": {"unit": "app-four-collector.service", "app": "app-four", "level": "err", "message": "Connection refused", "n24": 288, "own": True},
    "logs-line-limit": {"units": ["noisy.service"]}, "kernel-power": {"message": "Undervoltage detected!", "n24": 3},
    "kernel-oom": {"message": "Out of memory: Killed process 123 (python3)"}, "helper-error": {"page": "apps", "text": "apps.conf line 4: unknown word"},
    # PROJ-1 (D137): project states; the commands run on the owner's PC and only read
    "proj-unmerged": {"repo": "demo-app", "default": "main", "branches": ["unit/forecast-2", "unit/b"]},
    "proj-handover-old": {"repo": "demo-app", "handover": "1 Dec", "pushed": "6 Dec", "days": 5},
    "proj-no-handover": {"repo": "demo-app"}, "proj-quiet": {"repo": "demo-app", "pushed": "30 Oct", "days": 37},
    "proj-current": {"repo": "demo-app", "handover": "6 Dec", "pushed": "6 Dec", "default": "main"},
    "proj-github-error": {"repo": "demo-app", "reason": "timeout"}, "proj-rate-limit": {"reset": "14:20", "owner": "demo-org", "setting": "SDO_GITHUB_TOKEN_DEMO_ORG"},
    "proj-token-rejected": {"owner": "demo-org", "setting": "SDO_GITHUB_TOKEN_DEMO_ORG"},
}


def raised_kinds() -> set[str]:
    out = set()
    for name in SOURCES:
        text = (support.ROOT / "server" / "smartdevops" / name).read_text(encoding="utf-8")
        out |= {k for k in KIND_RE.findall(text) if not k.endswith("-other") and k not in NOT_KINDS}
    return out


def texts(g) -> list[str]:
    return [g["serious"]["text"], g["seen"], g["means"], g.get("caution") or ""] + [c.get("note") or "" for c in g["check"] + g["fix"]]


class CoverageTests(unittest.TestCase):
    def test_every_kind_the_board_raises_has_guidance(self):
        kinds = raised_kinds()
        self.assertGreaterEqual(len(kinds), 44, sorted(kinds))
        self.assertEqual(sorted(k for k in kinds if k not in guide.GUIDES), [])
        self.assertEqual(sorted(k for k in guide.GUIDES if k not in SUBJECTS), [])

    def test_every_guide_has_the_new_shape(self):
        for kind, subject in SUBJECTS.items():
            g = guide.guide({"kind": kind, "subject": subject, "area": "Services", "title": "T", "why": "W"})
            self.assertIn(g["serious"]["level"], LEVELS, kind)
            self.assertTrue(g["serious"]["text"] and g["serious"]["label"] and g["serious"]["pill"], kind)
            self.assertTrue(g["seen"], kind)
            self.assertTrue(g["means"], kind)
            self.assertNotEqual(g["means"], g["seen"], kind)
            self.assertTrue(g["check"] or g["fix"], kind)
            for c in g["check"] + g["fix"]:
                self.assertTrue(c.get("cmd") or c.get("note"), kind)
            for f in g["fix"]:
                self.assertEqual(f.get("changes", False), bool(f.get("cmd")) and f["cmd"].startswith("sudo "), kind)
            for k in ("serious", "seen", "means", "check", "fix", "caution", "page", "words"):
                self.assertIn(k, g)

    def test_means_does_not_repeat_the_title(self):
        items = ch.attention({"failed_units": ["x.service"], "disks": {"root": {"path": "/", "percent": 97.0, "free": 1}}})
        for i in items:
            g = guide.guide(i)
            self.assertNotIn(i["title"], g["means"])
            self.assertNotEqual(g["means"].strip(". "), i["why"].strip(". "))

    def test_names_are_filled_in(self):
        g = guide.guide({"kind": "backup-failed", "subject": {"unit": "app-one-backup.service", "result": "exit-code"}, "area": "Backup"})
        self.assertIn("app-one-backup.service", g["seen"])
        self.assertIn("app-one", g["serious"]["text"])
        self.assertEqual(g["check"][0]["cmd"], "journalctl -u app-one-backup.service -n 40 --no-pager")
        self.assertTrue(g["fix"][0]["changes"])
        g = guide.guide({"kind": "net-bypass", "subject": SUBJECTS["net-bypass"], "area": "Network"})
        self.assertIn("'( sport = :7201 )'", g["check"][0]["cmd"])
        self.assertTrue(g["caution"])
        self.assertEqual(g["page"], "network")

    def test_unknown_kind(self):
        self.assertIsNone(guide.guide({"kind": "something-new", "subject": {}}))
        self.assertIsNone(guide.guide({"title": "no kind"}))


class ProjectGuideTests(unittest.TestCase):
    """PROJ-1 (D137): commands run on the owner's PC, never sudo, never anything that changes; every value is quoted (D114)."""
    def test_pc_commands_only_read_and_are_marked(self):
        for kind in (k for k in SUBJECTS if k.startswith("proj-")):
            g = guide.guide_for(kind, SUBJECTS[kind], "projects")
            for c in g["check"] + g["fix"]:
                if c.get("cmd"):
                    self.assertEqual(c.get("where"), "pc", kind)
                    self.assertRegex(c["cmd"], r"^git (branch|log|status|ls-files) ", kind)
                    self.assertNotIn("sudo", c["cmd"], kind)
                    self.assertFalse(c.get("changes"), kind)

    def test_values_are_quoted(self):
        g = guide.guide_for("proj-unmerged", {"repo": "x", "default": "main; rm -rf /", "branches": ["unit/a b"]}, "projects")
        cmds = [c["cmd"] for c in g["check"] if c.get("cmd")]
        self.assertIn("git branch -r --no-merged 'main; rm -rf /'", cmds)
        self.assertEqual(shlex.split(cmds[1])[-1], "main; rm -rf /..origin/unit/a b")

    def test_levels(self):
        lv = lambda k: guide.guide_for(k, SUBJECTS[k])["serious"]["level"]
        self.assertEqual([lv("proj-unmerged"), lv("proj-handover-old"), lv("proj-no-handover"), lv("proj-quiet"), lv("proj-current")],
                         ["soon", "soon", "soon", "info", "fine"])
        self.assertEqual(lv("proj-token-rejected"), "soon")
        self.assertIn("14:20", guide.guide_for("proj-rate-limit", SUBJECTS["proj-rate-limit"])["seen"])
        self.assertIn("HTTP 401", guide.guide_for("proj-token-rejected", {})["seen"])
        # PROJ-2 (D141): with several owners the guides name the owner and the setting to renew; without an owner the PROJ-1 words stay
        for kind in ("proj-token-rejected", "proj-rate-limit"):
            blob = json.dumps(guide.guide_for(kind, SUBJECTS[kind], "projects"))
            self.assertIn("demo-org", blob, kind)
            self.assertIn("SDO_GITHUB_TOKEN_DEMO_ORG", blob, kind)
        self.assertIn("SDO_GITHUB_TOKEN ", json.dumps(guide.guide_for("proj-token-rejected", {}, "projects")) + " ")
        g = guide.guide_for("proj-github-error", {"owner": "demo-org", "reason": "HTTP 404"}, "projects")
        self.assertIn("the repositories of demo-org", g["seen"])
        self.assertIn("timeout", guide.guide_for("proj-github-error", SUBJECTS["proj-github-error"])["seen"])


class AnswerTests(unittest.TestCase):
    """D124: the answer decides the text."""
    CASES = {None: "now", 404: "fine", 401: "fine", 403: "fine", 302: "fine", 500: "soon", 503: "soon"}

    def health(self, status, ms=20):
        return guide.guide_for("app-health", {"app": "app-three", "services": ["app-three.service"], "port": 7301, "status": status,
                                              "path": "/", "ms": ms})

    def test_levels_and_texts_differ(self):
        seen = set()
        for status, level in self.CASES.items():
            g = self.health(status)
            self.assertEqual(g["serious"]["level"], level, status)
            seen.add(g["means"])
        slow = self.health(200, ms=2500)
        self.assertEqual(slow["serious"]["level"], "fine")
        self.assertIn("2500 ms", slow["seen"])
        seen.add(slow["means"])
        self.assertEqual(len(seen), 7)            # 500 and 503 share the 5xx text; 401 and 403 each name their code

    def test_404_explains_and_offers_addresses(self):
        g = self.health(404)
        self.assertIn("404 Not Found", g["seen"])
        self.assertIn("http://127.0.0.1:7301/", g["seen"])
        self.assertIn("running", g["serious"]["text"])
        self.assertTrue(any("/api/health" in (c["cmd"] or "") for c in g["check"]))
        self.assertTrue(any("health app-three off" in c["note"] for c in g["fix"]))

    def test_no_answer_offers_restart(self):
        g = self.health(None)
        self.assertTrue(any((f["cmd"] or "").startswith("sudo systemctl restart") for f in g["fix"]))

    def test_public_entry_answer(self):
        g = guide.guide_for("net-answer", SUBJECTS["net-answer"], "network")
        self.assertEqual(g["serious"]["level"], "soon")
        self.assertIn("funnel :443 /", g["seen"])


class LogTests(unittest.TestCase):
    """D126: log groups are explained from a fixed table."""
    SAMPLES = {
        "traceback": "Traceback (most recent call last):", "connection refused": "OSError: [Errno 111] Connection refused".replace("OSError: ", ""),
        "timed out": "request to sensor timed out", "permission denied": "open /srv/x: permission denied",
        "no space": "write failed: No space left on device", "address in use": "bind: address already in use",
        "name resolution": "Temporary failure in name resolution", "certificate": "certificate has expired",
        "database locked": "sqlite3.OperationalError: database is locked".replace("sqlite3.OperationalError: ", ""),
        "out of memory": "Out of memory: Killed process 42", "under-voltage": "Undervoltage detected!",
        "start too quickly": "Start request repeated too quickly.", "failed with result": "x.service: Failed with result 'exit-code'.",
        "failed to start": "Failed to start x.service - X.",
    }

    def test_every_pattern_is_matched(self):
        self.assertEqual(sorted(self.SAMPLES), sorted(p[0] for p in guide.LOG_PATTERNS))
        for name, msg in self.SAMPLES.items():
            self.assertEqual(guide.log_pattern(msg)[0], name, msg)

    def test_no_match_gets_the_general_text(self):
        self.assertIsNone(guide.log_pattern("something odd happened"))
        g = guide.guide_for("logs-group", {"unit": "app-one.service", "level": "err", "message": "something odd happened", "n24": 2, "own": True})
        self.assertIn("went wrong", g["means"])
        self.assertEqual(g["serious"]["level"], "fine")

    def test_seriousness(self):
        base = {"unit": "app-one.service", "message": "Connection refused"}
        lvl = lambda **k: guide.guide_for("logs-group", {**base, **k})["serious"]["level"]
        self.assertEqual(lvl(level="err", own=True, n24=100), "soon")
        self.assertEqual(lvl(level="err", own=True, n24=2, new=True), "soon")
        self.assertEqual(lvl(level="err", own=True, n24=2), "fine")
        self.assertEqual(lvl(level="err", own=False, n24=50), "fine")
        self.assertEqual(lvl(level="warn", own=False, n24=50), "info")
        self.assertEqual(guide.guide_for("logs-group", {"unit": "kernel", "level": "warn", "message": "No space left on device", "n24": 1})["serious"]["level"], "now")

    def test_user_unit_and_kernel_commands(self):
        g = guide.guide_for("logs-group", {"unit": "user@1000.service", "user_unit": "app-x.service", "level": "warn", "message": "x", "n24": 1})
        self.assertIn("_SYSTEMD_USER_UNIT=app-x.service", g["check"][0]["cmd"])
        g = guide.guide_for("logs-group", {"unit": "kernel", "level": "warn", "message": "x", "n24": 1})
        self.assertTrue(g["check"][0]["cmd"].startswith("journalctl -k"))


class WordTests(unittest.TestCase):
    """D122: every technical word a text uses comes with its explanation."""
    def test_words_used_are_listed(self):
        for kind, subject in SUBJECTS.items():
            g = guide.guide_for(kind, subject)
            listed = {w["term"] for w in g["words"]}
            blob = "\n".join(texts(g))
            for term, rx in guide._WORD_RE.items():
                self.assertEqual(bool(rx.search(blob)), term in listed, (kind, term))
            for w in g["words"]:
                self.assertEqual(w["text"], guide.WORDS[w["term"]])

    def test_jargon_is_in_the_list(self):
        for term in ("systemd", "timer", "port", "LAN", "funnel", "tunnel", "WAL", "health check", "journal", "kernel", "SQLite", "cron"):
            self.assertIn(term, guide.WORDS)

    def test_word_matching_is_whole_word(self):
        self.assertIsNone(guide._WORD_RE["port"].search("support and reports"))
        self.assertIsNone(guide._WORD_RE["unit"].search("units and community"))
        self.assertIsNotNone(guide._WORD_RE["LAN"].search("devices on your LAN can"))


class SafetyTests(unittest.TestCase):
    def test_values_are_one_quoted_argument(self):
        evil = "x; rm -rf / #'\"$(id).service"
        for kind in ("unit-failed", "host-not-running", "unit-restarts", "logs-group"):
            g = guide.guide_for(kind, {"unit": evil, "level": "err", "message": "m", "n24": 1})
            for c in g["check"] + g["fix"]:
                if not c.get("cmd"):
                    continue
                words = shlex.split(c["cmd"].split(" && ")[0].split(" | ")[0])
                self.assertIn(evil, words, c["cmd"])

    def test_port_must_be_a_number(self):
        with self.assertRaises((ValueError, TypeError)):
            guide.guide({"kind": "net-bypass", "subject": {"port": "1; reboot", "app": "a"}})
        with self.assertRaises((ValueError, TypeError)):
            guide.guide_for("app-health", {"app": "a", "port": "1; reboot", "status": 404})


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

    def test_guides_survive_masking(self):
        for kind, subject in SUBJECTS.items():
            g = guide.guide_for(kind, subject)
            self.assertEqual(mask.mask_obj(g), g, kind)


class MarkTests(unittest.TestCase):
    """D125: marks on every page, from synthetic views."""
    def kinds(self, rows):
        return [m["kind"] for r in rows for m in r.get("marks") or []]

    def test_services(self):
        v = marks.services({"snapshot": {"units": [{"unit": "a.service", "active": "failed"}, {"unit": "b.service", "active": "active", "restarts_24h": 3},
                                                   {"unit": "c.service", "active": "inactive"}],
                                         "timers": [{"timer": "a-backup.timer", "service": "a-backup.service", "ok": False, "result": "exit-code"}],
                                         "ports": {"errors": ["ports.json unreadable"]}}})
        s = v["snapshot"]
        self.assertEqual(self.kinds(s["units"]), ["unit-failed", "unit-restarts"])
        self.assertEqual(s["units"][2]["marks"], [])
        self.assertEqual(self.kinds(s["timers"]), ["backup-failed"])
        self.assertEqual([m["kind"] for m in v["page_marks"]], ["helper-error"])
        self.assertEqual(s["units"][0]["marks"][0]["level"], "now")

    def test_apps_and_host(self):
        app = {"name": "app-three", "services": [{"unit": "app-three.service", "listens": [{"port": 7301}]}], "version": {"text": "v1"},
               "health": {"status": 404, "path": "/", "ms": 3, "level": "warn"},
               "problems": [{"level": "warn", "text": "health: 404", "kind": "app-health"}]}
        v = marks.apps({"snapshot": {"apps": [app], "deploys": [{"app": "app-three", "restarted": False}],
                                     "host": [{"unit": "smbd.service", "label": "Samba", "active": "inactive", "enabled": "enabled"},
                                              {"unit": "cups.service", "label": "Printing", "active": "failed", "enabled": "enabled"}]}})
        s = v["snapshot"]
        self.assertEqual(self.kinds(s["apps"]), ["app-health"])
        self.assertEqual(s["apps"][0]["marks"][0]["level"], "fine")
        self.assertEqual(self.kinds(s["deploys"]), ["app-not-restarted"])
        self.assertEqual(self.kinds(s["host"]), ["host-not-running", "unit-failed"])

    def test_databases(self):
        dbs = [{"name": "a.db", "path": "/srv/a.db", "app": "a", "exists": True, "error": "changed while reading; next try in an hour", "problems": [], "tables": []},
               {"name": "b.db", "path": "/srv/b.db", "app": "b", "exists": True, "integrity": "too slow", "problems": ["no backup copy found"],
                "tables": [{"name": "users", "changed_at": "2026-12-01T00:00:00Z"}], "new": True},
               {"name": "c.db", "path": "/srv/c.db", "app": "c", "gone": True, "gone_since": "2026-12-01T00:00:00Z", "problems": []}]
        v = marks.databases({"snapshot": {"databases": dbs, "copies": [{"path": "/srv/old.db", "kind": "leftover of a removed app", "belongs_to": "z"},
                                                                       {"path": "/srv/a.db.bak", "kind": "copy", "belongs_to": "a.db"}]}})
        s = v["snapshot"]
        self.assertEqual(self.kinds(s["databases"]), ["db-changed-while-reading", "db-new", "db-too-slow", "db-no-backup", "db-column-changed", "db-gone"])
        self.assertEqual(self.kinds(s["copies"]), ["db-leftover"])

    def test_network(self):
        entries = [{"entry": "*:7201 tcp", "kind": "lan", "level": "bad", "why": "also on the LAN: bypasses the proxy", "port": 7201, "app": "app-two"},
                   {"entry": "*:7501 tcp", "kind": "lan", "level": "warn", "why": "your service listens on the LAN", "port": 7501, "app": "app-five"},
                   {"entry": "funnel :443 /", "kind": "funnel", "new": True, "target_port": 7101, "app": "app-one",
                    "answer": {"level": "bad", "status": None, "ms": None, "path": "/"}},
                   {"entry": "x.trycloudflare.com", "kind": "quick", "level": "warn", "target_port": 7301},
                   {"entry": "funnel :8443 /", "kind": "funnel", "gone": True, "gone_since": "2026-12-01T00:00:00Z"}]
        v = marks.network({"snapshot": {"entries": entries, "tunnel": {"state": "down"},
                                        "outside": [{"app": "a", "name": "N", "host": "h.example.com", "level": "warn"},
                                                    {"app": "a", "name": "M", "host": "m.example.com", "level": None, "error": "name not found"}],
                                        "helper": {"errors": []}, "routes": {"errors": []}, "connections_ok": True}})
        s = v["snapshot"]
        self.assertEqual(self.kinds(s["entries"]), ["net-bypass", "net-lan-own", "net-new-public", "net-answer", "net-quick-tunnel", "net-entry-gone"])
        self.assertEqual(self.kinds(s["outside"]), ["net-outside-not-seen", "net-outside-error"])
        self.assertEqual([m["kind"] for m in v["page_marks"]], ["net-tunnel-down"])

    def test_logs(self):
        groups = [{"unit": "app-four-collector.service", "kind": "own", "app": "app-four", "level": "err", "message": "Connection refused", "n24": 288},
                  {"unit": "kernel", "kind": "system", "level": "warn", "message": "x", "n24": 0}]
        v = marks.logs({"snapshot": {"groups": groups, "helper": {"ok": True, "limit": ["noisy.service"], "errors": []}, "read": True}})
        self.assertEqual(self.kinds(v["snapshot"]["groups"]), ["logs-group"])
        self.assertEqual(v["snapshot"]["groups"][0]["marks"][0]["level"], "soon")
        self.assertEqual([m["kind"] for m in v["page_marks"]], ["logs-line-limit"])

    def test_empty_views(self):
        for f in (marks.services, marks.apps, marks.databases, marks.network, marks.logs):
            self.assertEqual(f({"snapshot": None}), {"snapshot": None})


class ApiTests(th.Base):
    def test_overview_pages_and_tool_carry_guidance(self):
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
            self.assertTrue(any(i["guide"] and i["guide"]["serious"]["level"] in LEVELS for i in items))
            self.assertEqual(mask.find_unmasked(raw.decode()), [])
            for page in ("services", "databases", "apps", "network", "logs"):
                r, raw = live.request("GET", "/api/" + page, cookie=cookie)
                self.assertEqual(r.status, 200, page)
                self.assertEqual(mask.find_unmasked(raw.decode()), [], page)
            res = mcp.tool_needs_a_look(store, th.NOW)
            self.assertIn("what_to_do", res["content"][0]["text"])
            self.assertIn("serious", res["content"][0]["text"])
        finally:
            live.stop()


if __name__ == "__main__":
    unittest.main()

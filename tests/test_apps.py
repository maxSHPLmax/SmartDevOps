"""S4: apps helper (git metadata), apps collector (grouping, health, deploys, host services), /api/apps.
Synthetic data only: fake folders, fake commands, a fake HTTP server on 127.0.0.1."""
import support  # noqa: F401
import http.server
import json
import os
import threading
import unittest
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from smartdevops import apps_helper as ah
from smartdevops import collect_apps as ca
from smartdevops import config, run
from smartdevops.store import Store, iso

NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)
SECRET_NAME = "Person Secret-Author-7c1"
SECRET_MAIL = "author-7c1@example.invalid"
SECRET_MSG = "commit message that must never leave the folder 7c1"


def sha(ch: str) -> str:
    return ch * 40


def stamp(dt: datetime) -> int:
    return int(dt.timestamp())


def make_repo(folder: Path, commit: str, branch: str = "main", packed: bool = False, reflog_at: datetime | None = None,
              old: str | None = None) -> Path:
    g = folder / ".git"
    (g / "refs" / "heads").mkdir(parents=True)
    (g / "refs" / "tags").mkdir(parents=True)
    (g / "logs").mkdir()
    (g / "HEAD").write_text("ref: refs/heads/%s\n" % branch)
    if packed:
        (g / "packed-refs").write_text("# pack-refs with: peeled fully-peeled sorted\n%s refs/heads/%s\n" % (commit, branch))
    else:
        (g / "refs" / "heads" / branch).write_text(commit + "\n")
    if reflog_at:
        (g / "logs" / "HEAD").write_text(
            "%s %s Someone Else <else@example.invalid> %d +0000\tclone: from somewhere\n" % (sha("0"), old or sha("1"), stamp(reflog_at) - 999)
            + "%s %s %s <%s> %d +0100\tpull: %s\n" % (old or sha("1"), commit, SECRET_NAME, SECRET_MAIL, stamp(reflog_at), SECRET_MSG))
    return g


def loose_tag_object(g: Path, tag_sha: str, target: str) -> None:
    body = ("object %s\ntype commit\ntag v9\ntagger %s <%s> 1 +0000\n\n%s\n" % (target, SECRET_NAME, SECRET_MAIL, SECRET_MSG)).encode()
    raw = b"tag %d\x00" % len(body) + body
    p = g / "objects" / tag_sha[:2] / tag_sha[2:]
    p.parent.mkdir(parents=True)
    p.write_bytes(zlib.compress(raw))


class HelperFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.root = self.tmp.path

    def tearDown(self):
        self.tmp.cleanup()

    def test_branch_commit_tags_and_reflog_without_author_or_message(self):
        app = self.root / "app-one"
        g = make_repo(app, sha("a"), reflog_at=NOW - timedelta(hours=2))
        (g / "refs" / "tags" / "v2.6.0").write_text(sha("9") + "\n")          # another commit
        (g / "refs" / "tags" / "v2.6.1").write_text(sha("a") + "\n")          # lightweight tag on HEAD
        loose_tag_object(g, sha("b"), sha("a"))
        (g / "refs" / "tags" / "v2.10.0").write_text(sha("b") + "\n")         # annotated tag object -> HEAD
        info = ah.folder_info(str(app))
        git = info["git"]
        self.assertEqual(git["commit"], sha("a"))
        self.assertEqual(git["branch"], "main")
        self.assertEqual(git["tags"], ["v2.6.1", "v2.10.0"])                # natural order, newest last
        self.assertEqual(git["last"], {"old": sha("1"), "new": sha("a"), "at": iso(NOW - timedelta(hours=2))})
        text = json.dumps(info)
        for secret in (SECRET_NAME, SECRET_MAIL, SECRET_MSG, "pull", "clone", "else@example"):
            self.assertNotIn(secret, text)

    def test_packed_refs_and_peeled_annotated_tag(self):
        app = self.root / "app-two"
        g = make_repo(app, sha("c"), packed=True)
        with open(g / "packed-refs", "a") as f:
            f.write("%s refs/tags/1.0\n^%s\n%s refs/tags/0.9\n" % (sha("d"), sha("c"), sha("e")))
        git = ah.folder_info(str(app))["git"]
        self.assertEqual(git["commit"], sha("c"))
        self.assertEqual(git["tags"], ["1.0"])
        self.assertIsNone(git["last"])

    def test_detached_head_worktree_file_and_version_file(self):
        app = self.root / "app-three"
        g = make_repo(app, sha("f"))
        (g / "HEAD").write_text(sha("f") + "\n")
        self.assertEqual(ah.folder_info(str(app))["git"]["branch"], None)
        # a worktree: .git is a file pointing at the real folder
        wt = self.root / "app-wt"
        wt.mkdir()
        (wt / ".git").write_text("gitdir: %s\n" % g.as_posix())
        self.assertEqual(ah.folder_info(str(wt))["git"]["commit"], sha("f"))
        # no git: VERSION file, first line only, checked against a strict pattern
        five = self.root / "app-five"
        five.mkdir()
        (five / "VERSION").write_text("v1.4.0\nsecond line is never read out\n")
        info = ah.folder_info(str(five))
        self.assertIsNone(info["git"])
        self.assertEqual(info["version_file"]["text"], "v1.4.0")
        (five / "VERSION").write_text("token=abc def\n")
        self.assertIsNone(ah.folder_info(str(five))["version_file"]["text"])

    def test_bad_head_and_missing_folder(self):
        app = self.root / "app-bad"
        g = make_repo(app, sha("a"))
        (g / "HEAD").write_text("something else entirely\n")
        self.assertEqual(ah.folder_info(str(app))["git"], {"error": "HEAD not readable"})
        self.assertEqual(ah.folder_info(str(self.root / "nope")), {"error": "folder missing"})

    def test_ref_that_is_not_a_commit_is_dropped(self):
        app = self.root / "app-x"
        g = make_repo(app, "not-a-sha secret=1")
        self.assertIsNone(ah.folder_info(str(app))["git"]["commit"])
        self.assertNotIn("secret", json.dumps(ah.folder_info(str(app))))
        self.assertTrue(g.exists())

    @unittest.skipIf(os.name == "nt", "symlinks need extra rights on Windows")
    def test_symlinks_are_not_followed(self):
        outside = self.root / "outside.txt"
        outside.write_text("ref: refs/heads/" + "x" * 10 + "\n")
        app = self.root / "app-link"
        g = make_repo(app, sha("a"))
        (g / "HEAD").unlink()
        os.symlink(outside, g / "HEAD")
        self.assertEqual(ah.folder_info(str(app))["git"], {"error": "HEAD not readable"})
        five = self.root / "app-v"
        five.mkdir()
        os.symlink(outside, five / "VERSION")
        self.assertIsNone(ah.folder_info(str(five))["version_file"])

    def test_reflog_reads_only_the_tail_of_a_long_file(self):
        app = self.root / "app-long"
        g = make_repo(app, sha("a"), reflog_at=NOW)
        lines = ("%s %s x <x@example.invalid> 1 +0000\tolder\n" % (sha("2"), sha("3"))) * 2000
        (g / "logs" / "HEAD").write_text(lines + "%s %s x <x> %d +0000\tlast\n" % (sha("3"), sha("a"), stamp(NOW)))
        self.assertEqual(ah.folder_info(str(app))["git"]["last"]["at"], iso(NOW))

    def test_clean_workdir(self):
        self.assertIsNone(ah.clean_workdir(""))
        self.assertIsNone(ah.clean_workdir("/"))
        self.assertIsNone(ah.clean_workdir("~"))
        self.assertIsNone(ah.clean_workdir("relative/path"))
        self.assertEqual(ah.clean_workdir("-" + str(self.root)), os.path.normpath(str(self.root)))


class FolderSearchTests(unittest.TestCase):
    """D45: .git up to two folders above the start folder, never above an app folder; extra folders."""

    def setUp(self):
        self.tmp = support.TempDir()
        self.home = self.tmp.path / "home"
        self.roots = ((str(self.home), 2),)

    def tearDown(self):
        self.tmp.cleanup()

    def test_repo_one_folder_up(self):
        app = self.home / "max" / "app-six"
        make_repo(app, sha("a"))
        start = app / "pi-server"
        start.mkdir()
        info = ah.folder_info(str(start), roots=self.roots)
        self.assertEqual(info["git"]["commit"], sha("a"))
        self.assertEqual(info["repo"], str(app))

    def test_never_above_the_app_folder(self):
        make_repo(self.home / "max", sha("b"))              # a repo in the home folder itself is not an app's
        start = self.home / "max" / "app-seven" / "src"
        start.mkdir(parents=True)
        self.assertEqual(ah.candidates(str(start), self.roots), [str(start), str(start.parent)])
        self.assertIsNone(ah.folder_info(str(start), roots=self.roots)["git"])

    def test_outside_the_roots_only_the_start_folder(self):
        start = self.tmp.path / "elsewhere" / "x"
        start.mkdir(parents=True)
        self.assertEqual(ah.candidates(str(start), self.roots), [str(start)])

    def test_root_is_skipped(self):
        self.assertTrue(ah.excluded("/root"))
        self.assertTrue(ah.excluded("/root/x"))
        self.assertFalse(ah.excluded("/rootless"))

    def test_extra_folders_from_conf_and_databases(self):
        conf = "folder app-two /srv/app-two-repo\nhealth x off\n"
        dbs = json.dumps({"databases": [{"path": "/home/max/app-one/data/app-one.db"},
                                        {"path": "/home/max/old/x.db", "gone": True}, {"path": "relative.db"}]})
        self.assertEqual(ah.extra_folders(conf, dbs),
                         sorted([os.path.normpath("/home/max/app-one/data"), "/srv/app-two-repo"]))
        self.assertEqual(ah.extra_folders("", "not json"), [])

    def test_collect_reads_extra_folders_and_skips_root(self):
        def fake(argv, timeout):
            if "list-units" in argv:
                return 0, b"rescue.service loaded inactive dead x\napp-one.service loaded active running x\n", b""
            return 0, b"Id=rescue.service\nWorkingDirectory=/root\n\nId=app-one.service\nWorkingDirectory=/srv/app-one\n\n", b""

        read = []
        data = ah.collect(run.Runner(run.HELPER_ALLOWED, fake), folder_fn=lambda f: read.append(f) or {"git": None},
                          extra=["/srv/app-two-repo", "/root/secret"])
        self.assertEqual([u["unit"] for u in data["units"]], ["app-one.service"])
        self.assertEqual(list(data["folders"]), ["/srv/app-two-repo"])
        self.assertNotIn("/root", " ".join(read))


class HelperCommandTests(unittest.TestCase):
    def test_lists_services_then_asks_for_the_working_folder_only(self):
        calls = []

        def fake(argv, timeout):
            calls.append(argv)
            if "list-units" in argv:
                return 0, (b"app-one.service loaded active running App one\n"
                           b"app-two.service loaded inactive dead App two\n"
                           b"gone.service not-found inactive dead gone\n"), b""
            return 0, b"Id=app-one.service\nWorkingDirectory=/srv/app-one\n\nId=app-two.service\nWorkingDirectory=\n\n", b""

        folders = []
        data = ah.collect(run.Runner(run.HELPER_ALLOWED, fake), folder_fn=lambda f: folders.append(f) or {"git": None, "version_file": None})
        self.assertEqual([u["unit"] for u in data["units"]], ["app-one.service"])
        self.assertEqual(folders, [os.path.normpath("/srv/app-one")])
        show = calls[1]
        self.assertEqual(show[:3], ["/usr/bin/systemctl", "show", "--property=Id,WorkingDirectory"])
        self.assertEqual(show[3:], ["app-one.service", "app-two.service"])
        for argv in calls:
            self.assertNotIn("Environment", " ".join(argv))
            self.assertNotIn("ExecStart", " ".join(argv))

    def test_failure_is_reported(self):
        data = ah.collect(run.Runner(run.HELPER_ALLOWED, lambda a, t: (_ for _ in ()).throw(OSError("missing"))))
        self.assertIsNone(data["units"])
        self.assertTrue(data["errors"])

    def test_allow_lists(self):
        self.assertFalse(set(run.HELPER_ALLOWED) & set(run.ALLOWED))
        self.assertEqual(run.HELPER_ALLOWED["workdirs"].argv[2], "--property=Id,WorkingDirectory")
        self.assertIn("WorkingDirectory", run.SERVICE_PROPERTIES)
        pk = run.ALLOWED["packages"]
        self.assertEqual(pk.argv[0], "/usr/bin/dpkg-query")
        self.assertEqual(pk.max_extra, 0)
        with self.assertRaises(run.CommandNotAllowed):
            run.Runner().argv_for("packages", ["bash"])


class ConfAndGroupTests(unittest.TestCase):
    def test_conf_lines(self):
        conf, errors = ca.parse_conf("# comment\napp notes = notes-api notes-worker.service notes-sync.timer\n"
                                     "health notes /status\nhealth app-two off\nwhat is this\nhealth x http://other/\nfolder notes /srv/notes-repo\n")
        self.assertEqual(conf["apps"], {"notes": ["notes-api", "notes-worker", "notes-sync"]})
        self.assertEqual(conf["health"], {"notes": "/status", "app-two": None})
        self.assertEqual(conf["folder"], {"notes": "/srv/notes-repo"})
        self.assertEqual(errors, ["apps.conf line 5 not understood", "apps.conf line 6 not understood"])

    def test_app_key_strips_role_words(self):
        self.assertEqual(ca.app_key("app-four-db-server"), "app-four")
        self.assertEqual(ca.app_key("app-one"), "app-one")
        self.assertEqual(ca.app_key("api"), "api")
        self.assertEqual(ca.app_key("app-two_worker"), "app-two")

    def test_group_by_prefix_with_timers(self):
        timers = [{"timer": "app-one-backup.timer", "service": "app-one-backup.service"},
                  {"timer": "app-four-sync.timer", "service": "app-four-sync.service"},
                  {"timer": "apt-daily.timer", "service": "apt-daily.service"}]
        g = ca.group(["app-one", "app-two", "app-four-api", "app-four-collector", "app-one-extra"], timers, {"apps": {}})
        self.assertEqual(sorted(g), ["app-four", "app-one", "app-two"])
        self.assertEqual(sorted(g["app-four"]["services"]), ["app-four-api.service", "app-four-collector.service"])
        self.assertEqual(sorted(g["app-one"]["services"]), ["app-one-extra.service", "app-one.service"])
        self.assertEqual(g["app-one"]["timers"], ["app-one-backup.timer"])
        self.assertEqual(g["app-four"]["timers"], ["app-four-sync.timer"])

    def test_group_conf_rename_join_split(self):
        conf, _ = ca.parse_conf("app board = app-two app-three\napp four-collector = app-four-collector\n")
        g = ca.group(["app-two", "app-three", "app-four-api", "app-four-collector"], [], conf)
        self.assertEqual(sorted(g["board"]["services"]), ["app-three.service", "app-two.service"])
        self.assertEqual(g["four-collector"]["services"], ["app-four-collector.service"])
        self.assertEqual(g["app-four"]["services"], ["app-four-api.service"])
        self.assertNotIn("app-two", g)


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class HealthTests(unittest.TestCase):
    def check(self, answers, path=None, slow=0.0):
        clock = FakeClock()
        asked = []

        def get(port, p, timeout):
            asked.append(p)
            clock.t += slow
            a = answers.get(p, OSError("refused"))
            if isinstance(a, Exception):
                raise a
            return a

        return ca.check_health(8080, path, get=get, clock=clock, now=lambda: NOW), asked

    def test_first_path_answers(self):
        res, asked = self.check({"/api/health": 200}, slow=0.04)
        self.assertEqual((res["path"], res["status"], res["ms"], res["level"]), ("/api/health", 200, 40, "ok"))
        self.assertEqual(asked, ["/api/health"])

    def test_falls_through_404_to_root(self):
        res, asked = self.check({"/api/health": 404, "/health": 404, "/healthz": 404, "/": 302})
        self.assertEqual((res["path"], res["status"], res["level"]), ("/", 302, "ok"))
        self.assertEqual(asked, list(ca.HEALTH_PATHS))

    def test_all_404_is_a_warning_and_5xx_is_bad(self):
        self.assertEqual(self.check({p: 404 for p in ca.HEALTH_PATHS})[0]["level"], "warn")
        self.assertEqual(self.check({"/api/health": 503, "/health": 503, "/healthz": 503, "/": 503})[0]["level"], "bad")

    def test_slow_is_a_warning(self):
        res, _ = self.check({"/api/health": 200}, slow=2.4)
        self.assertEqual((res["ms"], res["level"]), (2400, "warn"))

    def test_no_answer_stops_at_once(self):
        res, asked = self.check({})
        self.assertEqual((res["status"], res["level"]), (None, "bad"))
        self.assertEqual(asked, ["/api/health"])

    def test_set_path_only(self):
        res, asked = self.check({"/status": 200, "/api/health": 200}, path="/status")
        self.assertEqual(asked, ["/status"])
        self.assertEqual(res["path"], "/status")

    def test_time_limit_covers_all_tries(self):
        res, asked = self.check({p: 404 for p in ca.HEALTH_PATHS}, slow=1.6)
        self.assertEqual(len(asked), 2)

    def test_health_port_only_local(self):
        self.assertEqual(ca.health_port([{"listens": [{"proto": "tcp", "scope": "tailnet", "port": 1}, {"proto": "tcp", "scope": "all", "port": 2}]}]), 2)
        self.assertIsNone(ca.health_port([{"listens": [{"proto": "tcp", "scope": "tailnet", "port": 1}, {"proto": "https", "scope": "public", "port": 443}]}]))


class RecordingHandler(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_GET(self):
        RecordingHandler.seen.append((self.command, self.path, self.headers.get("Content-Length")))
        if self.path == "/api/health":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:9/elsewhere")
            self.end_headers()
        else:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"x" * 10000)

    def log_message(self, *a):
        pass


class RealHttpTests(unittest.TestCase):
    def test_one_get_no_redirect_followed(self):
        RecordingHandler.seen = []
        srv = http.server.HTTPServer(("127.0.0.1", 0), RecordingHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            res = ca.check_health(srv.server_address[1], None, now=lambda: NOW)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(res["status"], 302)
        self.assertEqual(RecordingHandler.seen, [("GET", "/api/health", None)])
        self.assertNotIn("body", res)


SERVICES = {
    "units": [
        {"unit": "app-one.service", "name": "app-one", "own": True, "active": "active", "since": iso(NOW - timedelta(hours=1)), "restarts": 1,
         "listens": [{"proto": "tcp", "address": "127.0.0.1", "port": 8445, "scope": "localhost"},
                     {"proto": "https", "address": "", "port": 443, "scope": "public"}]},
        {"unit": "app-three.service", "name": "app-three", "own": True, "active": "active", "since": iso(NOW - timedelta(days=3)), "restarts": 0,
         "listens": [{"proto": "tcp", "address": "*", "port": 8443, "scope": "all"}]},
        {"unit": "app-five.service", "name": "app-five", "own": True, "active": "inactive", "since": None, "restarts": 0,
         "listens": []},
        {"unit": "ssh.service", "name": "ssh", "own": False, "active": "active", "since": iso(NOW - timedelta(days=9)), "restarts": 0,
         "listens": [{"proto": "tcp", "address": "*", "port": 22, "scope": "all"}]},
    ],
    "timers": [{"timer": "app-one-backup.timer", "service": "app-one-backup.service", "next_at": iso(NOW + timedelta(hours=3)),
                "last_at": iso(NOW - timedelta(hours=21)), "ok": True}],
}
DATABASES = {"databases": [{"name": "app-one.sqlite3", "app": "app-one", "size": 100, "wal_size": 10},
                           {"name": "other.db", "app": "other", "in_use_by": "app-five.service", "size": 5},
                           {"name": "old.db", "app": "app-one", "gone": True, "size": 1}]}


def host_exec(argv, timeout):
    if argv[0].endswith("dpkg-query"):
        return 1, b"openssh-server\t1:10.0p1-5+deb13u1\ntailscale\t1.90.4\n", b"dpkg-query: no packages found matching xrdp\n"
    out = ""
    for u in argv[3:]:
        if u == "ssh.service":
            out += "Id=ssh.service\nLoadState=loaded\nActiveState=active\nSubState=running\nNRestarts=0\nUnitFileState=enabled\n\n"
        elif u == "tailscaled.service":
            out += "Id=tailscaled.service\nLoadState=loaded\nActiveState=active\nSubState=running\nNRestarts=2\nUnitFileState=enabled\n\n"
        else:
            out += "Id=%s\nLoadState=not-found\nActiveState=inactive\n\n" % u
    return 0, out.encode(), b""


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()
        self.now = NOW
        conn = self.store.open()
        conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'services', ?)", (iso(NOW), json.dumps(SERVICES)))
        conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'databases', ?)", (iso(NOW), json.dumps(DATABASES)))
        conn.commit()
        conn.close()
        self.helper = {"written_at": iso(NOW), "units": [
            {"unit": "app-one.service", "workdir": "/srv/app-one",
             "git": {"commit": sha("a"), "branch": "main", "tags": ["v2.6.1"],
                     "last": {"old": sha("9"), "new": sha("a"), "at": iso(NOW - timedelta(hours=2))}}, "version_file": None},
            {"unit": "app-three.service", "workdir": "/srv/app-three",
             "git": {"commit": sha("c"), "branch": "main", "tags": [],
                     "last": {"old": sha("8"), "new": sha("c"), "at": iso(NOW - timedelta(days=2))}}, "version_file": None},
            {"unit": "app-five.service", "workdir": "/srv/app-five", "git": None,
             "version_file": {"text": "v1.4.0", "mtime": iso(NOW - timedelta(days=40))}},
        ], "errors": []}
        (self.tmp.path / "apps.json").write_text(json.dumps(self.helper))
        (self.tmp.path / "ports.json").write_text(json.dumps({"serve": [{"https_port": 443, "funnel": True}, {"https_port": 8446}]}))
        self.gets = []

    def tearDown(self):
        self.tmp.cleanup()

    def collector(self, conf: str | None = None, answer=200):
        if conf is not None:
            (self.tmp.path / "apps.conf").write_text(conf)

        def get(port, path, timeout):
            self.gets.append((port, path))
            return answer

        return ca.AppsCollector(self.store, run.Runner(run.ALLOWED, host_exec), own_units=("app-one", "app-three", "app-five"),
                                apps_file=self.tmp.path / "apps.json", conf_file=self.tmp.path / "apps.conf",
                                ports_file=self.tmp.path / "ports.json", http_get=get, now=lambda: self.now)

    def test_apps_versions_health_and_databases(self):
        self.collector().run_once()
        view = ca.apps_view(self.store, NOW)
        apps = {a["name"]: a for a in view["snapshot"]["apps"]}
        self.assertEqual(sorted(apps), ["app-five", "app-one", "app-three"])
        one = apps["app-one"]
        self.assertEqual(one["version"]["text"], "v2.6.1 · aaaaaaa")
        self.assertEqual(one["version"]["deployed_at"], iso(NOW - timedelta(hours=2)))
        self.assertEqual(one["timers"][0]["timer"], "app-one-backup.timer")
        self.assertEqual(one["databases"], [{"name": "app-one.sqlite3", "size": 110}])
        self.assertEqual(one["health"]["status"], 200)
        self.assertTrue(one["public"])
        self.assertEqual(apps["app-five"]["version"]["text"], "v1.4.0")
        self.assertEqual(apps["app-five"]["databases"], [{"name": "other.db", "size": 5}])
        self.assertIsNone(apps["app-five"]["health"])                       # not running: no check
        self.assertEqual(sorted(self.gets), [(8443, "/api/health"), (8445, "/api/health")])
        c = view["counts"]
        self.assertEqual((c["apps"], c["running"], c["public"]), (3, 2, 1))

    def test_deploys_and_not_restarted_since(self):
        self.collector().run_once()
        view = ca.apps_view(self.store, NOW)
        deploys = {d["app"]: d for d in view["snapshot"]["deploys"]}
        self.assertEqual(sorted(deploys), ["app-one", "app-three"])       # app-five's VERSION is older than 30 days
        self.assertTrue(deploys["app-one"]["restarted"] is True)            # deployed 2 h ago, started 1 h ago
        self.assertEqual(deploys["app-one"]["from"], "9999999")

    def test_not_restarted_since_is_flagged(self):
        self.collector().run_once()
        view = ca.apps_view(self.store, NOW)
        deploys = {d["app"]: d for d in view["snapshot"]["deploys"]}
        self.assertTrue(deploys["app-three"]["restarted"] is False)
        three = next(a for a in view["snapshot"]["apps"] if a["name"] == "app-three")
        self.assertIn("not restarted since the deploy", [p["text"] for p in three["problems"]])
        items = ca.attention(view)
        self.assertIn("app-three: not restarted since the deploy", [i["title"] for i in items])
        self.assertIn("app-five: not running", [i["title"] for i in items])

    def test_new_commit_adds_a_deploy_and_keeps_the_old_one(self):
        self.collector().run_once()
        self.helper["units"][1]["git"] = {"commit": sha("d"), "branch": "main", "tags": [],
                                          "last": {"old": sha("c"), "new": sha("d"), "at": iso(NOW - timedelta(minutes=5))}}
        (self.tmp.path / "apps.json").write_text(json.dumps(self.helper))
        self.collector().run_once()
        deploys = [d for d in ca.apps_view(self.store, NOW)["snapshot"]["deploys"] if d["app"] == "app-three"]
        self.assertEqual([d["to"] for d in deploys], ["ddddddd", "ccccccc"])
        self.assertEqual(deploys[0]["from"], "ccccccc")

    def test_version_file_change_is_a_deploy(self):
        self.collector().run_once()
        self.helper["units"][2]["version_file"] = {"text": "v1.5.0", "mtime": iso(NOW - timedelta(hours=1))}
        (self.tmp.path / "apps.json").write_text(json.dumps(self.helper))
        self.collector().run_once()
        d = [d for d in ca.apps_view(self.store, NOW)["snapshot"]["deploys"] if d["app"] == "app-five"]
        self.assertEqual((d[0]["from"], d[0]["to"], d[0]["at"]), ("v1.4.0", "v1.5.0", iso(NOW - timedelta(hours=1))))

    def test_version_from_database_folder_and_conf_folder(self):
        # app-one: no start folder data; its database's folder has git. app-three: a folder line in apps.conf.
        self.helper["units"] = [u for u in self.helper["units"] if u["unit"] == "app-five.service"]
        dbdir = os.path.normpath("/home/max/app-one")
        self.helper["folders"] = {
            dbdir: {"git": {"commit": sha("e"), "branch": "main", "tags": [], "last": None}, "repo": dbdir},
            "/home/max/app-three-repo": {"git": {"commit": sha("f"), "branch": "main", "tags": ["v3"], "last": None},
                                         "repo": "/home/max/app-three-repo"},
        }
        (self.tmp.path / "apps.json").write_text(json.dumps(self.helper))
        conn = self.store.open()
        dbs = {"databases": [{"name": "app-one.db", "app": "app-one", "path": "/home/max/app-one/app-one.db", "size": 1}]}
        conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'databases', ?)", (iso(NOW), json.dumps(dbs)))
        conn.commit()
        conn.close()
        self.collector(conf="folder app-three /home/max/app-three-repo\n").run_once()
        apps = {a["name"]: a for a in ca.apps_view(self.store, NOW)["snapshot"]["apps"]}
        self.assertEqual((apps["app-one"]["version"]["text"], apps["app-one"]["version"]["found_by"]), ("eeeeeee", "database folder"))
        self.assertEqual((apps["app-three"]["version"]["text"], apps["app-three"]["version"]["found_by"]), ("v3 · fffffff", "apps.conf"))
        self.assertEqual(apps["app-three"]["version"]["repo"], "/home/max/app-three-repo")
        self.assertEqual(apps["app-five"]["version"]["found_by"], "start folder")

    def test_bad_health_and_conf(self):
        self.collector(conf="health app-three off\nnonsense here\n", answer=503).run_once()
        view = ca.apps_view(self.store, NOW)
        apps = {a["name"]: a for a in view["snapshot"]["apps"]}
        self.assertIsNone(apps["app-three"]["health"])
        self.assertTrue(apps["app-three"]["health_off"])
        self.assertEqual(apps["app-one"]["health"]["level"], "bad")
        self.assertEqual(view["snapshot"]["conf_errors"], ["apps.conf line 2 not understood"])
        self.assertEqual(view["counts"]["health_bad"], 1)

    def test_host_services_only_installed(self):
        self.collector().run_once()
        host = {x["name"]: x for x in ca.apps_view(self.store, NOW)["snapshot"]["host"]}
        self.assertEqual(sorted(host), ["ssh", "tailscaled"])
        self.assertEqual(host["ssh"]["version"], "10.0p1")
        self.assertEqual(host["ssh"]["listens"][0]["port"], 22)
        self.assertEqual(host["tailscaled"]["version"], "1.90.4")
        self.assertEqual(host["tailscaled"]["note"], "2 serve entries · 1 on funnel")
        self.assertEqual(host["tailscaled"]["used_by"], ["app-one"])

    def test_missing_helper_file(self):
        (self.tmp.path / "apps.json").unlink()
        self.collector().run_once()
        view = ca.apps_view(self.store, NOW)
        self.assertFalse(view["snapshot"]["helper"]["ok"])
        self.assertIsNone(next(a for a in view["snapshot"]["apps"] if a["name"] == "app-one")["version"]["text"])

    def test_snapshot_is_masked(self):
        self.helper["units"][0]["workdir"] = "/srv/app-one/password=hunter2"
        (self.tmp.path / "apps.json").write_text(json.dumps(self.helper))
        self.collector().run_once()
        conn = self.store.open()
        raw = conn.execute("SELECT json FROM snapshot WHERE kind = 'apps'").fetchone()[0]
        conn.close()
        self.assertNotIn("hunter2", raw)

    def test_due_after_new_helper_file(self):
        col = self.collector()
        self.assertTrue(col.tick())
        self.assertFalse(col.due())
        os.utime(self.tmp.path / "apps.json", (1, 1))
        self.assertTrue(col.due())


class StateTests(unittest.TestCase):
    def test_state_of(self):
        s = lambda *a: {"services": [{"active": x} for x in a]}
        self.assertEqual(ca.state_of(s("active", "active")), "running")
        self.assertEqual(ca.state_of(s("active", "inactive")), "partial")
        self.assertEqual(ca.state_of(s("failed")), "failed")
        self.assertEqual(ca.state_of(s("inactive")), "stopped")
        self.assertEqual(ca.state_of(s()), "timers")

    def test_short_version(self):
        self.assertEqual(ca.short_version("1:10.0p1-5+deb13u1"), "10.0p1")
        self.assertEqual(ca.short_version("2026.11.0"), "2026.11.0")
        self.assertIsNone(ca.short_version(None))


class InstallScriptTests(unittest.TestCase):
    def test_every_unit_file_in_the_install_loop_exists(self):
        import re
        text = (support.ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
        m = re.search(r"^for f in (.*?); do$", text, re.S | re.M)
        names = m.group(1).replace(chr(92) + chr(10), " ").split()
        self.assertIn("smartdevops-apps.path", names)
        for n in names:
            self.assertRegex(n, r"^smartdevops[a-z-]*[.](service|timer|path)$")
            self.assertTrue((support.ROOT / "deploy" / n).is_file(), n)


class ConfigTests(unittest.TestCase):
    def test_paths(self):
        cfg = config.load({"SDO_APPS_FILE": "/x/apps.json", "SDO_APPS_CONF": "/x/apps.conf"})
        self.assertEqual(cfg.apps_file, Path("/x/apps.json"))
        self.assertEqual(cfg.apps_conf, Path("/x/apps.conf"))
        self.assertEqual(config.load({}).apps_file, Path("/var/lib/smartdevops-apps/apps.json"))


class ApiTests(unittest.TestCase):
    def setUp(self):
        from smartdevops.__main__ import build_app
        self.tmp = support.TempDir()
        cfg = config.load({"SDO_DATA_DIR": str(self.tmp.path), "SDO_WEB_DIR": str(support.ROOT / "web"),
                           "SDO_PORTS_FILE": str(self.tmp.path / "none.json"), "SDO_DBS_FILE": str(self.tmp.path / "none-dbs.json")})
        store = Store(cfg.db_path)
        store.setup()
        conn = store.open()
        conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'services', ?)", (iso(NOW), json.dumps(SERVICES)))
        conn.commit()
        conn.close()
        from smartdevops.collect_services import ServicesCollector
        quiet = run.Runner(run.ALLOWED, lambda argv, timeout: (0, b"", b""))
        svc = ServicesCollector(store, quiet, ports_file=self.tmp.path / "none.json", ports_request=cfg.ports_request)
        apps = ca.AppsCollector(store, run.Runner(run.ALLOWED, host_exec), own_units=("app-one",),
                                apps_file=self.tmp.path / "none-apps.json", conf_file=self.tmp.path / "none.conf",
                                ports_file=self.tmp.path / "none.json", http_get=lambda p, path, t: 200)
        apps.run_once()
        self.app = build_app(cfg, services=svc, apps=apps)
        self.app.auth.set_password("correct horse battery", iterations=1000)
        self.live = support.LiveServer(self.app)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_needs_sign_in_then_returns_apps(self):
        r, _ = self.live.request("GET", "/api/apps")
        self.assertEqual(r.status, 401)
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        cookie = r.getheader("Set-Cookie").split(";", 1)[0]
        r, raw = self.live.request("GET", "/api/apps", cookie=cookie)
        self.assertEqual(r.status, 200)
        data = json.loads(raw)
        self.assertEqual([a["name"] for a in data["snapshot"]["apps"]], ["app-one"])
        r, raw = self.live.request("GET", "/api/overview", cookie=cookie)
        self.assertEqual(json.loads(raw)["apps"]["counts"]["apps"], 1)


if __name__ == "__main__":
    unittest.main()

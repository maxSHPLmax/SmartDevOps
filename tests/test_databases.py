"""S3: databases helper (read-only metadata of SQLite files), collector, /api/databases. Synthetic data only."""
import support  # noqa: F401
import hashlib
import json
import os
import sqlite3
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from smartdevops import collect_databases as cd
from smartdevops import config, db_helper as dh, mask
from smartdevops.store import Store, iso

ISOLATED = {"roots": (), "proc": Path("/nonexistent-proc"), "backup_root": None, "unit_dirs": ()}

NOW = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)
SECRET_ROW = "row-value-that-must-never-leave-the-file-7f3a"


def make_app_db(path: Path, wal: bool) -> sqlite3.Connection:
    """A small app database with a version table, a view, indexes, a foreign key and a secret row."""
    c = sqlite3.connect(path)
    if wal:
        c.execute("PRAGMA journal_mode = wal")
    c.executescript("""
        CREATE TABLE devices (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
        CREATE TABLE readings (
            id INTEGER PRIMARY KEY,
            device_id INTEGER NOT NULL REFERENCES devices(id),
            taken_at TEXT NOT NULL,
            value REAL,
            source TEXT NOT NULL DEFAULT 'bus'
        );
        CREATE INDEX idx_readings_time ON readings (taken_at);
        CREATE UNIQUE INDEX idx_readings_dev ON readings (device_id, taken_at);
        CREATE TABLE settings (name TEXT PRIMARY KEY, api_token TEXT);
        CREATE TABLE schema_version (version INTEGER NOT NULL);
        CREATE VIEW v_last AS SELECT device_id, MAX(taken_at) AS last FROM readings GROUP BY device_id;
        PRAGMA user_version = 3;
    """)
    c.execute("INSERT INTO devices (name) VALUES ('dev-a'), ('dev-b')")
    c.executemany("INSERT INTO readings (device_id, taken_at, value) VALUES (?, ?, ?)",
                  [(1 + i % 2, "2026-12-0%dT00:00:%02dZ" % (1 + i // 60, i % 60), i * 0.5) for i in range(120)])
    c.execute("INSERT INTO settings VALUES ('api', ?)", (SECRET_ROW,))
    c.executemany("INSERT INTO schema_version VALUES (?)", [(1,), (2,), (12,)])
    c.commit()
    return c


def digest(path: Path) -> tuple[str, int]:
    return hashlib.sha256(path.read_bytes()).hexdigest(), os.stat(path).st_mtime_ns


class ConfTests(unittest.TestCase):
    def test_lines_ignore_comments_and_errors(self):
        dbs, ignored, errors = dh.parse_conf(
            "# comment\n\n"
            "notes  notes-api  /srv/notes/notes.db  /mnt/backup/notes/\n"
            'metrics metrics "/srv/my app/m.sqlite3" -\n'
            "ignore /srv/notes/old.db\n"
            "broken only-two\n"
            "rel app relative/path.db -\n"
            "quote app '/unclosed -\n")
        self.assertEqual([d["name"] for d in dbs], ["notes", "metrics"])
        self.assertEqual(dbs[0]["backup"], os.path.normpath("/mnt/backup/notes"))
        self.assertIsNone(dbs[1]["backup"])
        self.assertEqual(dbs[1]["path"], os.path.normpath("/srv/my app/m.sqlite3"))
        self.assertEqual(ignored, {os.path.normpath("/srv/notes/old.db")})
        self.assertEqual(len(errors), 3)
        self.assertTrue(all(e.startswith("line ") for e in errors))


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.dir = self.tmp.path / "srv"
        self.dir.mkdir()
        self.writers = []

    def tearDown(self):
        for c in self.writers:
            c.close()
        self.tmp.cleanup()

    def db(self, name="app.db", wal=False, keep_open=None):
        path = self.dir / name
        c = make_app_db(path, wal)
        if keep_open if keep_open is not None else wal:
            self.writers.append(c)      # a running app keeps its connection (and so the -wal and -shm files)
        else:
            c.close()
        return path

    def entry(self, path, backup=None):
        return {"name": path.stem, "app": "app-one", "path": str(path), "backup": backup}

    def check_structure(self, r):
        self.assertTrue(r["exists"])
        self.assertIsNone(r["error"])
        self.assertEqual(r["integrity"], "ok")
        self.assertEqual(r["user_version"], 3)
        self.assertEqual(r["schema_version"], {"table": "schema_version", "value": "12"})
        t = {x["name"]: x for x in r["tables"]}
        self.assertEqual(set(t), {"devices", "readings", "settings", "schema_version", "v_last"})
        self.assertEqual(t["v_last"]["type"], "view")
        self.assertIsNone(t["v_last"]["rows"])
        rd = t["readings"]
        self.assertEqual(rd["rows"], 120)
        self.assertEqual([c["name"] for c in rd["columns"]], ["id", "device_id", "taken_at", "value", "source"])
        self.assertEqual(rd["columns"][0]["pk"], 1)
        self.assertTrue(rd["columns"][1]["notnull"])
        self.assertEqual(rd["columns"][4]["default"], "'bus'")
        self.assertEqual(rd["fks"], [{"from": "device_id", "table": "devices", "to": "id"}])
        idx = {i["name"]: i for i in rd["indexes"]}
        self.assertEqual(idx["idx_readings_dev"], {"name": "idx_readings_dev", "unique": True, "columns": ["device_id", "taken_at"], "auto": False})
        self.assertFalse(idx["idx_readings_time"]["unique"])
        self.assertTrue(any(i["auto"] for i in t["devices"]["indexes"]))      # UNIQUE(name)
        self.assertIn("CREATE TABLE readings", rd["sql"])

    def test_rollback_journal_database(self):
        path = self.db()
        before = digest(path)
        r = dh.inspect(self.entry(path))
        self.check_structure(r)
        self.assertEqual(r["journal_mode"], "delete")
        self.assertEqual(r["wal_size"], 0)
        self.assertEqual(digest(path), before)
        self.assertEqual(sorted(os.listdir(self.dir)), ["app.db"])

    def test_wal_database_of_a_running_app(self):
        path = self.db("live.sqlite3", wal=True)
        before = digest(path)
        files = sorted(os.listdir(self.dir))
        r = dh.inspect(self.entry(path))
        self.check_structure(r)
        self.assertEqual(r["journal_mode"], "wal")
        self.assertGreater(r["wal_size"], 0)
        self.assertEqual(digest(path), before)
        self.assertEqual(sorted(os.listdir(self.dir)), files)

    def test_wal_database_without_side_files_is_read_immutable(self):
        """D38: an app that opens its file per request leaves no -wal/-shm; read it in immutable mode."""
        path = self.db("idle.db", wal=True, keep_open=False)
        before = digest(path)
        r = dh.inspect(self.entry(path))
        self.check_structure(r)
        self.assertEqual(r["read_mode"], "immutable")
        self.assertEqual(digest(path), before)
        self.assertEqual(sorted(os.listdir(self.dir)), ["idle.db"])        # no -wal or -shm was created

    def test_immutable_read_thrown_away_when_the_file_changes(self):
        path = self.db("busy.db", wal=True, keep_open=False)
        from unittest import mock
        prints = iter([(1, 1), (2, 2)])
        with mock.patch.object(dh, "fingerprint", lambda p: next(prints)):
            r = dh.inspect(self.entry(path))
        self.assertEqual(r["error"], "changed while reading; next try in an hour")
        self.assertEqual((r["tables"], r["integrity"]), ([], None))
        self.assertEqual(cd.problems(r, NOW), [])

    def test_live_wal_database_is_not_read_immutable(self):
        path = self.db("live2.db", wal=True)
        self.assertEqual(dh.inspect(self.entry(path))["read_mode"], "read-only")

    def test_rows_are_never_read(self):
        path = self.db()
        conf = "app app-one %s -\n" % path.as_posix()
        out = json.dumps(dh.collect(conf, now=NOW, **ISOLATED))
        self.assertNotIn(SECRET_ROW, out)
        self.assertNotIn("dev-a", out)

    def test_connection_is_read_only(self):
        path = self.db()
        conn = dh.open_ro(str(path))
        try:
            with self.assertRaises(sqlite3.Error):
                conn.execute("CREATE TABLE x (y)")
        finally:
            conn.close()
        conn = dh.open_ro(str(path), immutable=True)
        try:
            with self.assertRaises(sqlite3.Error):
                conn.execute("CREATE TABLE x (y)")
        finally:
            conn.close()

    def test_missing_file_and_not_a_database(self):
        r = dh.inspect(self.entry(self.dir / "gone.db"))
        self.assertFalse(r["exists"])
        self.assertEqual(r["error"], "missing")
        junk = self.dir / "junk.db"
        junk.write_bytes(b"this is not sqlite" * 100)
        r = dh.inspect(self.entry(junk))
        self.assertTrue(r["error"])

    def test_time_limits(self):
        path = self.db()
        from unittest import mock
        with mock.patch.object(dh, "PROGRESS_STEPS", 1):
            r = dh.inspect(self.entry(path), count_seconds=-1, check_seconds=-1)
        t = {x["name"]: x for x in r["tables"]}
        self.assertEqual(t["readings"]["rows_note"], "too slow")
        self.assertIsNone(t["readings"]["rows"])
        self.assertEqual(r["integrity"], "too slow")

    def test_backup_state(self):
        bdir = self.tmp.path / "backup"
        bdir.mkdir()
        self.assertEqual(dh.backup_state(str(bdir))["count"], 0)
        for i, name in enumerate(["app-1.db", "app-2.db", "app-3.db"]):
            p = bdir / name
            p.write_bytes(b"x" * (10 + i))
            t = time.time() - 3600 * (3 - i)
            os.utime(p, (t, t))
        (bdir / "sub").mkdir()
        b = dh.backup_state(str(bdir))
        self.assertEqual(b["count"], 3)
        self.assertEqual(b["latest"]["name"], "app-3.db")
        self.assertEqual(b["latest"]["size"], 12)
        self.assertIsNotNone(dh.backup_state(str(self.tmp.path / "none"))["error"])
        self.assertIsNone(dh.backup_state(None))

    def test_collect_masks_and_main_writes_file(self):
        path = self.db()
        conf = self.tmp.path / "databases.conf"
        conf.write_text("app app-one %s -\nbad line\n" % path.as_posix(), encoding="utf-8")
        out_dir = self.tmp.path / "out"
        env = {"SDO_DBS_DIR": str(out_dir), "SDO_DBS_CONF": str(conf), "SDO_DBS_ROOTS": str(self.tmp.path / "nothing"),
               "SDO_DBS_PROC": str(self.tmp.path / "noproc"), "SDO_DBS_BACKUP_ROOT": ""}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            self.assertEqual(dh.main(), 0)
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        raw = (out_dir / "dbs.json").read_text(encoding="utf-8")
        data = json.loads(raw)
        self.assertEqual(len(data["databases"]), 1)
        self.assertEqual(len(data["errors"]), 1)
        self.assertEqual(mask.find_unmasked(raw), [])
        self.assertNotIn(SECRET_ROW, raw)

    def test_schema_text_is_masked(self):
        path = self.dir / "s.db"
        c = sqlite3.connect(path)
        c.execute("CREATE TABLE t (a TEXT DEFAULT 'API_TOKEN=abcdef123456')")
        c.commit()
        c.close()
        raw = json.dumps(dh.collect("s app %s -\n" % path.as_posix(), now=NOW, **ISOLATED))
        self.assertNotIn("abcdef123456", raw)
        self.assertEqual(mask.find_unmasked(raw), [])


def helper_file(path: Path, databases, written=NOW, copies=()):
    path.write_text(json.dumps({"written_at": iso(written), "databases": databases,
                                "copies": list(copies), "errors": []}), encoding="utf-8")


def db_entry(name="app", tables=None, size=1000, backup=None, **kw):
    d = {"name": name, "app": "app-one", "path": "/srv/%s.db" % name, "backup": None, "exists": True, "error": None,
         "size": size, "wal_size": 0, "mtime": iso(NOW), "page_size": 4096, "page_count": 1, "journal_mode": "wal",
         "encoding": "UTF-8", "user_version": 0, "schema_version": None, "integrity": "ok",
         "tables": tables if tables is not None else [table("t", ["a"])], "backup_state": None}
    d.pop("backup_state")
    d["backup"] = backup
    d.update(kw)
    return d


def table(name, cols, types=None):
    return {"name": name, "type": "table", "sql": "", "rows": 1, "rows_note": None, "indexes": [], "fks": [],
            "columns": [{"name": c, "type": (types or {}).get(c, "TEXT"), "notnull": False, "default": None, "pk": 0} for c in cols]}


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()
        self.file = self.tmp.path / "dbs.json"
        self.clock = [NOW]
        self.col = cd.DatabasesCollector(self.store, dbs_file=self.file, now=lambda: self.clock[0], monotonic=lambda: 1000.0)

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_file(self):
        snap = self.col.run_once()
        self.assertFalse(snap["helper"]["ok"])
        self.assertEqual(snap["databases"], [])
        self.assertEqual(cd.databases_view(self.store, NOW)["counts"]["databases"], 0)

    def test_structure_change_marked_and_kept(self):
        helper_file(self.file, [db_entry(tables=[table("t", ["a", "b"]), table("u", ["x"])])])
        self.col.run_once()
        snap = self.col.run_once()
        self.assertFalse(any("changed_at" in t for t in snap["databases"][0]["tables"]))
        # one hour later: column c added to t, column b changes type, table v is new
        self.clock[0] = NOW + timedelta(hours=1)
        helper_file(self.file, [db_entry(tables=[table("t", ["a", "b", "c"], {"b": "INTEGER"}), table("u", ["x"]), table("v", ["y"])])])
        snap = self.col.run_once()
        t = {x["name"]: x for x in snap["databases"][0]["tables"]}
        self.assertEqual(t["t"]["changed_at"], iso(NOW + timedelta(hours=1)))
        self.assertEqual([c["name"] for c in t["t"]["columns"] if c.get("changed")], ["b", "c"])
        self.assertIn("changed_at", t["v"])
        self.assertNotIn("changed_at", t["u"])
        # a day later, no change: the mark stays
        self.clock[0] = NOW + timedelta(days=1)
        snap = self.col.run_once()
        t = {x["name"]: x for x in snap["databases"][0]["tables"]}
        self.assertEqual(t["t"]["changed_at"], iso(NOW + timedelta(hours=1)))
        self.assertEqual([c["name"] for c in t["t"]["columns"] if c.get("changed")], ["b", "c"])
        # 31 days later: the mark is gone
        self.clock[0] = NOW + timedelta(days=31, hours=2)
        snap = self.col.run_once()
        t = {x["name"]: x for x in snap["databases"][0]["tables"]}
        self.assertNotIn("changed_at", t["t"])
        self.assertFalse(any(c.get("changed") for c in t["t"]["columns"]))

    def test_dropped_column_marks_table(self):
        helper_file(self.file, [db_entry(tables=[table("t", ["a", "b"])])])
        self.col.run_once()
        helper_file(self.file, [db_entry(tables=[table("t", ["a"])])])
        snap = self.col.run_once()
        self.assertIn("changed_at", snap["databases"][0]["tables"][0])

    def test_growth_problems_and_attention(self):
        old_backup = {"folder": "/mnt/b/app", "error": None, "count": 3,
                      "latest": {"name": "app-1.db", "size": 10, "mtime": iso(NOW - timedelta(hours=30))}}
        helper_file(self.file, [db_entry(size=1000, backup=old_backup), db_entry("gone", exists=False, error="missing"),
                                db_entry("broken", integrity="*** in database main ***")])
        self.clock[0] = NOW - timedelta(days=2)
        self.col.run_once()
        helper_file(self.file, [db_entry(size=5000, backup=old_backup), db_entry("gone", exists=False, error="missing"),
                                db_entry("broken", integrity="*** in database main ***")], copies=[{"path": "/srv/x.db", "size": 1, "mtime": iso(NOW), "kind": "old copy", "belongs_to": None}])
        self.clock[0] = NOW
        self.col.run_once()
        v = cd.databases_view(self.store, NOW)
        d = {x["name"]: x for x in v["snapshot"]["databases"]}
        self.assertEqual(d["app"]["growth_7d"], 4000)
        self.assertEqual(d["app"]["problems"], ["last backup 30 h ago"])
        self.assertEqual(d["gone"]["problems"], ["file missing"])
        self.assertTrue(d["broken"]["problems"][0].startswith("integrity"))
        c = v["counts"]
        self.assertEqual((c["databases"], c["problems"], c["with_backup"], c["backup_old"], c["copies"], c["integrity_ok"]),
                         (3, 3, 1, 1, 1, 2))
        items = cd.attention(v)
        self.assertEqual({i["level"] for i in items if i["title"].startswith("app:")}, {"warn"})
        self.assertEqual({i["level"] for i in items if not i["title"].startswith("app:")}, {"bad"})
        self.assertEqual({i["area"] for i in items}, {"Databases"})

    def test_backup_folder_without_copies(self):
        helper_file(self.file, [db_entry(backup={"folder": "/mnt/b", "error": None, "count": 0, "latest": None})])
        self.col.run_once()
        self.assertEqual(cd.databases_view(self.store, NOW)["snapshot"]["databases"][0]["problems"], ["no backup copy found"])

    def test_only_latest_snapshot_kept_and_masked(self):
        helper_file(self.file, [db_entry(tables=[table("t", ["a"])], path="/srv/app.db?API_TOKEN=abcdef123456")])
        self.col.run_once()
        self.col.run_once()
        conn = self.store.open()
        try:
            rows = conn.execute("SELECT json FROM snapshot WHERE kind = 'databases'").fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        self.assertNotIn("abcdef123456", rows[0][0])

    def test_due_when_file_changes_or_hour_passes(self):
        mono = [1000.0]
        col = cd.DatabasesCollector(self.store, dbs_file=self.file, now=lambda: NOW, monotonic=lambda: mono[0])
        self.assertTrue(col.tick())             # first run
        self.assertFalse(col.tick())            # nothing new
        helper_file(self.file, [db_entry()])
        self.assertTrue(col.tick())             # the helper wrote a file
        self.assertFalse(col.tick())
        mono[0] += cd.INTERVAL_SECONDS
        self.assertTrue(col.tick())             # an hour passed

    def test_refresh_rate_limited(self):
        mono = [1000.0]
        col = cd.DatabasesCollector(self.store, dbs_file=self.file, now=lambda: NOW, monotonic=lambda: mono[0])
        self.assertTrue(col.refresh())
        self.assertFalse(col.refresh())
        mono[0] += cd.REFRESH_MIN_SECONDS
        self.assertTrue(col.refresh())

    def test_empty_view(self):
        self.assertEqual(cd.databases_view(self.store, NOW), {"snapshot": None})
        self.assertEqual(cd.attention({"snapshot": None}), [])


class DiscoveryTests(unittest.TestCase):
    """S3b (D36): a synthetic tree stands in for /var/lib, /srv, /opt and /home; a fake /proc for open files."""

    def setUp(self):
        self.tmp = support.TempDir()
        t = self.tmp.path
        self.lib, self.srv, self.home = t / "var" / "lib", t / "srv", t / "home"
        self.units, self.proc, self.backup = t / "units", t / "proc", t / "backup"
        for d in (self.lib, self.srv, self.home, self.units, self.proc, self.backup):
            d.mkdir(parents=True)
        self.writers = []

        def db(path, wal=False, keep=False):
            path.parent.mkdir(parents=True, exist_ok=True)
            c = make_app_db(path, wal)
            self.writers.append(c) if keep else c.close()
            return path

        self.app_one = db(self.lib / "app-one" / "app-one.sqlite3", wal=True, keep=True)
        self.app_two = db(self.srv / "app-two" / "data" / "app-two.db")
        self.pre = db(self.lib / "app-one" / "pre-update-20261201T062942Z.sqlite3")
        self.copy = db(self.home / "user-a" / "app-two.backup.db")
        self.home_db = db(self.home / "user-a" / "tool" / "tool.db")
        self.staging = db(self.home / "user-a" / "staging" / "app-two.db")
        self.gone = db(self.lib / "app-gone" / "app-gone.db")
        (self.lib / "app-one" / "empty.db").write_bytes(b"")
        (self.srv / "app-two" / "notes.db").write_bytes(b"not a database at all" * 100)
        db(self.home / "user-a" / ".config" / "browser" / "history.db")
        db(self.srv / "app-two" / "cache" / "cache.db")
        db(self.lib / "dpkg" / "status.db")
        db(self.srv / "a" / "b" / "c" / "d" / "e" / "deep.db")
        db(self.home / "user-a" / "app-one-data-before-v2" / "app-one.sqlite3")
        db(self.lib / "app-two" / "app-two-state.db")
        (self.units / "app-one.service").write_text("[Unit]")
        (self.units / "app-two.service").write_text("[Unit]")
        # app-one.service holds its database open (pid 101); pid 102 has a socket only
        self.links = {}
        for pid, unit, targets in ((101, "app-one.service", [self.app_one]), (102, "sys-daemon.service", [])):
            (self.proc / str(pid) / "fd").mkdir(parents=True)
            (self.proc / str(pid) / "cgroup").write_text("0::/system.slice/%s\n" % unit)
            for n, target in enumerate(targets + ["socket:[123]"]):
                fd = self.proc / str(pid) / "fd" / str(n)
                fd.write_text("")
                self.links[str(fd)] = str(target)
        for i, name in enumerate(["app-one-20261201.sqlite3", "app-one-20261202.sqlite3"]):
            p = self.backup / "app-one" / name
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b"x" * 100)
            ts = (NOW - timedelta(hours=30 - 24 * i)).timestamp()
            os.utime(p, (ts, ts))

    def tearDown(self):
        for c in self.writers:
            c.close()
        self.tmp.cleanup()

    def collect(self, conf="", **kw):
        args = dict(now=NOW, roots=(str(self.lib), str(self.srv), str(self.home)), proc=self.proc,
                    unit_dirs=(str(self.units),), backup_root=str(self.backup), skip_paths=(str(self.lib / "dpkg"),),
                    readlink=lambda p: self.links[str(p)])
        args.update(kw)
        return dh.collect(conf, **args)

    def test_finds_databases_by_itself(self):
        data = self.collect()
        dbs = {d["name"]: d for d in data["databases"]}
        self.assertEqual(set(dbs), {"app-one.sqlite3", "data/app-two.db", "staging/app-two.db", "tool.db", "app-two-state.db"})
        one = dbs["app-one.sqlite3"]
        self.assertEqual((one["in_use_by"], one["app"], one["found"]), ("app-one.service", "app-one", "auto"))
        self.assertEqual(one["integrity"], "ok")
        self.assertIsNone(dbs["tool.db"]["in_use_by"])
        self.assertEqual(dbs["tool.db"]["app"], "tool")
        self.assertEqual(dbs["data/app-two.db"]["app"], "app-two")
        self.assertEqual(one["app_from"], "open file")
        self.assertEqual(dbs["app-two-state.db"]["app_from"], "folder")     # opened per request: app by its folder
        self.assertIsNone(dbs["tool.db"]["app_from"])

    def test_copies_leftovers_and_skipped(self):
        data = self.collect()
        rest = {Path(r["path"]).name: (r["kind"], r["belongs_to"]) for r in data["copies"]}
        self.assertEqual(rest, {
            "pre-update-20261201T062942Z.sqlite3": ("copy before an update", "app-one.sqlite3"),
            "empty.db": ("empty file", None),
            "app-two.backup.db": ("old copy", None),
            "app-gone.db": ("leftover of a removed app", None),
            "app-one.sqlite3": ("old copy", None),
        })
        out = json.dumps(data)
        for skipped in ("history.db", "cache.db", "status.db", "deep.db", "notes.db"):
            self.assertNotIn(skipped, out)

    def test_nothing_changes_and_no_rows_leave(self):
        before = {p: digest(p) for p in (self.app_two, self.pre, self.copy, self.gone)}
        listing = sorted(os.listdir(self.lib / "app-one"))
        out = json.dumps(self.collect())
        self.assertEqual({p: digest(p) for p in before}, before)
        self.assertEqual(sorted(os.listdir(self.lib / "app-one")), listing)
        self.assertNotIn(SECRET_ROW, out)

    def test_backups_found_by_name(self):
        dbs = {d["name"]: d for d in self.collect()["databases"]}
        b = dbs["app-one.sqlite3"]["backup"]
        self.assertTrue(b["by_name"])
        self.assertEqual((b["count"], b["latest"]["name"]), (2, "app-one-20261202.sqlite3"))
        self.assertEqual(dbs["tool.db"]["backup"]["count"], 0)
        self.assertEqual(cd.problems(dbs["tool.db"], NOW), [])          # no copy found by name: no alarm

    def test_overrides_and_ignore(self):
        conf = "main app-two-api %s %s\nignore %s\n" % (self.app_two.as_posix(), (self.backup / "app-one").as_posix(),
                                                          self.home_db.as_posix())
        dbs = {d["name"]: d for d in self.collect(conf)["databases"]}
        self.assertIn("main", dbs)
        self.assertEqual((dbs["main"]["app"], dbs["main"]["found"]), ("app-two-api", "listed"))
        self.assertFalse(dbs["main"]["backup"].get("by_name"))
        self.assertNotIn("tool.db", dbs)

    def test_limits(self):
        data = self.collect(max_depth=1)
        self.assertEqual(data["databases"], [])
        data = self.collect(max_files=2)
        self.assertEqual(data["search"]["stopped"], "file limit")
        self.assertLessEqual(len(data["databases"]) + len(data["copies"]), 2)
        clock = iter(range(0, 1000, 100))
        found, info = dh.walk((str(self.lib),), clock=lambda: next(clock), seconds=150)
        self.assertEqual(info["stopped"], "time limit")

    @unittest.skipUnless(hasattr(os, "symlink") and os.name != "nt", "symlinks")
    def test_symlink_loop_is_not_followed(self):
        os.symlink(self.srv, self.srv / "app-two" / "loop")
        found, info = dh.walk((str(self.srv),))
        self.assertIsNone(info["stopped"])
        self.assertEqual(len([f for f in found if f["path"].endswith("app-two.db")]), 1)

    def test_new_and_gone(self):
        store = Store(self.tmp.path / "s.sqlite3")
        store.setup()
        f = self.tmp.path / "dbs.json"
        clock = [NOW]
        col = cd.DatabasesCollector(store, dbs_file=f, now=lambda: clock[0], monotonic=lambda: 1.0)
        helper_file(f, [db_entry("a")])
        col.run_once()                                   # first run: nothing is "new"
        self.assertEqual(cd.databases_view(store, NOW)["counts"]["new"], 0)
        conn = store.open()                              # a snapshot from before the marks version (upgrade)
        conn.execute("UPDATE snapshot SET json = replace(json, '\"marks\":2', '\"marks\":1') WHERE kind = 'databases'")
        conn.commit()
        conn.close()
        helper_file(f, [db_entry("a"), db_entry("z")])
        col.run_once()                                   # z appeared, but the previous snapshot is too old to count
        self.assertEqual(cd.databases_view(store, NOW)["counts"]["new"], 0)
        helper_file(f, [db_entry("a")])
        col.run_once()
        conn = store.open()
        conn.execute("DELETE FROM snapshot")
        conn.commit()
        conn.close()
        col.run_once()
        clock[0] = NOW + timedelta(hours=1)
        helper_file(f, [db_entry("a"), db_entry("b")])
        col.run_once()
        v = cd.databases_view(store, clock[0])
        self.assertEqual(v["counts"]["new"], 1)
        self.assertEqual([i["level"] for i in cd.attention(v) if "New database" in i["title"]], ["info"])
        clock[0] = NOW + timedelta(days=2)
        helper_file(f, [db_entry("b")])                  # a is gone
        col.run_once()
        v = cd.databases_view(store, clock[0])
        d = {x["name"]: x for x in v["snapshot"]["databases"]}
        self.assertTrue(d["a"]["gone"])
        self.assertEqual(d["a"]["problems"], [])
        self.assertEqual((v["counts"]["databases"], v["counts"]["gone"]), (1, 1))
        clock[0] = NOW + timedelta(days=10)
        col.run_once()
        v = cd.databases_view(store, clock[0])
        self.assertEqual([x["name"] for x in v["snapshot"]["databases"]], ["b"])
        self.assertFalse(v["snapshot"]["databases"][0]["new"])

    def test_main_reads_the_environment(self):
        out_dir = self.tmp.path / "out"
        env = {"SDO_DBS_DIR": str(out_dir), "SDO_DBS_CONF": str(self.tmp.path / "none.conf"),
               "SDO_DBS_ROOTS": str(self.srv), "SDO_DBS_PROC": str(self.tmp.path / "noproc"), "SDO_DBS_BACKUP_ROOT": ""}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            self.assertEqual(dh.main(), 0)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        data = json.loads((out_dir / "dbs.json").read_text(encoding="utf-8"))
        self.assertEqual([d["name"] for d in data["databases"]], ["app-two.db"])
        self.assertEqual(data["errors"], [])


class ConfigTests(unittest.TestCase):
    def test_dbs_file(self):
        self.assertEqual(config.load({}).dbs_file, Path("/var/lib/smartdevops-dbs/dbs.json"))
        self.assertEqual(config.load({"SDO_DBS_FILE": "/x/dbs.json"}).dbs_file, Path("/x/dbs.json"))


class DatabasesApiTests(unittest.TestCase):
    def setUp(self):
        from smartdevops.__main__ import build_app
        self.tmp = support.TempDir()
        srv = self.tmp.path / "srv"
        srv.mkdir()
        c = make_app_db(srv / "app.db", wal=False)
        c.close()
        dbs_file = self.tmp.path / "dbs.json"
        data = dh.collect("", now=NOW, roots=(str(srv),), proc=Path("/nonexistent-proc"), backup_root=None, unit_dirs=())
        dbs_file.write_text(json.dumps(data), encoding="utf-8")
        cfg = config.load({"SDO_DATA_DIR": str(self.tmp.path), "SDO_WEB_DIR": str(support.ROOT / "web"),
                           "SDO_DBS_FILE": str(dbs_file), "SDO_PORTS_FILE": str(self.tmp.path / "none.json")})
        self.app = build_app(cfg, apps=support.quiet_apps(Store(cfg.db_path), self.tmp.path))
        self.app.auth.set_password("correct horse battery", iterations=1000)
        self.live = support.LiveServer(self.app)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_refused_when_signed_out(self):
        r, _ = self.live.request("GET", "/api/databases")
        self.assertEqual(r.status, 401)

    def test_databases_and_overview_tile(self):
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        cookie = r.getheader("Set-Cookie").split(";")[0]
        r, raw = self.live.request("GET", "/api/databases", cookie=cookie)
        self.assertEqual(json.loads(raw), {"snapshot": None})
        self.app.databases.run_once()
        r, raw = self.live.request("GET", "/api/databases", cookie=cookie)
        self.assertEqual(r.status, 200)
        d = json.loads(raw)
        self.assertEqual(d["snapshot"]["databases"][0]["name"], "app.db")
        self.assertEqual(d["snapshot"]["databases"][0]["found"], "auto")
        self.assertEqual(d["snapshot"]["databases"][0]["integrity"], "ok")
        self.assertEqual(mask.find_unmasked(raw.decode()), [])
        self.assertNotIn(SECRET_ROW, raw.decode())
        r, raw = self.live.request("GET", "/api/overview", cookie=cookie)
        o = json.loads(raw)
        # app.db, plus the board's own store, which the board adds itself (DB-OWN, D118)
        self.assertEqual(o["databases"]["counts"]["databases"], 2)
        self.assertIn("app.db", [t["name"] for t in o["databases"]["top"]])
        self.assertIn("smartdevops.sqlite3", [x["name"] for x in d["snapshot"]["databases"]])


if __name__ == "__main__":
    unittest.main()


class OwnStoreTests(unittest.TestCase):
    """DB-OWN (D118): the board's own store is measured by the board, not by the root helper."""

    def setUp(self):
        self.tmp = support.TempDir()
        self.own = self.tmp.path / "smartdevops.sqlite3"
        self.store = Store(self.own)
        self.store.setup()
        self.backups = self.tmp.path / "backups"
        self.backups.mkdir()
        (self.backups / "smartdevops-2026-12-04.sqlite3").write_bytes(b"x" * 10)
        self.file = self.tmp.path / "dbs.json"
        self.col = cd.DatabasesCollector(self.store, dbs_file=self.file, now=lambda: NOW, monotonic=lambda: 1000.0,
                                         own_store=self.own, backup_dir=str(self.backups))

    def tearDown(self):
        self.tmp.cleanup()

    def test_helper_error_replaced_by_own_reading(self):
        bad = db_entry("smartdevops.sqlite3", app="smartdevops", path=str(self.own), integrity=None, tables=[],
                       error="unable to open database file")
        other = db_entry("app", error=None)
        helper_file(self.file, [other, bad])
        snap = self.col.run_once()
        mine = [d for d in snap["databases"] if d["name"] == "smartdevops.sqlite3"][0]
        self.assertIsNone(mine["error"])
        self.assertEqual(mine["integrity"], "ok")
        self.assertEqual(mine["read_mode"], "by the board itself")
        self.assertEqual(mine["journal_mode"], "wal")
        self.assertGreater(mine["size"], 0)
        self.assertIsNotNone(mine["schema_version"])
        self.assertTrue(any(t["name"] == "schema_version" for t in mine["tables"]))
        self.assertEqual(mine["backup"]["latest"]["name"], "smartdevops-2026-12-04.sqlite3")
        theirs = [d for d in snap["databases"] if d["name"] == "app"][0]
        self.assertEqual(theirs, {**other, **{k: theirs[k] for k in theirs if k not in other}})     # untouched
        view = cd.databases_view(self.store, NOW)
        self.assertFalse(any("smartdevops.sqlite3" in i["title"] for i in cd.attention(view)))

    def test_added_when_helper_did_not_list_it(self):
        helper_file(self.file, [db_entry("app")])
        snap = self.col.run_once()
        self.assertIn("smartdevops.sqlite3", [d["name"] for d in snap["databases"]])

    def test_nothing_changes_without_own_store(self):
        col = cd.DatabasesCollector(self.store, dbs_file=self.file, now=lambda: NOW, monotonic=lambda: 1000.0)
        bad = db_entry("smartdevops.sqlite3", path=str(self.own), error="unable to open database file")
        helper_file(self.file, [bad])
        snap = col.run_once()
        self.assertEqual(snap["databases"][0]["error"], "unable to open database file")

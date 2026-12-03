import support  # noqa: F401
import unittest
from pathlib import Path

from smartdevops import store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.db = self.tmp.path / "s.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def test_migrate_empty_then_again_changes_nothing(self):
        conn = store.connect(self.db)
        first = store.migrate(conn)
        self.assertEqual(first[0], 1)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"schema_version", "settings", "sessions"} <= tables)
        schema_before = list(conn.execute("SELECT sql FROM sqlite_master ORDER BY name"))
        self.assertEqual(store.migrate(conn), [])
        self.assertEqual(list(conn.execute("SELECT sql FROM sqlite_master ORDER BY name")), schema_before)
        conn.close()

    def test_failed_migration_rolls_back(self):
        mig = self.tmp.path / "mig"
        mig.mkdir()
        (mig / "0001_ok.sql").write_text("CREATE TABLE a (x INTEGER);")
        (mig / "0002_bad.sql").write_text("CREATE TABLE b (x INTEGER); THIS IS NOT SQL;")
        conn = store.connect(self.db)
        with self.assertRaises(Exception):
            store.migrate(conn, mig)
        self.assertEqual(store.applied_versions(conn), [1])
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("b", tables)
        conn.close()

    def test_settings_round_trip(self):
        s = store.Store(self.db)
        s.setup()
        self.assertIsNone(s.get_setting("x"))
        s.set_setting("x", "1")
        s.set_setting("x", "2")
        self.assertEqual(s.get_setting("x"), "2")

    def test_migration_names(self):
        names = [p.name for _, p in store.migration_files()]
        self.assertTrue(names and names[0].startswith("0001_"))
        self.assertEqual([v for v, _ in store.migration_files()], sorted(v for v, _ in store.migration_files()))


if __name__ == "__main__":
    unittest.main()

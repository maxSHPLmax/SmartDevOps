import support  # noqa: F401
import sqlite3
import unittest
from unittest import mock

from smartdevops import backup
from smartdevops.store import Store


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "data" / "smartdevops.sqlite3")
        self.store.setup()
        self.store.set_setting("k", "v")
        self.target = self.tmp.path / "stick"

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_folder_fails_loudly_and_writes_nothing(self):
        with self.assertRaises(backup.BackupError):
            backup.run_backup(self.store.path, str(self.target), 3)
        self.assertFalse(self.target.exists())

    def test_unset_folder_fails(self):
        with self.assertRaises(backup.BackupError):
            backup.run_backup(self.store.path, "", 3)

    def test_copy_is_complete_and_old_ones_pruned(self):
        self.target.mkdir()
        for i in range(5):
            (self.target / ("smartdevops-2026010%dT000000Z.sqlite3" % i)).write_bytes(b"old")
        out = backup.run_backup(self.store.path, str(self.target), 3)
        conn = sqlite3.connect(out)
        self.assertEqual(conn.execute("SELECT value FROM settings WHERE key='k'").fetchone()[0], "v")
        conn.close()
        left = sorted(p.name for p in self.target.iterdir())
        self.assertEqual(len(left), 3)
        self.assertIn(out.name, left)
        self.assertFalse(any(n.endswith(".part") for n in left))


if __name__ == "__main__":
    unittest.main()

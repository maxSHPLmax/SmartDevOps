import support  # noqa: F401
import unittest

from smartdevops import auth
from smartdevops.store import Store


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()
        self.clock = FakeClock()
        self.auth = auth.Auth(self.store, auth.Limiter(self.clock))
        self.auth.set_password("correct horse battery", iterations=1000)

    def tearDown(self):
        self.tmp.cleanup()

    def test_hash_format_and_verify(self):
        h = auth.hash_password("abcdefghij", iterations=1000)
        self.assertTrue(h.startswith("pbkdf2_sha256$1000$"))
        self.assertNotIn("abcdefghij", h)
        self.assertTrue(auth.verify_password("abcdefghij", h))
        self.assertFalse(auth.verify_password("abcdefghiJ", h))
        self.assertFalse(auth.verify_password("x", "garbage"))

    def test_password_rules(self):
        with self.assertRaises(auth.PasswordRuleError):
            auth.hash_password("short")

    def test_right_password_gives_session(self):
        token, reason = self.auth.sign_in("correct horse battery")
        self.assertTrue(token)
        self.assertEqual(reason, "")
        self.assertTrue(self.auth.check(token))
        stored = [r[0] for r in self.store.open().execute("SELECT token_hash FROM sessions")]
        self.assertNotIn(token, stored)

    def test_wrong_password_refused(self):
        self.assertEqual(self.auth.sign_in("nope nope nope"), (None, "wrong"))

    def test_lockout_after_five_and_release_after_five_minutes(self):
        for _ in range(4):
            self.assertEqual(self.auth.sign_in("wrong wrong")[1], "wrong")
        token, reason = self.auth.sign_in("wrong wrong")
        self.assertIsNone(token)
        self.assertTrue(reason.startswith("locked:"))
        # sixth try, even with the right password, is refused while locked
        token, reason = self.auth.sign_in("correct horse battery")
        self.assertIsNone(token)
        self.assertTrue(reason.startswith("locked:"))
        self.clock.t += auth.LOCK_SECONDS + 1
        token, _ = self.auth.sign_in("correct horse battery")
        self.assertTrue(token)

    def test_failures_older_than_window_do_not_count(self):
        for _ in range(4):
            self.auth.sign_in("wrong wrong")
        self.clock.t += auth.LOCK_SECONDS + 1
        self.assertEqual(self.auth.sign_in("wrong wrong")[1], "wrong")

    def test_sign_out_and_password_change_end_sessions(self):
        t1, _ = self.auth.sign_in("correct horse battery")
        t2, _ = self.auth.sign_in("correct horse battery")
        self.auth.sign_out(t1)
        self.assertFalse(self.auth.check(t1))
        self.assertTrue(self.auth.check(t2))
        self.auth.set_password("another long password", iterations=1000)
        self.assertFalse(self.auth.check(t2))

    def test_no_password_set(self):
        s2 = Store(self.tmp.path / "other.sqlite3")
        s2.setup()
        self.assertEqual(auth.Auth(s2).sign_in("anything at all"), (None, "no-password"))


if __name__ == "__main__":
    unittest.main()

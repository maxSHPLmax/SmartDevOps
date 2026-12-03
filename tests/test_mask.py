import support  # noqa: F401
import tempfile
import unittest
from pathlib import Path

from smartdevops import mask


class MaskTests(unittest.TestCase):
    def test_every_secret_key_pattern(self):
        for key in ("API_TOKEN", "PRIVATE_KEY", "CLIENT_SECRET", "DB_PASS", "PASSWORD", "MY_PWD",
                    "AUTH_HEADER", "SESSION_COOKIE", "AWS_CREDENTIALS", "SENTRY_DSN"):
            self.assertEqual(mask.mask_value(key, "s3cr3t-value"), "***", key)
            self.assertNotIn("s3cr3t", mask.mask_text("%s=s3cr3t-value" % key), key)

    def test_url_with_credentials(self):
        out = mask.mask_text("conn https://alice:hunter22@db.example.test:5432/app")
        self.assertNotIn("hunter22", out)
        self.assertIn("alice:***@", out)

    def test_url_key_with_user_part(self):
        self.assertNotIn("alice", mask.mask_value("UPSTREAM_URL", "https://alice@example.test/x"))
        self.assertEqual(mask.mask_value("HOME_URL", "https://example.test/x"), "https://example.test/x")

    def test_bearer(self):
        self.assertNotIn("abc.def", mask.mask_text("Authorization: Bearer abc.def"))

    def test_harmless_text_untouched(self):
        text = "uptime 6 days, load 0.14, disk 49 %"
        self.assertEqual(mask.mask_text(text), text)

    def test_mask_obj_nested(self):
        data = {"env": {"HP_API_TOKEN": "x1", "TZ": "Europe/Somewhere"}, "lines": ["PASSWORD=abc ok"], "n": 3}
        out = mask.mask_obj(data)
        self.assertEqual(out["env"]["HP_API_TOKEN"], "***")
        self.assertEqual(out["env"]["TZ"], "Europe/Somewhere")
        self.assertEqual(out["lines"], ["PASSWORD=*** ok"])
        self.assertEqual(out["n"], 3)


class FixtureScanTests(unittest.TestCase):
    """Fails when a fixture holds a secret-looking value that is not masked."""

    def scan(self, root: Path) -> list[str]:
        hits = []
        for p in sorted(root.rglob("*")):
            if p.is_file():
                try:
                    text = p.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                hits += ["%s: %s" % (p.relative_to(root), h) for h in mask.find_unmasked(text)]
        return hits

    def test_fixtures_hold_no_unmasked_secret(self):
        self.assertEqual(self.scan(support.FIXTURES), [])

    def test_scan_catches_a_planted_secret(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "planted.env").write_text("API_TOKEN=abcd1234efgh\nTZ=UTC\n")
            (Path(d) / "url.txt").write_text("https://bob:pa55word@host.test/\n")
            hits = self.scan(Path(d))
            self.assertEqual(len(hits), 2, hits)

    def test_scan_accepts_placeholders(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ok.env").write_text("API_TOKEN=REPLACE_WITH_TOKEN\nPASSWORD=***\nKEEP=14\n")
            self.assertEqual(self.scan(Path(d)), [])


if __name__ == "__main__":
    unittest.main()

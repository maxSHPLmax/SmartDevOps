"""UI-1: static checks of the front end (strict CSP: no inline handlers, no innerHTML, no inline scripts)."""
import support  # noqa: F401
import re
import unittest

WEB = support.ROOT / "web"


class FrontEndTests(unittest.TestCase):
    def files(self, *exts):
        return [p for p in sorted(WEB.rglob("*")) if p.suffix in exts]

    def test_no_inline_handlers_or_scripts(self):
        for p in self.files(".html"):
            text = p.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"\son[a-z]+\s*=", text), p.name)
            self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text), p.name)
            self.assertNotIn("style=", text, p.name)

    def test_no_html_parsing_from_data(self):
        for p in self.files(".js"):
            text = re.sub(r"(?m)^\s*//.*$|/\*.*?\*/", "", p.read_text(encoding="utf-8"), flags=re.S)  # comments may name them
            for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
                self.assertNotIn(banned, text, "%s uses %s" % (p.name, banned))
            self.assertIsNone(re.search(r"\.on[a-z]+\s*=", text), "%s sets an on* property" % p.name)

    def test_every_module_parses(self):
        """ALERT-1 lesson: `node --check x.js` does not parse ES modules, so a stray bracket passed unseen.
        Each module is checked as .mjs when Node is on the PATH (skipped otherwise)."""
        import shutil
        import subprocess
        import tempfile
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        with tempfile.TemporaryDirectory() as tmp:
            for p in self.files(".js"):
                copy = support.Path(tmp) / (p.stem + ".mjs")
                copy.write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
                r = subprocess.run([node, "--check", str(copy)], capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, "%s does not parse: %s" % (p.name, r.stderr[-300:]))

    def test_table_keeps_column_choice_per_table(self):
        text = (WEB / "table.js").read_text(encoding="utf-8")
        self.assertIn("sdo.cols.", text)
        for feature in ("data-colcheck", "data-grip", "dragstart", "Reset columns and widths"):
            self.assertIn(feature, text)


if __name__ == "__main__":
    unittest.main()

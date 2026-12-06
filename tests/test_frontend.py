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

    def test_groups_cover_every_page_once(self):
        """NAV-1: every page of the registry is in exactly one group; no group lists a missing page (PROJ-1 added the Projects pages)."""
        reg = (WEB / "pages.js").read_text(encoding="utf-8")
        body = reg.split("export const pages = {", 1)[1].split("};", 1)[0]
        pages = set(re.findall(r"^\s*(\w+)(?::\s*\w+)?,?\s*$", body, flags=re.M))
        self.assertIn("overview", pages)
        self.assertNotIn("more", pages)
        text = (WEB / "groups.js").read_text(encoding="utf-8")
        groups = re.findall(r"id: '(\w+)'.*?pages: \[([^\]]*)\]", text)
        self.assertEqual([g for g, _ in groups], ["infra", "projects", "alerts", "docs"])
        seen = []
        for gid, raw in groups:
            names = re.findall(r"'(\w+)'", raw)
            for n in names:
                self.assertIn(n, pages, "group %s lists missing page %s" % (gid, n))
            seen += names
        self.assertEqual(len(seen), len(set(seen)), "a page is in two groups")
        self.assertEqual(pages - set(seen), set(), "page without a group: %s" % (pages - set(seen)))

    def test_projects_pages_are_registered_with_their_addresses(self):
        """PROJ-1 (D138): #/projects, #/projects/continue and #/projects/handovers."""
        reg = (WEB / "pages.js").read_text(encoding="utf-8")
        for name in ("projects", "continue: continuePage", "handovers"):
            self.assertIn(name, reg)
        text = (WEB / "projects.js").read_text(encoding="utf-8")
        self.assertIn("path: 'projects/continue'", text)
        self.assertIn("path: 'projects/handovers'", text)
        self.assertIn("rel: 'noopener noreferrer'", text)           # links to GitHub open in a new tab safely
        self.assertNotIn("fetch(", text)                            # only api.js talks to the server; nothing calls GitHub from the page

    def test_projects_pages_show_the_owner_only_with_several_owners(self):
        """PROJ-2 (D141): `owner / name` in small text when the answer says `multi`; one banner per notice, quiet ones apart."""
        text = (WEB / "projects.js").read_text(encoding="utf-8")
        self.assertIn("multi ? [h('span', { class: 'own'", text)
        self.assertIn("d.notices", text)
        self.assertIn("banner quiet", text)
        self.assertNotIn("onclick", text)
        css = (WEB / "app.css").read_text(encoding="utf-8")
        self.assertIn(".own{", css)

    def test_shell_has_no_old_menu(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for old in ("hide-s", "only-s", "#/more", "logs-badge"):
            self.assertNotIn(old, html)
        self.assertIn('aria-label="Sections"', html)
        self.assertIn('aria-label="Pages"', html)
        self.assertNotIn("only-s", (WEB / "app.css").read_text(encoding="utf-8"))

    def test_table_keeps_column_choice_per_table(self):
        text = (WEB / "table.js").read_text(encoding="utf-8")
        self.assertIn("sdo.cols.", text)
        for feature in ("data-colcheck", "data-grip", "dragstart", "Reset columns and widths"):
            self.assertIn(feature, text)


if __name__ == "__main__":
    unittest.main()

"""PROJ-1 (D132 to D138): projects and handovers read from GitHub. Synthetic data; a fake opener everywhere, no network."""
import support  # noqa: F401
import hashlib
import json
import logging
import shutil
import sqlite3
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone

from smartdevops import config, github, guide, projects, store as store_mod
from smartdevops.store import Store

from test_github import FakeGitHub, b64file

OWNER = "owner-demo"
OTHER = "other-org"
TOKEN2 = "github" + "_pat_SECONDtoken0123456789abcdefghij"
TOKEN = "gh" + "p_SECRETtoken0123456789abcdefghijklmnop"       # built here so no token-shaped literal sits in the repository
NOW = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
LEAK = "hunter2xyz"

HANDOVER = """# Handover 6 December 2026 (synthetic)

## State
- Everything up to the plain-guidance unit is built.
- 354 tests pass.

## What was decided
- D130: the menu is grouped.

## Open items
- One backup failed with
  "Permission denied"; the fix is not confirmed.
- Light theme not checked.

## Next step
Ask whether the backup fix worked, then pick the next unit.

## Prompt for the design session (new chat in D:\\Projects\\demo)
```
You are the design session. Read CLAUDE.md and the latest handover.
```

## Prompt for the builder
```
second prompt, never the one shown
```
"""


def sha(text):
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def spec(name, pushed="2026-12-06T10:00:00Z", **kw):
    base = {"name": name, "private": False, "description": "d-" + name, "default_branch": "main", "pushed_at": pushed,
            "fork": False, "archived": False, "claude": "# Rules\n\nDemo %s is a synthetic project.\n" % name,
            "handovers": {"handover-2026-12-06.md": HANDOVER}, "queue": "# Queue\n> note\nunit-a\nunit-b\n\n",
            "branches": ["main"], "ahead": {}, "prs": 0}
    base.update(kw)
    return base


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


def K(name, owner=OWNER):
    return "%s/%s" % (owner, name)


def build(fake, repos, token="", owner=OWNER, kind="User", expires=None):
    """Routes of a synthetic GitHub for the given repository specs of one owner (an account or an organization)."""
    listing = [{k: r[k] for k in ("name", "private", "description", "default_branch", "pushed_at", "fork", "archived")} for r in repos]
    hdr = {"github-authentication-token-expiration": expires} if expires is not None else {}
    if kind == "Organization":
        path = "/orgs/%s/repos?per_page=100&type=%s" % (owner, "all" if token else "public")
    else:
        path = "/user/repos?affiliation=owner&per_page=100" if token else "/users/%s/repos?per_page=100&type=owner" % owner
    fake.add("/users/%s" % owner, {"login": owner, "type": kind}, headers=hdr)
    fake.add(path, listing, etag='"%s"' % sha(owner + json.dumps(listing)), headers=hdr)
    for r in repos:
        base = "/repos/%s/%s" % (owner, r["name"])
        if r["claude"] is not None:
            fake.add(base + "/contents/CLAUDE.md", b64file(r["claude"], sha(r["claude"])))
        if r["queue"] is not None:
            fake.add(base + "/contents/docs/inception/queue.md", b64file(r["queue"], sha(r["queue"])))
        if r["handovers"] is not None:
            names = [{"type": "file", "name": n, "sha": sha(t)} for n, t in r["handovers"].items()]
            fake.add(base + "/contents/docs/handover", names, etag='"h-%s"' % sha(json.dumps(names)))
            for n, t in r["handovers"].items():
                fake.add(base + "/contents/docs/handover/" + n, b64file(t, sha(t)))
        fake.add(base + "/branches?per_page=100", [{"name": b} for b in r["branches"]])
        for b, n in r["ahead"].items():
            fake.add("%s/compare/%s...%s?per_page=1" % (base, r["default_branch"], b), {"ahead_by": n})
        fake.add(base + "/pulls?state=open&per_page=100", [{"number": i} for i in range(r["prs"])])
    return fake


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()
        self.clock = Clock()
        self.fake = FakeGitHub()
        self.logs = []
        handler = logging.Handler()
        handler.emit = lambda rec: self.logs.append(rec.getMessage())
        logging.getLogger().addHandler(handler)
        self._handler = handler

    def tearDown(self):
        logging.getLogger().removeHandler(self._handler)
        self.tmp.cleanup()

    def reader(self, token="", deny=(), owner=OWNER, **kw):
        owners = tuple(owner) if isinstance(owner, (tuple, list)) else ((owner,) if owner else ())
        tokens = kw.pop("tokens", {owners[0]: token} if owners and token else {})
        return projects.Reader(self.store, owners=owners, tokens=tokens, deny=deny, opener=self.fake, now=self.clock, tz=timezone.utc, **kw)

    def dump(self):
        conn = self.store.open()
        try:
            return "\n".join(conn.iterdump())
        finally:
            conn.close()

    def rows(self, table):
        conn = self.store.open()
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM %s ORDER BY 1, 2" % table)] if table == "handover" else \
                   [dict(r) for r in conn.execute("SELECT * FROM %s ORDER BY 1" % table)]
        finally:
            conn.close()

    def content_calls(self):
        return [c for c in self.fake.calls if "/repos/" in c[2]]


class ParserTests(unittest.TestCase):
    def test_full_handover(self):
        p = projects.parse_handover("handover-2026-12-06.md", HANDOVER)
        self.assertEqual(p["date"], "2026-12-06")
        self.assertEqual(p["title"], "Handover 6 December 2026 (synthetic)")
        s = p["sections"]
        self.assertEqual(s["state"], ["Everything up to the plain-guidance unit is built.", "354 tests pass."])
        self.assertEqual(s["decisions"], ["D130: the menu is grouped."])
        self.assertEqual(s["items"], ['One backup failed with "Permission denied"; the fix is not confirmed.', "Light theme not checked."])
        self.assertEqual(s["next"], ["Ask whether the backup fix worked, then pick the next unit."])
        self.assertEqual(p["prompt"], "You are the design session. Read CLAUDE.md and the latest handover.")

    def test_missing_sections_break_nothing(self):
        p = projects.parse_handover("handover-2026-12-06.md", "# Only a title\n\n## State\n- one thing\n")
        self.assertEqual(p["sections"], {"state": ["one thing"], "decisions": [], "items": [], "next": []})
        self.assertEqual(p["prompt"], "")
        p = projects.parse_handover("handover-2026-12-06.md", "")
        self.assertEqual((p["title"], p["prompt"]), (None, ""))

    def test_suffix_names_and_dates(self):
        for name in ("handover-2026-12-06-b.md", "handover-2026-12-06b.md"):
            self.assertEqual(projects.parse_handover(name, "# T\n")["date"], "2026-12-06", name)
        p = projects.parse_handover("notes.md", "# Some notes\n## State\n- x\n", commit_date="2026-11-30")
        self.assertEqual((p["date"], p["title"]), ("2026-11-30", None))
        self.assertEqual(projects.parse_handover("handover-2026-13-45.md", "# T\n", "2026-01-02")["date"], "2026-01-02")

    def test_headings_inside_a_fence_are_not_sections(self):
        text = "# T\n## State\n- real\n```\n## Next step\n- inside the fence\n```\n## Next step\nreal next\n"
        p = projects.parse_handover("handover-2026-12-06.md", text)
        self.assertEqual(p["sections"]["next"], ["real next"])

    def test_secret_like_text_is_masked_everywhere(self):
        text = ("# T\n## State\n- the token %s was pasted\n- DB_PASSWORD=%s in the log\n## Next step\nSDO_GITHUB_TOKEN=abc123def456\n"
                "## Prompt\n```\nuse Authorization: Bearer %s then go\n```\n" % (TOKEN, LEAK, TOKEN))
        p = projects.parse_handover("handover-2026-12-06.md", text)
        blob = json.dumps(p)
        for secret in (TOKEN, LEAK, "abc123def456", "SECRETtoken"):
            self.assertNotIn(secret, blob)
        self.assertIn("***", blob)

    def test_what_it_is_and_units(self):
        self.assertEqual(projects.what_it_is("# Rules\n\nSmartDevOps is a board.\nSecond line.\n\nMore.\n"), "SmartDevOps is a board. Second line.")
        self.assertEqual(projects.what_it_is("# Only a heading\n"), "Only a heading")
        self.assertEqual(len(projects.what_it_is("# H\n\n" + "word " * 200)), 300)
        self.assertNotIn(TOKEN, projects.what_it_is("# H\n\nkey %s here\n" % TOKEN))
        self.assertEqual(projects.count_units("# Queue\n> note\nunit-a\n\n  unit-b\n"), 2)


class StateTests(unittest.TestCase):
    def hs(self, date="2026-12-05"):
        return [{"file": "handover-%s.md" % date, "date": date}]

    def state(self, pushed, handovers, unmerged=(), now=NOW):
        return projects.state_of({"pushed_at": pushed, "unmerged": list(unmerged)}, handovers, now)

    def test_each_state(self):
        self.assertEqual(self.state("2026-12-06T10:00:00Z", self.hs("2026-12-06"), ["unit/x"]), "proj-unmerged")
        self.assertEqual(self.state("2026-12-06T10:00:00Z", self.hs("2026-12-02")), "proj-handover-old")
        self.assertEqual(self.state("2026-12-06T10:00:00Z", []), "proj-no-handover")
        self.assertEqual(self.state("2026-10-01T10:00:00Z", self.hs("2026-10-01")), "proj-quiet")
        self.assertEqual(self.state("2026-12-06T10:00:00Z", self.hs("2026-12-06")), "proj-current")

    def test_priority_unmerged_before_old_handover_before_no_handover(self):
        self.assertEqual(self.state("2026-12-06T10:00:00Z", self.hs("2026-11-01"), ["unit/x"]), "proj-unmerged")
        self.assertEqual(self.state("2026-12-06T10:00:00Z", [], ["unit/x"]), "proj-unmerged")
        self.assertEqual(self.state("2026-01-06T10:00:00Z", [], []), "proj-no-handover")        # no handover wins over quiet
        self.assertEqual(self.state("2026-10-01T10:00:00Z", self.hs("2026-09-01")), "proj-handover-old")

    def test_old_handover_boundary_is_one_day_after_the_handover_day(self):
        # handover day 12-01 ends at 12-02 00:00; "more than 1 day older" means pushed after 12-03 00:00
        self.assertEqual(self.state("2026-12-03T00:00:00Z", self.hs("2026-12-01")), "proj-current")
        self.assertEqual(self.state("2026-12-03T00:00:01Z", self.hs("2026-12-01")), "proj-handover-old")
        self.assertEqual(self.state("2026-12-01T23:00:00Z", self.hs("2026-12-01")), "proj-current")

    def test_quiet_boundary_is_30_days(self):
        now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)
        pushed = lambda d: (now - d).strftime("%Y-%m-%dT%H:%M:%SZ")
        hs = self.hs((now - timedelta(days=31)).strftime("%Y-%m-%d"))
        self.assertEqual(self.state(pushed(timedelta(days=30)), hs, now=now), "proj-quiet")
        self.assertEqual(self.state(pushed(timedelta(days=29, hours=23, minutes=59)), hs, now=now), "proj-current")


class ReaderTests(Base):
    def test_repository_list_with_a_token_and_without(self):
        build(self.fake, [spec("alpha")], token=TOKEN)
        self.assertTrue(self.reader(token=TOKEN).read())
        self.assertEqual([c[2] for c in self.fake.calls[:2]], ["/users/%s" % OWNER, "/user/repos?affiliation=owner&per_page=100"])
        self.assertTrue(all(c[3].get("authorization") == "Bearer " + TOKEN for c in self.fake.calls))
        self.fake.calls.clear()
        build(self.fake, [spec("alpha")])
        self.reader().read(force=True)
        self.assertEqual(self.fake.calls[0][2], "/users/%s/repos?per_page=100&type=owner" % OWNER)      # the type is known now
        self.assertTrue(all("authorization" not in c[3] for c in self.fake.calls))

    def test_every_request_is_a_get_to_api_github_com(self):
        build(self.fake, [spec("alpha", branches=["main", "unit/x"], ahead={"unit/x": 2}, prs=1)], token=TOKEN)
        self.reader(token=TOKEN).read()
        self.assertGreater(len(self.fake.calls), 6)
        for method, host, path, hdr, timeout in self.fake.calls:
            self.assertEqual((method, host, timeout), ("GET", "api.github.com", 5.0), path)

    def test_forks_archived_and_the_deny_list_are_skipped(self):
        build(self.fake, [spec("alpha"), spec("a-fork", fork=True), spec("old", archived=True), spec("Secret-Repo"), spec("beta")])
        r = self.reader(deny=("secret-repo",))
        r.read()
        self.assertEqual([p["repo"] for p in self.rows("project")], [K("alpha"), K("beta")])
        v = r.projects_view()
        self.assertEqual(v["counts"]["hidden"], 1)
        self.assertEqual([p["repo"] for p in v["projects"]], [K("alpha"), K("beta")])

    def test_what_is_read_per_repository(self):
        build(self.fake, [spec("alpha", branches=["main", "unit/a", "unit/b", "feature/x"], ahead={"unit/a": 3, "unit/b": 0}, prs=2)])
        self.reader().read()
        p = self.rows("project")[0]
        self.assertEqual((p["what"], p["units"], p["open_prs"]), ("Demo alpha is a synthetic project.", 2, 2))
        self.assertEqual(json.loads(p["unmerged"]), ["unit/a"])
        paths = [c[2] for c in self.content_calls()]
        for want in ("/contents/CLAUDE.md", "/contents/docs/handover", "/contents/docs/handover/handover-2026-12-06.md",
                     "/contents/docs/inception/queue.md", "/branches?per_page=100", "/pulls?state=open&per_page=100"):
            self.assertTrue(any(x.endswith(want) for x in paths), want)
        self.assertFalse(any("feature" in x for x in paths))
        self.assertEqual(len(self.rows("handover")), 1)

    def test_missing_files_and_folders_are_a_normal_answer(self):
        build(self.fake, [spec("alpha", claude=None, handovers=None, queue=None)])
        r = self.reader()
        r.read()
        p = self.rows("project")[0]
        self.assertIsNone(p["error"])
        self.assertEqual((p["what"], p["units"]), (None, None))
        self.assertEqual(self.rows("handover"), [])
        self.assertEqual(r.projects_view()["projects"][0]["state"], "proj-no-handover")

    def test_an_unchanged_cycle_makes_no_content_calls(self):
        build(self.fake, [spec("alpha"), spec("beta")])
        r = self.reader()
        r.read()
        first = len(self.fake.calls)
        self.fake.calls.clear()
        self.clock.t += timedelta(minutes=15)
        r.read()
        self.assertEqual([c[2] for c in self.fake.calls], ["/users/%s/repos?per_page=100&type=owner" % OWNER])
        self.assertGreater(first, 3)

    def test_after_six_hours_files_with_an_unchanged_sha_are_not_read_again(self):
        build(self.fake, [spec("alpha")])
        r = self.reader()
        r.read()
        self.fake.calls.clear()
        self.clock.t += timedelta(hours=7)
        r.read()
        paths = [c[2] for c in self.fake.calls]
        self.assertTrue(any(x.endswith("/contents/CLAUDE.md") for x in paths))
        self.assertFalse(any("/contents/docs/handover/handover-" in x for x in paths))     # listing was 304 by ETag

    def test_a_new_push_or_refresh_rereads(self):
        build(self.fake, [spec("alpha")])
        r = self.reader()
        r.read()
        self.fake.calls.clear()
        r.read(force=True)
        self.assertGreater(len(self.content_calls()), 3)
        self.fake.calls.clear()
        build(self.fake, [spec("alpha", pushed="2026-12-06T11:00:00Z")])
        self.clock.t += timedelta(minutes=15)
        r.read()
        self.assertGreater(len(self.content_calls()), 3)
        self.assertEqual(self.rows("project")[0]["pushed_at"], "2026-12-06T11:00:00Z")

    def test_a_repository_that_vanishes_or_gets_denied_is_deleted(self):
        build(self.fake, [spec("alpha"), spec("beta")])
        r = self.reader()
        r.read()
        self.assertEqual(len(self.rows("project")), 2)
        build(self.fake, [spec("alpha")])
        self.fake.routes.pop("/users/%s/repos?per_page=100&type=owner" % OWNER)
        build(self.fake, [spec("alpha")])
        self.clock.t += timedelta(minutes=15)
        r.read()
        self.assertEqual([p["repo"] for p in self.rows("project")], [K("alpha")])
        self.assertEqual({h["repo"] for h in self.rows("handover")}, {K("alpha")})
        r2 = self.reader(deny=("alpha",))
        r2.read(force=True)
        self.assertEqual((self.rows("project"), self.rows("handover")), ([], []))

    def test_a_handover_removed_on_github_is_removed_here(self):
        build(self.fake, [spec("alpha", handovers={"handover-2026-12-05.md": "# a\n", "handover-2026-12-06.md": HANDOVER})])
        r = self.reader()
        r.read()
        self.assertEqual(len(self.rows("handover")), 2)
        build(self.fake, [spec("alpha", handovers={"handover-2026-12-06.md": HANDOVER})])
        r.read(force=True)
        self.assertEqual([h["file"] for h in self.rows("handover")], ["handover-2026-12-06.md"])

    def test_only_the_newest_30_handovers_and_10_unit_branches(self):
        files = {"handover-2026-11-%02d.md" % d: "# T%d\n" % d for d in range(1, 31)}
        files.update({"handover-2026-12-%02d.md" % d: "# U%d\n" % d for d in range(1, 6)})
        branches = ["main"] + ["unit/b%d" % i for i in range(14)]
        build(self.fake, [spec("alpha", handovers=files, branches=branches, ahead={"unit/b%d" % i: 1 for i in range(14)})])
        self.reader().read()
        self.assertEqual(len(self.rows("handover")), 30)
        self.assertNotIn("handover-2026-11-01.md", [h["file"] for h in self.rows("handover")])
        self.assertEqual(sum(1 for c in self.fake.calls if "/compare/" in c[2]), 10)

    def test_a_file_without_a_date_name_gets_its_commit_date(self):
        build(self.fake, [spec("alpha", handovers={"notes.md": "# Some notes\n## State\n- x\n"})])
        self.fake.add("/repos/%s/alpha/commits?per_page=1&path=docs%%2Fhandover%%2Fnotes.md" % OWNER,
                      [{"commit": {"committer": {"date": "2026-11-20T08:00:00Z"}}}])
        self.reader().read()
        h = self.rows("handover")[0]
        self.assertEqual((h["date"], h["title"]), ("2026-11-20", None))

    def test_a_huge_compare_answer_counts_as_ahead(self):
        build(self.fake, [spec("alpha", branches=["main", "unit/big"])])
        big = lambda req, timeout=None: None
        orig = self.fake.open

        def open_(req, timeout=None):
            if "/compare/" in req.full_url:
                self.fake.calls.append((req.get_method(), "api.github.com", req.full_url, {}, timeout))
                from test_github import Resp
                return Resp(200, b"x" * (github.READ_LIMIT + 1))
            return orig(req, timeout)
        self.fake.open = open_
        self.reader().read()
        self.assertEqual(json.loads(self.rows("project")[0]["unmerged"]), ["unit/big"])

    def test_two_pages_of_repositories(self):
        alpha, beta = spec("alpha"), spec("beta")
        build(self.fake, [alpha, beta])
        keys = ("name", "private", "description", "default_branch", "pushed_at", "fork", "archived")
        path = "/users/%s/repos?per_page=100&type=owner" % OWNER
        self.fake.add(path, [{k: alpha[k] for k in keys}], headers={"Link": '<https://api.github.com/users/%s/repos?page=2>; rel="next"' % OWNER})
        self.fake.add("/users/%s/repos?page=2" % OWNER, [{k: beta[k] for k in keys}])
        self.reader().read()
        self.assertEqual({p["repo"] for p in self.rows("project")}, {K("alpha"), K("beta")})


class FailureTests(Base):
    def seeded(self, **kw):
        build(self.fake, [spec("alpha")], token=TOKEN)
        r = self.reader(token=TOKEN, **kw)
        r.read()
        self.assertEqual(len(self.rows("project")), 1)
        self.fake.calls.clear()
        return r

    def break_list(self, **kw):
        self.fake.add("/user/repos?affiliation=owner&per_page=100", None, **kw)

    def test_token_rejected_keeps_the_old_data_and_shows_the_notice(self):
        r = self.seeded()
        self.break_list(status=401)
        self.clock.t += timedelta(minutes=15)
        r.read()
        v = r.projects_view()
        self.assertEqual(len(v["projects"]), 1)
        self.assertEqual(v["notice"]["text"], "GitHub does not accept the token")
        self.assertEqual(v["page_marks"][0]["kind"], "proj-token-rejected")
        self.assertEqual(v["page_marks"][0]["guide"]["serious"]["level"], "soon")

    def test_rate_limit_waits_until_the_reset(self):
        r = self.seeded()
        reset = int((NOW + timedelta(minutes=140)).timestamp())
        self.break_list(status=403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)})
        self.clock.t += timedelta(minutes=15)
        self.assertTrue(r.read())
        self.assertEqual(r.projects_view()["notice"]["text"], "GitHub rate limit, resets %s" % github.reset_text(reset, timezone.utc))
        self.fake.calls.clear()
        self.clock.t += timedelta(minutes=15)
        self.assertFalse(r.read())                  # still before the reset: no call at all
        self.assertEqual(self.fake.calls, [])
        build(self.fake, [spec("alpha")], token=TOKEN)
        self.clock.t = datetime.fromtimestamp(reset + 5, timezone.utc)
        self.assertTrue(r.read())
        self.assertIsNone(r.projects_view()["notice"])

    def test_timeout_and_no_network_are_short_reasons(self):
        r = self.seeded()
        for error, reason in ((TimeoutError(), "timeout"), (urllib.error.URLError("Name or service not known"), "no network")):
            self.break_list(error=error)
            self.clock.t += timedelta(minutes=15)
            r.read()
            v = r.projects_view()
            self.assertEqual(v["notice"]["text"], "GitHub: " + reason)
            self.assertEqual(v["page_marks"][0]["kind"], "proj-github-error")
            self.assertEqual(len(v["projects"]), 1)

    def test_one_failing_repository_does_not_stop_the_others(self):
        build(self.fake, [spec("alpha"), spec("beta")])
        self.fake.add("/repos/%s/alpha/branches?per_page=100" % OWNER, None, status=500)
        r = self.reader()
        r.read()
        v = {p["name"]: p for p in r.projects_view()["projects"]}
        self.assertEqual(v["alpha"]["error"], "HTTP 500")
        self.assertEqual(v["alpha"]["state"], "unread")
        self.assertEqual(v["alpha"]["marks"][0]["kind"], "proj-github-error")
        self.assertEqual(v["beta"]["state"], "proj-current")

    def test_the_token_is_nowhere(self):
        r = self.seeded()
        for kw in (dict(status=401), dict(status=500), dict(error=TimeoutError()),
                   dict(status=403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1796567400"})):
            self.break_list(**kw)
            self.clock.t += timedelta(hours=3)
            r.read()
            blob = json.dumps(r.projects_view()) + json.dumps(r.handovers_view()) + self.dump() + "\n".join(self.logs)
            self.assertNotIn(TOKEN, blob)
            self.assertNotIn("SECRETtoken", blob)
        self.assertNotIn(TOKEN, repr(config.load({"SDO_GITHUB_TOKEN": TOKEN, "SDO_GITHUB_OWNER": OWNER})))

    def test_off_without_an_owner(self):
        r = self.reader(owner="")
        self.assertFalse(r.read())
        self.assertEqual(self.fake.calls, [])
        v = r.projects_view()
        self.assertTrue(v["off"])
        self.assertEqual(v["notice"]["text"], "Projects off: no GitHub owner set")
        self.assertTrue(r.handovers_view()["off"])
        self.assertIsNone(r.start())


class ViewTests(Base):
    def setUp(self):
        super().setUp()
        self.specs = [
            spec("alpha"),
            spec("beta", pushed="2026-12-05T10:00:00Z", handovers={"handover-2026-12-03.md": "# Beta\n## Next step\nReview unit/x.\n## Prompt\n```\nbeta prompt\n```\n"},
                 branches=["main", "unit/x"], ahead={"unit/x": 2}),
            spec("gamma", pushed="2026-11-11T10:00:00Z", handovers={}),
            spec("delta", pushed="2026-10-30T10:00:00Z", handovers={"handover-2026-10-30.md": "# D\n"}, private=True),
        ]
        build(self.fake, self.specs)
        self.r = self.reader()
        self.r.read()
        self.v = self.r.projects_view()
        self.by = {p["name"]: p for p in self.v["projects"]}

    def test_states_pills_and_counts(self):
        self.assertEqual({k: p["state"] for k, p in self.by.items()},
                         {"alpha": "proj-current", "beta": "proj-unmerged", "gamma": "proj-no-handover", "delta": "proj-quiet"})
        self.assertEqual(self.by["delta"]["pill"], {"label": "quiet 37 days", "level": "info"})
        self.assertEqual(self.by["beta"]["pill"], {"label": "unmerged work", "level": "soon"})
        self.assertEqual(self.v["counts"], {"projects": 4, "current": 1, "look_soon": 2, "hidden": 0, "branches": 1})
        self.assertFalse(self.v["multi"])
        self.assertEqual([p["name"] for p in self.v["projects"]], ["alpha", "beta", "gamma", "delta"])      # newest push first
        self.assertTrue(self.by["delta"]["private"])

    def test_every_project_carries_a_guide_with_pc_commands_that_only_read(self):
        for name, p in self.by.items():
            g = p["marks"][0]["guide"]
            for k in ("serious", "seen", "means", "check", "fix", "words"):
                self.assertIn(k, g, name)
            self.assertTrue(g["seen"] and g["means"] and g["means"] != g["seen"], name)
            for c in g["check"] + g["fix"]:
                self.assertFalse((c.get("cmd") or "").startswith("sudo"), name)
                if c.get("cmd"):
                    self.assertEqual(c.get("where"), "pc", name)
                    self.assertTrue(c["cmd"].startswith("git "), name)
                    self.assertFalse(c.get("changes"), name)

    def test_latest_handover_and_prompt_of_a_project(self):
        h = self.by["alpha"]["latest"]
        self.assertEqual(h["file"], "handover-2026-12-06.md")
        self.assertEqual(h["prompt"], "You are the design session. Read CLAUDE.md and the latest handover.")
        self.assertEqual(h["url"], "https://github.com/%s/alpha/blob/main/docs/handover/handover-2026-12-06.md" % OWNER)
        self.assertIsNone(self.by["gamma"]["latest"])

    def test_handovers_newest_first_with_latest_flag_filter_and_search(self):
        self.specs[0] = spec("alpha", handovers={"handover-2026-12-06.md": HANDOVER, "handover-2026-12-03.md": "# Older\n## State\n- needle here\n"})
        build(self.fake, self.specs)
        self.r.read(force=True)
        v = self.r.handovers_view()
        dates = [h["date"] for h in v["handovers"]]
        self.assertEqual(dates, sorted(dates, reverse=True))
        latest = {(h["name"], h["file"]) for h in v["handovers"] if h["latest"]}
        self.assertEqual(latest, {("alpha", "handover-2026-12-06.md"), ("beta", "handover-2026-12-03.md"), ("delta", "handover-2026-10-30.md")})
        self.assertEqual([p["name"] for p in v["projects"]], ["alpha", "beta", "delta", "gamma"])
        found = self.r.handovers_view("q=needle")["handovers"]
        self.assertEqual([(h["repo"], h["file"]) for h in found], [(K("alpha"), "handover-2026-12-03.md")])
        self.assertEqual(self.r.handovers_view("q=zzzz-none")["handovers"], [])
        self.assertTrue(all("body" not in h for h in v["handovers"]))
        one = self.r.handovers_view("repo=%s&file=handover-2026-12-03.md" % K("alpha").replace("/", "%2F"))["handovers"]
        self.assertIn("needle here", [h for h in one if "body" in h][0]["body"])

    def test_unmerged_project_with_an_older_handover_gets_the_note(self):
        notes = {(h["name"], h["file"]): h.get("note") for h in self.r.handovers_view()["handovers"]}
        self.assertIsNone(notes[("alpha", "handover-2026-12-06.md")])
        self.assertIn("unit/x", notes[("beta", "handover-2026-12-03.md")] or "")

    def test_secret_in_a_handover_never_reaches_the_store_or_the_apis(self):
        text = ("# T\n## State\n- pasted %s here\n- DB_PASSWORD=%s\n## Next step\nSDO_GITHUB_TOKEN=%s\n## Prompt\n```\nuse %s now\n```\n"
                % (TOKEN, LEAK, TOKEN, TOKEN))
        self.specs[0] = spec("alpha", handovers={"handover-2026-12-06.md": text}, claude="# R\n\ndescription with password=%s\n" % LEAK)
        build(self.fake, self.specs)
        self.r.read(force=True)
        blob = self.dump() + json.dumps(self.r.projects_view()) + json.dumps(self.r.handovers_view("repo=%s&file=handover-2026-12-06.md" % K("alpha").replace("/", "%2F")))
        for secret in (TOKEN, LEAK, "SECRETtoken"):
            self.assertNotIn(secret, blob)


class ApiTests(Base):
    def setUp(self):
        super().setUp()
        from smartdevops.__main__ import build_app
        from smartdevops.collect_services import ServicesCollector
        from smartdevops import run
        build(self.fake, [spec("alpha")])
        self.reader_ = self.reader()
        self.cfg = config.load({"SDO_DATA_DIR": str(self.tmp.path), "SDO_WEB_DIR": str(support.ROOT / "web"),
                                "SDO_PORTS_FILE": str(self.tmp.path / "n.json"), "SDO_DBS_FILE": str(self.tmp.path / "n2.json"),
                                "SDO_LOGS_FILE": str(self.tmp.path / "n3.json")})
        self.store = Store(self.cfg.db_path)
        self.store.setup()
        self.reader_ = projects.Reader(self.store, owners=(OWNER,), opener=self.fake, now=self.clock, tz=timezone.utc)
        quiet = run.Runner(run.ALLOWED, lambda argv, timeout: (0, b"", b""))
        svc = ServicesCollector(self.store, quiet, ports_file=self.tmp.path / "none.json", ports_request=self.cfg.ports_request)
        self.app = build_app(self.cfg, services=svc, apps=support.quiet_apps(self.store, self.tmp.path), projects=self.reader_)
        self.app.auth.set_password("correct horse battery", iterations=1000)
        self.live = support.LiveServer(self.app)

    def tearDown(self):
        self.live.stop()
        super().tearDown()

    def cookie(self):
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        return r.getheader("Set-Cookie").split(";", 1)[0]

    def test_both_need_sign_in(self):
        for path in ("/api/projects", "/api/handovers", "/api/handovers?q=x"):
            r, _ = self.live.request("GET", path)
            self.assertEqual(r.status, 401, path)

    def test_answers_when_signed_in_and_masked(self):
        self.reader_.read()
        c = self.cookie()
        r, raw = self.live.request("GET", "/api/projects", cookie=c)
        self.assertEqual(r.status, 200)
        d = json.loads(raw)
        self.assertEqual([p["repo"] for p in d["projects"]], [K("alpha")])
        self.assertFalse(d["off"])
        r, raw = self.live.request("GET", "/api/handovers?q=design", cookie=c)
        self.assertEqual(r.status, 200)
        self.assertEqual(len(json.loads(raw)["handovers"]), 1)

    def test_off_state(self):
        self.app.projects = projects.Reader(self.store, owners=(), opener=self.fake)
        self.app.routes[("GET", "/api/projects")] = (lambda r: (200, self.app.projects.projects_view()), False)
        r, raw = self.live.request("GET", "/api/projects", cookie=self.cookie())
        self.assertTrue(json.loads(raw)["off"])

    def test_refresh_asks_for_a_reading_at_most_once_a_minute(self):
        c = self.cookie()
        self.reader_.read()
        self.assertFalse(self.reader_.refresh())               # read a moment ago
        self.clock.t += timedelta(minutes=2)
        self.assertTrue(self.reader_.refresh())
        for t in __import__("threading").enumerate():
            if t.name == "projects-refresh":
                t.join(5)
        self.assertEqual(self.live.request("POST", "/api/refresh", {}, cookie=c)[0].status, 200)

    def test_project_states_are_not_in_needs_a_look_alerts_or_agent_tools(self):
        from smartdevops import mcp
        c = self.cookie()

        def snapshot():
            _, ov = self.live.request("GET", "/api/overview", cookie=c)
            _, al = self.live.request("GET", "/api/alerts", cookie=c)
            o = json.loads(ov)
            tool = mcp.tool_needs_a_look(self.store, NOW)
            return json.dumps([o.get("attention"), o.get("status"), json.loads(al)["open"], json.loads(al)["counts"], tool], sort_keys=True)
        before = snapshot()
        self.reader_.read()
        self.assertTrue(self.rows("project"))
        self.assertEqual(snapshot(), before)
        for name in ("handbook.py", "alerts.py", "mcp.py", "collect_host.py"):
            text = (support.ROOT / "server" / "smartdevops" / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(?m)^\s*(from|import) .*\bprojects\b", name)


class MigrationAndConfigTests(unittest.TestCase):
    def test_migration_7_on_a_store_at_6_with_rows_and_on_a_new_store(self):
        files = store_mod.migration_files()
        self.assertEqual(files[-1][0], 7)
        tmp = support.TempDir()
        try:
            old = tmp.path / "old"
            old.mkdir()
            for v, p in files:
                if v <= 6:
                    shutil.copy(p, old / p.name)
            conn = store_mod.connect(tmp.path / "a.sqlite3")
            self.assertEqual(store_mod.migrate(conn, old), [1, 2, 3, 4, 5, 6])
            conn.execute("INSERT INTO settings (key, value) VALUES ('keep', 'me')")
            conn.execute("INSERT INTO settings (key, value) VALUES ('github_list', '{}')")
            conn.execute("INSERT INTO project (repo, private) VALUES ('alpha', 0)")
            conn.execute("INSERT INTO handover (repo, file) VALUES ('alpha', 'handover-2026-12-06.md')")
            conn.commit()
            self.assertEqual(store_mod.migrate(conn), [7])
            self.assertEqual(conn.execute("SELECT value FROM settings WHERE key = 'keep'").fetchone()[0], "me")
            self.assertIsNone(conn.execute("SELECT value FROM settings WHERE key = 'github_list'").fetchone())
            self.assertEqual(conn.execute("SELECT count(*) FROM project").fetchone()[0], 0)       # a cache, filled again by the next reading
            self.assertEqual(conn.execute("SELECT count(*) FROM handover").fetchone()[0], 0)
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(project)")],
                             ["repo", "owner", "private", "description", "default_branch", "pushed_at", "what", "units", "open_prs",
                              "unmerged", "etag", "details_at", "error"])
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(handover)")],
                             ["repo", "owner", "file", "date", "title", "sha", "sections", "prompt", "body"])
            # the same file name under two owners does not collide
            conn.execute("INSERT INTO handover (repo, owner, file) VALUES ('a/x', 'a', 'handover-2026-12-06.md')")
            conn.execute("INSERT INTO handover (repo, owner, file) VALUES ('b/x', 'b', 'handover-2026-12-06.md')")
            self.assertEqual(conn.execute("SELECT count(*) FROM handover").fetchone()[0], 2)
            conn.close()
            s = Store(tmp.path / "b.sqlite3")
            self.assertEqual(s.setup()[-1], 7)
            self.assertEqual(s.setup(), [])
        finally:
            tmp.cleanup()


class SettingsTests(unittest.TestCase):
    def load(self, **env):
        return config.load(env)

    def test_one_owner_works_as_in_proj_1(self):
        c = self.load(SDO_GITHUB_OWNER="owner-demo", SDO_GITHUB_TOKEN=TOKEN, SDO_GITHUB_DENY="a, b-c ,", SDO_GITHUB_INTERVAL="60")
        self.assertEqual(c.github_owners, ("owner-demo",))
        self.assertEqual(c.github_tokens, (("owner-demo", TOKEN),))
        self.assertEqual(c.github_token_names, (("owner-demo", "SDO_GITHUB_TOKEN"),))
        self.assertEqual((c.github_deny, c.github_interval), (("a", "b-c"), 300))
        self.assertEqual(self.load().github_owners, ())
        self.assertEqual(self.load().github_interval, 900)

    def test_two_owners_and_the_token_mapping(self):
        c = self.load(SDO_GITHUB_OWNER="owner-demo, DMCockpit", SDO_GITHUB_TOKEN=TOKEN, SDO_GITHUB_TOKEN_DMCOCKPIT=TOKEN2)
        self.assertEqual(c.github_owners, ("owner-demo", "DMCockpit"))
        self.assertEqual(dict(c.github_tokens), {"owner-demo": TOKEN, "DMCockpit": TOKEN2})
        self.assertEqual(dict(c.github_token_names), {"owner-demo": "SDO_GITHUB_TOKEN", "DMCockpit": "SDO_GITHUB_TOKEN_DMCOCKPIT"})
        # SDO_GITHUB_TOKEN is the first owner's only; the second owner without its own token reads public repositories
        c = self.load(SDO_GITHUB_OWNER="owner-demo,DMCockpit", SDO_GITHUB_TOKEN=TOKEN)
        self.assertEqual(dict(c.github_tokens), {"owner-demo": TOKEN})
        self.assertEqual(dict(c.github_token_names)["DMCockpit"], "SDO_GITHUB_TOKEN_DMCOCKPIT")

    def test_the_per_owner_token_wins_for_the_first_owner_too(self):
        c = self.load(SDO_GITHUB_OWNER="owner-demo", SDO_GITHUB_TOKEN=TOKEN, SDO_GITHUB_TOKEN_OWNER_DEMO=TOKEN2)
        self.assertEqual(c.github_tokens, (("owner-demo", TOKEN2),))
        self.assertEqual(c.github_token_names, (("owner-demo", "SDO_GITHUB_TOKEN_OWNER_DEMO"),))

    def test_odd_characters_in_a_login_become_underscores(self):
        self.assertEqual(config.token_setting("DMCockpit"), "SDO_GITHUB_TOKEN_DMCOCKPIT")
        self.assertEqual(config.token_setting("a-b"), "SDO_GITHUB_TOKEN_A_B")
        self.assertEqual(config.token_setting("octo_cat-1"), "SDO_GITHUB_TOKEN_OCTO_CAT_1")
        c = self.load(SDO_GITHUB_OWNER="x,a-b", SDO_GITHUB_TOKEN_A_B=TOKEN2)
        self.assertEqual(dict(c.github_tokens), {"a-b": TOKEN2})

    def test_two_logins_for_one_setting_refuse_to_start_and_name_only_variables(self):
        with self.assertRaises(config.ConfigError) as cm:
            self.load(SDO_GITHUB_OWNER="a-b,a_b", SDO_GITHUB_TOKEN_A_B=TOKEN)
        self.assertIn("SDO_GITHUB_TOKEN_A_B", str(cm.exception))
        self.assertNotIn(TOKEN, str(cm.exception))
        self.assertEqual(self.load(SDO_GITHUB_OWNER="a-b,A-B").github_owners, ("a-b",))        # the same login twice is one owner

    def test_the_deny_list_takes_both_forms_and_bad_values_are_refused(self):
        c = self.load(SDO_GITHUB_DENY="Secret, DMCockpit/old")
        self.assertEqual(c.github_deny, ("Secret", "DMCockpit/old"))
        for bad in ({"SDO_GITHUB_OWNER": "bad owner/x"}, {"SDO_GITHUB_OWNER": "ok,bad/x"}, {"SDO_GITHUB_DENY": "ok,../x"},
                    {"SDO_GITHUB_DENY": "a/b/c"}):
            with self.assertRaises(config.ConfigError):
                self.load(**bad)

    def test_no_token_in_repr(self):
        c = self.load(SDO_GITHUB_OWNER="owner-demo,other-org", SDO_GITHUB_TOKEN=TOKEN, SDO_GITHUB_TOKEN_OTHER_ORG=TOKEN2)
        for secret in (TOKEN, TOKEN2, "SECRETtoken", "SECONDtoken"):
            self.assertNotIn(secret, repr(c))
        self.assertNotIn(TOKEN, repr(projects.Reader(Store(":memory:") if False else None, owners=("a",), tokens={"a": TOKEN})))


class MultiOwnerBase(Base):
    """An account (token TOKEN) and an organization (token TOKEN2), both with a repository called `shared`."""
    NAMES = {OWNER: "SDO_GITHUB_TOKEN", OTHER: "SDO_GITHUB_TOKEN_OTHER_ORG"}

    def setUp(self):
        super().setUp()
        self.mine = [spec("alpha"), spec("shared", handovers={"handover-2026-12-06.md": "# Mine\n## Next step\nMy next.\n## Prompt\n```\nmine prompt\n```\n"})]
        self.org = [spec("dmcp", private=True, handovers={"handover-2026-12-06.md": "# Org\n## Next step\nOrg next with needle.\n## Prompt\n```\norg prompt\n```\n"}),
                    spec("shared", pushed="2026-12-05T10:00:00Z", handovers={"handover-2026-12-06.md": "# Other shared\n## Prompt\n```\nother shared prompt\n```\n"})]
        self.build_all()

    def build_all(self, token1=TOKEN, token2=TOKEN2, **kw):
        build(self.fake, self.mine, token=token1, owner=OWNER, kind="User", **kw.get("a", {}))
        build(self.fake, self.org, token=token2, owner=OTHER, kind="Organization", **kw.get("b", {}))

    def two(self, tokens=None, deny=(), **kw):
        tokens = {OWNER: TOKEN, OTHER: TOKEN2} if tokens is None else tokens
        return self.reader(owner=(OWNER, OTHER), tokens=tokens, token_names=self.NAMES, deny=deny, **kw)

    def calls_for(self, owner):
        return [c for c in self.fake.calls if "/%s" % owner in c[2] or c[2].startswith("/user/repos")]

    def keys(self, table="project"):
        return [r["repo"] for r in self.rows(table)]


class OwnerReadingTests(MultiOwnerBase):
    def test_account_with_a_token_and_organization_with_a_token(self):
        self.two().read()
        paths = [c[2] for c in self.fake.calls]
        self.assertIn("/users/%s" % OWNER, paths)
        self.assertIn("/users/%s" % OTHER, paths)
        self.assertIn("/user/repos?affiliation=owner&per_page=100", paths)
        self.assertIn("/orgs/%s/repos?per_page=100&type=all" % OTHER, paths)
        self.assertEqual(sorted(self.keys()), sorted([K("alpha"), K("shared"), K("dmcp", OTHER), K("shared", OTHER)]))

    def test_account_and_organization_without_a_token_read_public_repositories(self):
        build(self.fake, self.mine, owner=OWNER, kind="User")
        build(self.fake, self.org, owner=OTHER, kind="Organization")
        self.two(tokens={}).read()
        paths = [c[2] for c in self.fake.calls]
        self.assertIn("/users/%s/repos?per_page=100&type=owner" % OWNER, paths)
        self.assertIn("/orgs/%s/repos?per_page=100&type=public" % OTHER, paths)
        self.assertTrue(all("authorization" not in c[3] for c in self.fake.calls))
        self.assertEqual(len(self.keys()), 4)

    def test_each_owner_is_read_with_its_own_token_only(self):
        self.two().read()
        for method, host, path, hdr, timeout in self.fake.calls:
            theirs = "/%s" % OTHER in path
            self.assertEqual(hdr.get("authorization"), "Bearer " + (TOKEN2 if theirs else TOKEN), path)
            self.assertEqual((method, host, timeout), ("GET", "api.github.com", 5.0))
        self.assertTrue(any("/repos/%s/dmcp/" % OTHER in c[2] for c in self.fake.calls))

    def test_the_owner_type_is_learned_once_and_cached(self):
        r = self.two()
        r.read()
        self.assertEqual(sum(1 for c in self.fake.calls if c[2] == "/users/%s" % OTHER), 1)
        self.assertEqual(json.loads(self.store.get_setting("github_owner_types")), {OWNER: "User", OTHER: "Organization"})
        self.fake.calls.clear()
        self.clock.t += timedelta(minutes=15)
        r.read()
        self.assertFalse(any(c[2].startswith("/users/%s" % OTHER) and "/repos" not in c[2] for c in self.fake.calls))
        self.assertEqual([c[2] for c in self.fake.calls],
                         ["/user/repos?affiliation=owner&per_page=100", "/orgs/%s/repos?per_page=100&type=all" % OTHER])       # all 304

    def test_an_owner_that_does_not_exist_is_a_notice_for_that_owner_only(self):
        self.fake.routes.pop("/users/%s" % OTHER)
        v = self.two().read() and None
        r = self.two()
        r.read(force=True)
        view = r.projects_view()
        self.assertEqual([n["owner"] for n in view["notices"]], [OTHER])
        self.assertIn("HTTP 404", view["notices"][0]["text"])
        self.assertEqual(len(view["projects"]), 2)

    def test_pages_of_an_organization_are_followed(self):
        build(self.fake, self.org[:1], token=TOKEN2, owner=OTHER, kind="Organization")
        keys = ("name", "private", "description", "default_branch", "pushed_at", "fork", "archived")
        self.fake.add("/orgs/%s/repos?per_page=100&type=all" % OTHER, [{k: self.org[0][k] for k in keys}],
                      headers={"Link": '<https://api.github.com/orgs/%s/repos?page=2>; rel="next"' % OTHER})
        self.fake.add("/orgs/%s/repos?page=2" % OTHER, [{k: self.org[1][k] for k in keys}])
        self.two().read()
        self.assertEqual({k for k in self.keys() if k.startswith(OTHER)}, {K("dmcp", OTHER), K("shared", OTHER)})

    def test_forks_and_archived_of_an_organization_are_skipped(self):
        self.org += [spec("a-fork", fork=True), spec("old", archived=True)]
        self.build_all()
        self.two().read()
        self.assertEqual({k for k in self.keys() if k.startswith(OTHER)}, {K("dmcp", OTHER), K("shared", OTHER)})

    def test_a_token_of_another_account_does_not_bring_foreign_repositories_in(self):
        listing = [{"name": "mine", "owner": {"login": OWNER}, "private": False, "description": "", "default_branch": "main",
                    "pushed_at": "2026-12-06T10:00:00Z", "fork": False, "archived": False},
                   {"name": "foreign", "owner": {"login": "someone-else"}, "private": False, "description": "", "default_branch": "main",
                    "pushed_at": "2026-12-06T10:00:00Z", "fork": False, "archived": False}]
        build(self.fake, [spec("mine")], token=TOKEN, owner=OWNER)
        self.fake.add("/user/repos?affiliation=owner&per_page=100", listing)
        self.reader(token=TOKEN).read()
        self.assertEqual(self.keys(), [K("mine")])

    def test_the_same_name_under_two_owners_is_kept_apart_with_its_handover(self):
        self.two().read()
        self.assertEqual(sorted(self.keys("handover")), sorted([K("alpha"), K("shared"), K("dmcp", OTHER), K("shared", OTHER)]))
        v = self.two().handovers_view()
        by = {h["repo"]: h for h in v["handovers"]}
        self.assertEqual(by[K("shared")]["prompt"], "mine prompt")
        self.assertEqual(by[K("shared", OTHER)]["prompt"], "other shared prompt")
        self.assertEqual({h["file"] for h in v["handovers"]}, {"handover-2026-12-06.md"})        # one file name, four handovers
        self.assertEqual(len(v["handovers"]), 4)

    def test_an_owner_taken_out_of_the_settings_leaves_nothing_behind(self):
        self.two().read()
        r = self.reader(token=TOKEN)
        r.read()
        self.assertTrue(all(k.startswith(OWNER + "/") for k in self.keys()))
        self.assertTrue(all(k.startswith(OWNER + "/") for k in self.keys("handover")))
        self.assertEqual([k for k in json.loads(self.store.get_setting("github_list")) if not k.startswith(OWNER + "|")], [])
        self.assertEqual(json.loads(self.store.get_setting("github_owner_types")), {OWNER: "User"})

    def test_deny_list_by_name_for_any_owner_and_by_owner_and_name_for_one(self):
        r = self.two(deny=("shared",))                   # a bare name hides it under every owner
        r.read()
        self.assertEqual(sorted(self.keys()), sorted([K("alpha"), K("dmcp", OTHER)]))
        self.assertEqual(r.projects_view()["counts"]["hidden"], 2)
        r = self.two(deny=("Other-Org/SHARED",))         # owner/name, any case, hides only that one
        r.read(force=True)
        self.assertEqual(sorted(self.keys()), sorted([K("alpha"), K("shared"), K("dmcp", OTHER)]))
        self.assertEqual(r.projects_view()["counts"]["hidden"], 1)


class IsolationTests(MultiOwnerBase):
    def seeded(self):
        r = self.two()
        r.read()
        self.assertEqual(len(self.rows("project")), 4)
        self.fake.calls.clear()
        return r

    def break_org(self, **kw):
        self.fake.add("/orgs/%s/repos?per_page=100&type=all" % OTHER, None, **kw)

    def break_account(self, **kw):
        self.fake.add("/user/repos?affiliation=owner&per_page=100", None, **kw)

    def test_a_rejected_token_stops_that_owner_only(self):
        r = self.seeded()
        self.break_org(status=401)
        self.mine[0]["pushed_at"] = "2026-12-06T11:30:00Z"
        self.build_all(b={})
        self.break_org(status=401)
        self.clock.t += timedelta(minutes=15)
        r.read()
        v = r.projects_view()
        self.assertEqual(len(v["projects"]), 4)                                   # the organization's stored data stays
        self.assertEqual([n["owner"] for n in v["notices"]], [OTHER])
        n = v["notices"][0]
        self.assertEqual((n["kind"], n["setting"]), ("proj-token-rejected", "SDO_GITHUB_TOKEN_OTHER_ORG"))
        self.assertIn(OTHER, n["text"])
        self.assertIn("SDO_GITHUB_TOKEN_OTHER_ORG", n["text"])
        self.assertEqual({p["repo"]: p["pushed_at"] for p in self.rows("project")}[K("alpha")], "2026-12-06T11:30:00Z")        # alpha was read again
        mark = v["page_marks"][0]
        self.assertEqual(mark["guide"]["serious"]["level"], "soon")
        text = json.dumps(mark["guide"])
        self.assertIn(OTHER, text)
        self.assertIn("SDO_GITHUB_TOKEN_OTHER_ORG", text)
        self.assertNotIn("SDO_GITHUB_TOKEN\"", text)

    def test_the_first_owner_failing_leaves_the_second_owner_alone(self):
        r = self.seeded()
        self.break_account(status=401)
        self.clock.t += timedelta(minutes=15)
        r.read()
        v = r.projects_view()
        self.assertEqual([(n["owner"], n["setting"]) for n in v["notices"]], [(OWNER, "SDO_GITHUB_TOKEN")])
        self.assertTrue(any("/orgs/%s/" % OTHER in c[2] for c in self.fake.calls))       # the organization was still asked

    def test_a_rate_limit_is_tracked_per_token(self):
        r = self.seeded()
        reset = int((NOW + timedelta(minutes=140)).timestamp())
        self.break_org(status=403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)})
        self.clock.t += timedelta(minutes=15)
        self.assertTrue(r.read())
        v = r.projects_view()
        self.assertEqual([(n["kind"], n["owner"]) for n in v["notices"]], [("proj-rate-limit", OTHER)])
        at = github.reset_text(reset, timezone.utc)
        self.assertEqual(v["notices"][0]["text"], "GitHub rate limit for %s, resets %s" % (OTHER, at))
        self.assertIn("SDO_GITHUB_TOKEN_OTHER_ORG", json.dumps(v["page_marks"][0]["guide"]))
        self.fake.calls.clear()
        self.clock.t += timedelta(minutes=15)
        self.assertTrue(r.read())                                                  # the account is read; the organization waits
        self.assertTrue(self.fake.calls)
        self.assertFalse(any("/%s" % OTHER in c[2] for c in self.fake.calls))
        self.assertEqual([n["owner"] for n in r.projects_view()["notices"]], [OTHER])
        build(self.fake, self.org, token=TOKEN2, owner=OTHER, kind="Organization")
        self.clock.t = datetime.fromtimestamp(reset + 5, timezone.utc)
        self.assertTrue(r.read())
        self.assertEqual(r.projects_view()["notices"], [])

    def test_an_account_rate_limit_does_not_stop_the_organization(self):
        r = self.seeded()
        reset = int((NOW + timedelta(minutes=140)).timestamp())
        self.break_account(status=429, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)})
        self.org[0]["pushed_at"] = "2026-12-06T11:45:00Z"
        build(self.fake, self.org, token=TOKEN2, owner=OTHER, kind="Organization")
        self.clock.t += timedelta(minutes=15)
        r.read()
        self.assertEqual({p["repo"]: p["pushed_at"] for p in self.rows("project")}[K("dmcp", OTHER)], "2026-12-06T11:45:00Z")
        self.assertEqual([n["owner"] for n in r.projects_view()["notices"]], [OWNER])

    def test_a_timeout_or_no_network_for_one_owner(self):
        r = self.seeded()
        for error, reason in ((TimeoutError(), "timeout"), (urllib.error.URLError("Name or service not known"), "no network")):
            self.break_org(error=error)
            self.clock.t += timedelta(minutes=15)
            r.read()
            v = r.projects_view()
            self.assertEqual([n["text"] for n in v["notices"]], ["GitHub: %s (%s)" % (reason, OTHER)])
            self.assertEqual(v["page_marks"][0]["kind"], "proj-github-error")
            self.assertEqual(len(v["projects"]), 4)

    def test_both_notices_when_both_fail(self):
        r = self.seeded()
        self.break_org(status=401)
        self.break_account(error=TimeoutError())
        self.clock.t += timedelta(minutes=15)
        r.read()
        v = r.projects_view()
        self.assertEqual([(n["kind"], n["owner"]) for n in v["notices"]], [("proj-github-error", OWNER), ("proj-token-rejected", OTHER)])
        self.assertEqual(len(v["page_marks"]), 2)
        self.assertEqual(v["notice"]["text"], v["notices"][0]["text"])           # the old single notice is the first one
        self.assertEqual(len(v["projects"]), 4)
        self.assertEqual(len(r.handovers_view()["notices"]), 2)

    def test_one_failing_repository_of_one_owner_is_unchanged(self):
        self.fake.add("/repos/%s/dmcp/branches?per_page=100" % OTHER, None, status=500)
        r = self.two()
        r.read()
        by = {p["repo"]: p for p in r.projects_view()["projects"]}
        self.assertEqual(by[K("dmcp", OTHER)]["marks"][0]["kind"], "proj-github-error")
        self.assertEqual(by[K("alpha")]["state"], "proj-current")
        self.assertEqual(r.projects_view()["notices"], [])

    def test_every_request_is_a_get_to_api_github_com(self):
        self.break_org(status=401)
        self.two().read()
        self.assertGreater(len(self.fake.calls), 8)
        for method, host, path, hdr, timeout in self.fake.calls:
            self.assertEqual((method, host, timeout), ("GET", "api.github.com", 5.0), path)

    def test_no_token_anywhere(self):
        r = self.seeded()
        for kw in (dict(status=401), dict(status=500), dict(error=TimeoutError()),
                   dict(status=403, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1796567400"})):
            self.break_org(**kw)
            self.clock.t += timedelta(hours=3)
            r.read()
            blob = json.dumps(r.projects_view()) + json.dumps(r.handovers_view()) + self.dump() + "\n".join(self.logs) + repr(r)
            for secret in (TOKEN, TOKEN2, "SECRETtoken", "SECONDtoken"):
                self.assertNotIn(secret, blob)


class ExpiryTests(MultiOwnerBase):
    def notices(self, header, owner=OTHER):
        self.store.set_setting("github_status", "")           # every case starts from a first reading
        build(self.fake, self.org, token=TOKEN2, owner=OTHER, kind="Organization", expires=header)
        r = self.two()
        r.read()
        return r.projects_view()

    def test_header_present_and_near(self):
        v = self.notices("2026-12-14 10:00:00 UTC")
        self.assertEqual([(n["kind"], n["level"], n["owner"]) for n in v["notices"]], [("token-expires", "quiet", OTHER)])
        self.assertEqual(v["notices"][0]["text"], "Token of %s expires 14 Dec 2026 (SDO_GITHUB_TOKEN_OTHER_ORG)" % OTHER)
        self.assertIsNone(v["notice"])                                  # not a problem
        self.assertEqual(v["page_marks"], [])                           # no guide, no badge

    def test_the_boundary_is_14_days(self):
        self.assertEqual(len(self.notices("2026-12-20 00:00:00 UTC")["notices"]), 1)
        self.assertEqual(len(self.notices("2026-12-21 00:00:00 UTC")["notices"]), 0)
        self.assertEqual(len(self.notices("2026-12-01 00:00:00 UTC")["notices"]), 1)         # already past: still said

    def test_header_present_and_far(self):
        self.assertEqual(self.notices("2027-06-01 00:00:00 UTC")["notices"], [])

    def test_header_absent_and_unparsable(self):
        self.assertEqual(self.notices(None)["notices"], [])
        for bad in ("soon", "", "14/12/2026", "2026-13-45 00:00:00 UTC"):
            self.assertEqual(self.notices(bad)["notices"], [], bad)

    def test_it_changes_nothing_else_and_is_not_stored_for_an_owner_without_a_token(self):
        build(self.fake, self.mine, owner=OWNER, kind="User", expires="2026-12-10 00:00:00 UTC")
        build(self.fake, self.org, owner=OTHER, kind="Organization")
        r = self.two(tokens={})
        r.read()
        self.assertEqual(r.projects_view()["notices"], [])

    def test_a_rejected_token_hides_the_expiry_notice(self):
        build(self.fake, self.org, token=TOKEN2, owner=OTHER, kind="Organization", expires="2026-12-10 00:00:00 UTC")
        r = self.two()
        r.read()
        self.assertEqual([n["kind"] for n in r.projects_view()["notices"]], ["token-expires"])
        self.fake.add("/orgs/%s/repos?per_page=100&type=all" % OTHER, None, status=401)
        self.clock.t += timedelta(minutes=15)
        r.read()
        self.assertEqual([n["kind"] for n in r.projects_view()["notices"]], ["proj-token-rejected"])

    def test_the_expiry_is_seen_on_a_cycle_where_everything_is_304_too(self):
        v = self.notices("2026-12-10 00:00:00 UTC")
        self.assertEqual(len(v["notices"]), 1)
        self.fake.calls.clear()
        r = self.two()
        self.clock.t += timedelta(minutes=15)
        r.read()
        self.assertEqual(len(r.projects_view()["notices"]), 1)         # the carried date, not lost when nothing new was read


class MultiOwnerViewTests(MultiOwnerBase):
    def setUp(self):
        super().setUp()
        self.r = self.two()
        self.r.read()
        self.v = self.r.projects_view()
        self.by = {p["repo"]: p for p in self.v["projects"]}

    def test_rows_carry_owner_name_and_the_full_key(self):
        p = self.by[K("dmcp", OTHER)]
        self.assertEqual((p["repo"], p["repo"], p["owner"], p["name"], p["private"]), (K("dmcp", OTHER), K("dmcp", OTHER), OTHER, "dmcp", True))
        self.assertTrue(self.v["multi"])
        self.assertEqual(self.v["owners"], [OWNER, OTHER])
        self.assertEqual(self.v["tokens"], {"set": 2, "of": 2})
        self.assertEqual(len(self.v["projects"]), 4)

    def test_links_go_to_the_repository_of_its_own_owner(self):
        self.assertEqual(self.by[K("shared", OTHER)]["github"], "https://github.com/%s/shared" % OTHER)
        self.assertEqual(self.by[K("shared")]["github"], "https://github.com/%s/shared" % OWNER)
        self.assertEqual(self.by[K("dmcp", OTHER)]["latest"]["url"],
                         "https://github.com/%s/dmcp/blob/main/docs/handover/handover-2026-12-06.md" % OTHER)

    def test_guides_name_owner_and_name_only_with_several_owners(self):
        self.assertIn(K("dmcp", OTHER), json.dumps(self.by[K("dmcp", OTHER)]["marks"][0]["guide"]))
        one = self.reader(token=TOKEN)
        build(self.fake, [spec("alpha")], token=TOKEN)
        one.read(force=True)
        v = one.projects_view()
        self.assertFalse(v["multi"])
        self.assertNotIn(OWNER + "/", json.dumps(v["projects"][0]["marks"]))

    def test_handover_filter_list_search_and_the_full_key(self):
        v = self.r.handovers_view()
        self.assertEqual([(p["repo"], p["owner"], p["name"]) for p in v["projects"]],
                         sorted([(K("alpha"), OWNER, "alpha"), (K("shared"), OWNER, "shared"),
                                 (K("dmcp", OTHER), OTHER, "dmcp"), (K("shared", OTHER), OTHER, "shared")]))
        self.assertTrue(v["multi"])
        self.assertEqual([h["repo"] for h in self.r.handovers_view("q=needle")["handovers"]], [K("dmcp", OTHER)])
        self.assertEqual({h["repo"] for h in self.r.handovers_view("q=other-org")["handovers"]}, {K("dmcp", OTHER), K("shared", OTHER)})       # the owner matches
        one = self.r.handovers_view("repo=%s&file=handover-2026-12-06.md" % K("shared", OTHER).replace("/", "%2F"))["handovers"]
        self.assertEqual([h["repo"] for h in one if "body" in h], [K("shared", OTHER)])
        self.assertIn("Other shared", [h for h in one if "body" in h][0]["body"])
        bare = self.r.handovers_view("repo=shared&file=handover-2026-12-06.md")["handovers"]
        self.assertFalse(any("body" in h for h in bare))               # a bare name is not a key

    def test_the_hidden_count_covers_all_owners(self):
        r = self.two(deny=("shared", "OTHER-ORG/dmcp"))
        r.read(force=True)
        self.assertEqual(r.projects_view()["counts"]["hidden"], 3)
        self.assertEqual([p["repo"] for p in r.projects_view()["projects"]], [K("alpha")])

    def test_the_badge_counts_all_owners(self):
        self.assertEqual(self.v["counts"]["projects"], 4)
        self.assertEqual(self.v["counts"]["look_soon"], sum(1 for p in self.v["projects"] if p["state"] in projects.LOOK_SOON))

    def test_secrets_in_a_second_owner_handover_are_masked_too(self):
        self.org[0]["handovers"] = {"handover-2026-12-06.md": "# T\n## State\n- pasted %s\n## Prompt\n```\nuse %s\n```\n" % (TOKEN2, TOKEN2)}
        self.build_all()
        self.r.read(force=True)
        blob = self.dump() + json.dumps(self.r.projects_view()) + json.dumps(self.r.handovers_view("repo=%s&file=handover-2026-12-06.md" % K("dmcp", OTHER).replace("/", "%2F")))
        for secret in (TOKEN2, "SECONDtoken"):
            self.assertNotIn(secret, blob)


if __name__ == "__main__":
    unittest.main()

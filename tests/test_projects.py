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


def build(fake, repos, token="", page2=None):
    """Routes of a synthetic GitHub for the given repository specs."""
    listing = [{k: r[k] for k in ("name", "private", "description", "default_branch", "pushed_at", "fork", "archived")} for r in repos]
    path = "/user/repos?affiliation=owner&per_page=100" if token else "/users/%s/repos?per_page=100&type=owner" % OWNER
    fake.add(path, listing, etag='"%s"' % sha(json.dumps(listing)))
    for r in repos:
        base = "/repos/%s/%s" % (OWNER, r["name"])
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
        return projects.Reader(self.store, owner=owner, token=token, deny=deny, opener=self.fake, now=self.clock, tz=timezone.utc, **kw)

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
        self.assertEqual(self.fake.calls[0][2], "/user/repos?affiliation=owner&per_page=100")
        self.assertTrue(all(c[3].get("authorization") == "Bearer " + TOKEN for c in self.fake.calls))
        self.fake.calls.clear()
        build(self.fake, [spec("alpha")])
        self.reader().read(force=True)
        self.assertEqual(self.fake.calls[0][2], "/users/%s/repos?per_page=100&type=owner" % OWNER)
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
        self.assertEqual([p["repo"] for p in self.rows("project")], ["alpha", "beta"])
        v = r.projects_view()
        self.assertEqual(v["counts"]["hidden"], 1)
        self.assertEqual([p["repo"] for p in v["projects"]], ["alpha", "beta"])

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
        self.assertEqual([p["repo"] for p in self.rows("project")], ["alpha"])
        self.assertEqual({h["repo"] for h in self.rows("handover")}, {"alpha"})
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
        self.assertEqual({p["repo"] for p in self.rows("project")}, {"alpha", "beta"})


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
        v = {p["repo"]: p for p in r.projects_view()["projects"]}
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
        self.by = {p["repo"]: p for p in self.v["projects"]}

    def test_states_pills_and_counts(self):
        self.assertEqual({k: p["state"] for k, p in self.by.items()},
                         {"alpha": "proj-current", "beta": "proj-unmerged", "gamma": "proj-no-handover", "delta": "proj-quiet"})
        self.assertEqual(self.by["delta"]["pill"], {"label": "quiet 37 days", "level": "info"})
        self.assertEqual(self.by["beta"]["pill"], {"label": "unmerged work", "level": "soon"})
        self.assertEqual(self.v["counts"], {"projects": 4, "current": 1, "look_soon": 2, "hidden": 0, "branches": 1})
        self.assertEqual([p["repo"] for p in self.v["projects"]], ["alpha", "beta", "gamma", "delta"])      # newest push first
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
        latest = {(h["repo"], h["file"]) for h in v["handovers"] if h["latest"]}
        self.assertEqual(latest, {("alpha", "handover-2026-12-06.md"), ("beta", "handover-2026-12-03.md"), ("delta", "handover-2026-10-30.md")})
        self.assertEqual(v["projects"], ["alpha", "beta", "delta", "gamma"])
        found = self.r.handovers_view("q=needle")["handovers"]
        self.assertEqual([(h["repo"], h["file"]) for h in found], [("alpha", "handover-2026-12-03.md")])
        self.assertEqual(self.r.handovers_view("q=zzzz-none")["handovers"], [])
        self.assertTrue(all("body" not in h for h in v["handovers"]))
        one = self.r.handovers_view("repo=alpha&file=handover-2026-12-03.md")["handovers"]
        self.assertIn("needle here", [h for h in one if "body" in h][0]["body"])

    def test_unmerged_project_with_an_older_handover_gets_the_note(self):
        notes = {(h["repo"], h["file"]): h.get("note") for h in self.r.handovers_view()["handovers"]}
        self.assertIsNone(notes[("alpha", "handover-2026-12-06.md")])
        self.assertIn("unit/x", notes[("beta", "handover-2026-12-03.md")] or "")

    def test_secret_in_a_handover_never_reaches_the_store_or_the_apis(self):
        text = ("# T\n## State\n- pasted %s here\n- DB_PASSWORD=%s\n## Next step\nSDO_GITHUB_TOKEN=%s\n## Prompt\n```\nuse %s now\n```\n"
                % (TOKEN, LEAK, TOKEN, TOKEN))
        self.specs[0] = spec("alpha", handovers={"handover-2026-12-06.md": text}, claude="# R\n\ndescription with password=%s\n" % LEAK)
        build(self.fake, self.specs)
        self.r.read(force=True)
        blob = self.dump() + json.dumps(self.r.projects_view()) + json.dumps(self.r.handovers_view("repo=alpha&file=handover-2026-12-06.md"))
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
        self.reader_ = projects.Reader(self.store, owner=OWNER, opener=self.fake, now=self.clock, tz=timezone.utc)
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
        self.assertEqual([p["repo"] for p in d["projects"]], ["alpha"])
        self.assertFalse(d["off"])
        r, raw = self.live.request("GET", "/api/handovers?q=design", cookie=c)
        self.assertEqual(r.status, 200)
        self.assertEqual(len(json.loads(raw)["handovers"]), 1)

    def test_off_state(self):
        self.app.projects = projects.Reader(self.store, owner="", opener=self.fake)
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
    def test_migration_6_on_a_store_at_5_and_on_a_new_store(self):
        files = store_mod.migration_files()
        self.assertEqual(files[-1][0], 6)
        tmp = support.TempDir()
        try:
            old = tmp.path / "old"
            old.mkdir()
            for v, p in files:
                if v <= 5:
                    shutil.copy(p, old / p.name)
            conn = store_mod.connect(tmp.path / "a.sqlite3")
            self.assertEqual(store_mod.migrate(conn, old), [1, 2, 3, 4, 5])
            conn.execute("INSERT INTO settings (key, value) VALUES ('keep', 'me')")
            conn.commit()
            self.assertEqual(store_mod.migrate(conn), [6])
            self.assertEqual(conn.execute("SELECT value FROM settings WHERE key = 'keep'").fetchone()[0], "me")
            cols = [r[1] for r in conn.execute("PRAGMA table_info(project)")]
            self.assertEqual(cols, ["repo", "private", "description", "default_branch", "pushed_at", "what", "units", "open_prs",
                                    "unmerged", "etag", "details_at", "error"])
            self.assertEqual([r[1] for r in conn.execute("PRAGMA table_info(handover)")],
                             ["repo", "file", "date", "title", "sha", "sections", "prompt", "body"])
            conn.close()
            s = Store(tmp.path / "b.sqlite3")
            self.assertEqual(s.setup()[-1], 6)
            self.assertEqual(s.setup(), [])
        finally:
            tmp.cleanup()

    def test_settings(self):
        c = config.load({"SDO_GITHUB_OWNER": "owner-demo", "SDO_GITHUB_TOKEN": TOKEN, "SDO_GITHUB_DENY": "a, b-c ,", "SDO_GITHUB_INTERVAL": "60"})
        self.assertEqual((c.github_owner, c.github_deny, c.github_interval), ("owner-demo", ("a", "b-c"), 300))
        self.assertEqual(config.load({}).github_interval, 900)
        self.assertEqual(config.load({}).github_owner, "")
        for bad in ({"SDO_GITHUB_OWNER": "bad owner/x"}, {"SDO_GITHUB_DENY": "ok,../x"}):
            with self.assertRaises(config.ConfigError):
                config.load(bad)


if __name__ == "__main__":
    unittest.main()

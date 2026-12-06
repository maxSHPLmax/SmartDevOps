# Unit PROJ-1: Projects, Where to continue and Handovers, read from GitHub

**Status: approved for build** (owner: "Approve both, please implement", 6 Dec 2026; D132 to D138)

Depends on: NAV-1 (merged into `main`; the owner merges it first)
Kind: server (GitHub reader, parser, store, APIs), front end (three pages), guidance texts, deploy settings
Migration: yes (0006)
Branch: unit/proj-1
Build record: D140 (in `decisions-2.md`)

## Why
The owner closes Claude chats and wants to continue from scratch: see every project, where it stands, its latest handover and the prompt to paste. Decisions D132 to D138, mocks `15-projects.html` (Projects, Where to continue) and `17-handovers.html` (Handovers); the menu is mock 16 (NAV-1). In mock 15 the old left menu and the "Handovers 9" tab are placeholders: the real menu and tabs are NAV-1's.

## Reads first
- `CLAUDE.md`; D101, D102 (outbound call and secret handling), D121 to D125 (guide shape, plain words, marks), D132 to D138.
- Mocks 15, 16, 17.
- `alerts.py` (`telegram_send`: a safe outbound call without redirects, short reasons without the URL; `Engine.start`: a background thread), `config.py` (secrets with `repr=False`), `mask.py`, `store.py` and `migrations/`, `__main__.py` (collectors, routes, refresh), `guide.py` and `marks.py` (kinds, `WORDS`, mark panels), `web/guide.js`, `web/tabs.js`, `web/services.js` (a page with sub-routes), `web/alerts.js`, `deploy/smartdevops.env.example`.

## Rules
1. **Settings** (D134, D135), in the env file, all optional:
   - `SDO_GITHUB_OWNER` (account login; empty means the Projects pages are off and say "Projects off: no GitHub owner set");
   - `SDO_GITHUB_TOKEN` (read-only, kept out of `repr`, masked everywhere, never in a log, error text, store row or page);
   - `SDO_GITHUB_DENY` (comma-separated repository names to hide);
   - `SDO_GITHUB_INTERVAL` (seconds, default 900, minimum 300).
2. **Outbound call** (D133). A new module `github.py` with one function that does a GET to `https://api.github.com/...` with a 5 s timeout, no redirects, at most 1 MiB read, a fixed `Accept` and `User-Agent` of `SmartDevOps` (nothing about the owner or the Pi), the token as a bearer header only when set, and `If-None-Match` with the stored ETag. The host is fixed in code; no other host is ever called, and no method other than GET exists. Errors are kept as short reasons without the URL or token ("HTTP 401", "HTTP 403 rate limit, resets 14:20", "timeout", "no network"). A fake opener is injected in tests; no test touches the network.
3. **Finding projects** (D134). With a token: `GET /user/repos?affiliation=owner&per_page=100` (pages followed up to 5); without: `GET /users/<owner>/repos`. Forks, archived repositories and names in the deny-list are skipped. Per repository the board keeps name, visibility, description, default branch and `pushed_at`.
4. **What is read per repository** (D136), only when `pushed_at` changed, the stored data is older than 6 hours, or the owner pressed Refresh:
   - `CLAUDE.md` (first heading and first paragraph, at most 300 characters, as "what it is");
   - `docs/handover/` listing, then each handover file not yet stored under its `sha` (newest 30 files, each at most 64 KiB);
   - `docs/inception/queue.md` (count of unit lines, as "units");
   - branches named `unit/*` (at most 10), each compared with the default branch (`ahead_by` > 0 means unmerged work), and the number of open pull requests.
   A missing file or folder (HTTP 404) is a normal answer, not an error. Nothing else is read.
5. **Rate limit.** On HTTP 403 or 429 with no requests left, stop until the reset time and show "GitHub rate limit, resets HH:MM" on the page. 304 answers cost nothing and are used wherever an ETag exists.
6. **Masking** (D136). Every text is passed through `mask.py` before it is stored, and masked again when sent to a page or an agent. A test feeds a handover with a token-like string and an `.env`-style line and asserts neither reaches the store, `/api/projects` or `/api/handovers`.
7. **Handover parsing.** Date from the file name `handover-YYYY-MM-DD` (a suffix such as `-b` is allowed; a file that does not match is listed with its commit date and no title). Title is the first `# ` heading. Sections by `## ` headings: State, Decisions (a heading starting "Decisions"), Open items, Next step, and the prompt: the first fenced block under a heading that starts "Prompt". A missing section shows "not in this handover" and breaks nothing. The raw text is kept (masked) for the "Open on GitHub" link target and for search; the page shows the parsed sections, and the full text under a "Show full text" fold.
8. **Project state** (D137), first match wins, each with a guide in the GUIDE-1b shape (`serious`, `seen`, `means`, `check`, `fix`, plain words, no title repeated as the explanation):
   - `proj-unmerged` (look soon): a `unit/*` branch is ahead of the default branch;
   - `proj-handover-old` (look soon): the newest handover is more than 1 day older than `pushed_at`;
   - `proj-no-handover` (look soon): no file in `docs/handover/`;
   - `proj-quiet` (for information): no push for 30 days or more;
   - `proj-current` (usually fine): everything else.
   Also kinds for `proj-github-error` (the read failed, with the short reason), `proj-rate-limit` and `proj-token-rejected` (HTTP 401: "GitHub does not accept the token"). Commands in these guides run on the owner's PC: they carry a "run on your PC" marker (PowerShell, `git` read-only commands only, such as `git branch -r --no-merged main`), never `sudo` and never a command that changes anything. D114's quoting applies to every value.
9. **Not in the alerts** (D137). Project states are not added to `handbook.attention_items`, the overview's "Needs a look", the Alerts page, the agent tools or any Telegram message. The Projects group badge (NAV-1's hook) counts projects whose state is look soon.
10. **Store** (migration `0006_projects.sql`): `project (repo PRIMARY KEY, private, description, default_branch, pushed_at, what, units, open_prs, unmerged TEXT, etag, details_at, error)` and `handover (repo, file, date, title, sha, sections TEXT, prompt, body, PRIMARY KEY (repo, file))`. Repositories that disappear from the account, or enter the deny-list, are deleted from the tables on the next read. The thread starts 60 s after start, then runs every `SDO_GITHUB_INTERVAL`; a Refresh button press (`/api/refresh`) also triggers a read when the last one is older than 60 s.
11. **APIs** (signed in, GET, JSON): `/api/projects` (tiles, rows with state, pill, guide marks, "off" or "rate limit" notice, read time) and `/api/handovers` (list with project, date, title, latest flag, and per handover the parsed sections and the prompt). The detail of one handover comes from the same answer or a query parameter, builder's choice (record it in D140).
12. **Pages** (D138), as the mocks, in the group Projects:
    - `#/projects` (mock 15): tiles, project table, detail pane with the verdict box, State / Open items / Next step, "Continue from scratch" with the prompt and **Copy prompt**; a phone list as in the mock; a note "Hidden by you: n repositories" when the deny-list hides some;
    - `#/projects/continue` (mock 15, second tab): each project's Next step, newest activity first;
    - `#/projects/handovers` (mock 17): project filter, search over the handovers read, list and reading pane, "latest" marking, the "look soon" note when an `unmerged` project's newest handover is older than its branch; on a phone the list and the reading view are separate screens with a back button.
    The group tabs for these pages are NAV-1's: register the three pages in the group `projects`; the group appears now.
    "Open on GitHub ↗" links go to `https://github.com/<owner>/<repo>/blob/<default>/docs/handover/<file>` and open in a new tab with `rel="noopener noreferrer"`; this is a link only, the board does not fetch it.
13. **Copy** uses the clipboard API with the fallback `guide.js` already has; no inline handlers; no outside script.
14. **Deploy.** `deploy/smartdevops.env.example` gets the four settings, commented, with how to create a fine-grained token (Contents: read, Metadata: read, only the chosen repositories). `install.sh` and the service sandbox need to allow the outbound HTTPS call to `api.github.com`: check how Telegram already passes and change nothing that is not needed. `README.md` gets the setup steps, for the owner's PC (PowerShell) and for the Pi (bash), as CLAUDE.md requires.

## Acceptance criteria
1. Reader with a fake opener: repository list (with and without a token), forks and archived skipped, deny-list, 404 on a missing handover folder, 401, rate limit with reset time, timeout; the token never appears in a reason, a log line, the store or any API answer.
2. Calls: only GET and only `api.github.com` (a test asserts the host and method of every request made, and that a redirect is not followed).
3. Parser: handovers from this repository (`docs/handover/handover-2026-12-06.md` as a fixture copy with synthetic content), a handover with missing sections, a name with a suffix, a file with no matching name, a handover with a token-like string (masked).
4. State rules: one test per state, plus priority (unmerged before old handover) and the 30-day boundary.
5. A cycle with unchanged `pushed_at` and an ETag makes no content calls (counted on the fake).
6. Not in alerts: `attention_items`, the overview and `needs_a_look` are identical with and without project data.
7. Migration 0006 on a store at 0005 and on a new store; removal of a vanished repository.
8. `/api/projects` and `/api/handovers` need sign-in; off state without an owner setting; rate-limit state; masking test (rule 6).
9. Guide coverage: every `proj-*` kind has the full guide shape; a test scans the kinds the code can raise.
10. Pages at 1280 px and 390 px, light and dark, with synthetic data: project selected, Copy prompt works, the Handovers filter and search work, the phone list-to-reading flow works, no console errors, no horizontal overflow.
11. All earlier tests pass; `test_frontend.py` parses the new modules.
12. On the Pi (owner checks): the owner and a token in the env file, a restart, the Projects page lists the repositories (private ones too), SmartDevOps shows its handover of 6 Dec, Copy prompt gives the prompt, and a wrong token shows "GitHub does not accept the token" with its guide.
13. Docs: `README.md`, `docs/architecture.md` (the GitHub reader, the second outbound call), build record D140.

## May touch
New: `server/smartdevops/github.py`, `server/smartdevops/projects.py` (parser, state rules, view), `server/smartdevops/migrations/0006_projects.sql`, `web/projects.js`, `tests/test_projects.py`, `tests/test_github.py`.
Changed: `config.py` (four settings), `__main__.py` (thread, routes, refresh), `guide.py` and `marks.py` (the `proj-*` kinds and their words), `web/pages.js` and the NAV-1 group registry (three pages), `web/index.html`, `web/app.css`, `web/guide.js` only for a "run on your PC" marker, `tests/test_guide.py`, `tests/test_frontend.py`, `deploy/smartdevops.env.example`, `deploy/install.sh` (only if needed), `README.md`, `docs/architecture.md`, the D140 row, "Open questions" here.

## Left out
- Decision search and reading decision logs (D138).
- Uncommitted or unpushed state; anything from `D:\Projects` or any PC folder; a PC scanner.
- Any write to GitHub; webhooks; reading other files than rule 4 lists.
- Project states in the overview, the Alerts page, the agent tools or Telegram.
- Briefs, mocks and other documents (Documents holds the Handbook only).
- Changing a project, starting a chat or running any command from the board.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

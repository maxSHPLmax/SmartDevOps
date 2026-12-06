# Unit NAV-1: the menu in four groups

**Status: approved for build** (owner: "Approve both, please implement", 6 Dec 2026; D130, D131)

Depends on: none (`main`)
Kind: front end (shell and navigation); one small server addition for badge counts if the overview payload lacks them
Migration: no
Branch: unit/nav-1
Build record: D139 (in `decisions-2.md`)

## Why
The rail has ten entries, and on a phone half of them hide behind "More". The owner asked for groups: Infrastructure, Projects, Alerts, Documents. Decisions D130 and D131, mock `docs/inception/mocks/16-navigation.html`.

## Reads first
- `CLAUDE.md`; D30, D130, D131.
- Mock 16 (wide, phone, both themes).
- `web/index.html` (the `nav.rail`, `hide-s` / `only-s` classes, the `logs-badge`), `web/app.js` (`route`, `show`, the `data-page` highlight), `web/pages.js` (the registry and the `more` page), `web/tabs.js` and `web/services.js` (a page with its own inner tabs), `web/app.css` (rail and phone bar), `tests/test_frontend.py`.
- `/api/overview` payload (how "Needs a look" counts are available per area) and how `logs-badge` is filled.

## Rules
1. **Groups** (D130). A fixed registry in the front end, one place (`web/pages.js` or a new `web/groups.js`):
   - `infra`: overview, services, databases, apps, network, host, logs;
   - `projects`: projects, continue, handovers (these pages arrive in PROJ-1; until then the group has no pages and is **not shown**, D131);
   - `alerts`: alerts;
   - `docs`: handbook.
   Every page in `pages` belongs to exactly one group; a test checks this.
2. **Rail** (D131). `nav.rail` shows one entry per visible group (icon, label, optional count badge). The old per-page entries leave the rail. The group of the open page is highlighted, also when the page is opened by a link or after a reload.
3. **Page tabs.** Under the header a tab row lists the pages of the active group, as in mock 16; the open page is marked. Each tab is a normal link to the page's existing address (`#/services`, `#/alerts`, ...). A page that already has inner tabs (Services: timers, and so on) keeps them below its title; the group tabs and the inner tabs are two separate rows.
4. **Addresses.** Every existing hash address works unchanged. `#/more` (the "More" page) is removed; opening it goes to the overview. `#/` stays the overview.
5. **Badges.**
   - Page tab badge: the count of "Needs a look" items of that page's area, where the board already has it (Logs keeps its badge; add Services, Apps, Databases, Network and Host only if the overview payload already carries a per-area count; otherwise leave them out and write the gap under "Open questions").
   - Group badge: the sum for its pages. Alerts shows the number of open **problems** (level `bad`) from `/api/alerts`, in the red style of mock 16. Hidden when zero.
   - The Projects group takes a count from PROJ-1; NAV-1 only leaves the hook (a function that returns `null` while the page does not exist).
6. **Phone** (below the existing narrow breakpoint). The four groups form the bottom bar (visible groups only); the page tabs scroll sideways at the top of the page. No `hide-s`, `only-s` or "More" entry remains. The tab row has no scrollbar and the open tab scrolls into view.
7. **Look** as D30 and mock 16: same colours, light and dark, no new fonts or libraries. Plain JavaScript, delegated clicks via `data-act`, no inline handlers (strict CSP).
8. **Keyboard and screen readers:** the rail has `aria-label="Sections"`, the tab row `aria-label="Pages"`, the active entries `aria-current="page"`.
9. Nothing changes in what any page shows or reads. No new API except an optional per-area count if needed (rule 5), read-only.

## Acceptance criteria
1. At 1280 px: four group entries in the rail (Projects absent until PROJ-1), page tabs under the header, the right group and tab marked on each of the ten pages, also after a reload and from a direct link.
2. At 390 px: four (later) groups at the bottom, tabs scroll sideways, no "More", no horizontal page overflow, no console errors; checked in light and dark with synthetic data.
3. Every old address opens its page; `#/more` opens the overview.
4. A test checks that every page in the registry is in exactly one group, that no group lists a missing page, and that `index.html` has no inline handler.
5. `test_frontend.py` parses every module as an ES module (as today) and passes; all earlier tests pass.
6. Badges: the Alerts group count equals the problems in the alerts payload; zero hides the badge.
7. Docs: `README.md` (one line on the groups), `docs/architecture.md` (the registry), build record D139.

## May touch
Changed: `web/index.html`, `web/app.js`, `web/pages.js`, `web/app.css`, `web/overview.js` or `web/logs.js` only if the badge hook needs it, `tests/test_frontend.py`, `README.md`, `docs/architecture.md`, the D139 row, "Open questions" here.
New (if the builder prefers it): `web/groups.js`.
Server: only `server/smartdevops/__main__.py` or `handbook.py` if rule 5 needs a per-area count (read-only, with a test).

## Left out
- The Projects pages and any GitHub reading (PROJ-1).
- A "Home" outside the groups; a search box; drag to reorder; user-chosen groups.
- Changes to any page's content, tables or guidance.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

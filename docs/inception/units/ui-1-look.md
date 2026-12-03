# Unit UI-1: the DMCockpit look on every page

**Status: approved for build** (owner: "please implement UI-1", 3 Dec 2026; mock 03 approved, D30)

Depends on: S0, S1, S2 (and the fix branch `unit/s2-check-fix`)
Kind: front end only
Migration: no
Branch: unit/ui-1-look
Build record: D31

## Reads first
- `CLAUDE.md`; decision D30; mock `docs/inception/mocks/03-look-dmcockpit.html` (approved).
- The current front end: `web/index.html`, `app.css`, `app.js`, `pages.js`, `overview.js`, `services.js`, `util.js`, `dom.js`, `signin.html`.

## Rules
1. Tokens and look from mock 03 (DMCockpit look A): light grey page, white panels, 13 px text, 6 px panel corners, 3 to 4 px controls, light and dark theme (the theme button and the saved choice stay as they are).
2. Shell: top bar (logo, host chip, snapshot age, Refresh, theme) and an icon rail with labels; under 760 px the rail becomes the bottom bar. Breadcrumb line and page title as in the mock.
3. Shared table component (`web/table.js`): header with separators, fixed layout with ellipsis; a **Columns** menu to show or hide columns (the first column always shown) and "Reset columns and widths"; widths changed by dragging a header edge; order changed by dragging a header. The choice is kept per table in `localStorage` (key `sdo.cols.<table>`); no server change. Keyboard: the Columns menu works with Tab, Space and Escape.
4. Shared folder tabs with counts and an optional "!" mark, and view buttons above them, as in the mock. The tab in use is part of the URL hash (`#/services/timers`), so Back and a reload keep it.
5. Services page: view buttons All services, Problems, Yours, System; tabs Services, Timers and cron, Ports. Services table columns: Service, Description, State, Since, Restarts 24 h, Memory, Runs as, Listens on (Memory and Runs as hidden by default). Detail panel on the right, below the table under 1320 px. Ports tab: one row per listening socket from the existing `/api/services` data (scope, port, address, service, published as, process); if the API lacks a field, the builder writes it under "Open questions" instead of changing the server.
6. Overview page: same tokens, panels and tiles; no change of content.
7. Phone (375 px): cards instead of tables, as in the mock; the Columns menu is hidden.
8. Strict CSP stays: no inline style attributes from the server, widths set through CSSOM, no inline handlers, delegated `data-act` clicks.

## Acceptance criteria
1. Every page matches mock 03 at 1280 px and 375 px, light and dark.
2. Columns shown, widths and order survive a reload; Reset brings back the defaults.
3. No console errors; CSP headers unchanged; all existing tests pass.
4. A small test checks that `web/` holds no inline handler and no `innerHTML`.
5. Docs: `docs/architecture.md` (front end section), build record D31.

## May touch
`web/`, `tests/` (front-end checks only), `docs/architecture.md`, the D31 row in `docs/inception/decisions.md`, the "Open questions" section of this brief.

## Left out
New data or API changes; pages of S3 to S6 (they use the new components when built).

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

- **Q-UI1-1 (open, for the owner):** the Ports tab is built from each unit's `listens` in `/api/services`. That data has no process name (the column in mock 03) and leaves out sockets whose owner is not a known service unit. Showing them needs a server change: pass `process` and the sockets without a unit from `ports.json` through `/api/services`. Not done in UI-1 (front end only). Suggested as a small follow-up in S5 (network) or a fix unit.

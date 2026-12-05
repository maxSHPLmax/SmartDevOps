# Unit GUIDE-1: what to do for each "Needs a look" item, with Copy

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: ALERT-1 (merged into `main`)
Kind: server (item kinds, guidance texts) and front end
Migration: no
Branch: unit/guide-1
Build record: D119 (in `decisions-2.md`)

## Why
The owner sees problems and warnings but not what to do about them. Decisions D110 to D117, mock `docs/inception/mocks/13-what-to-do.html`.

## Reads first
- `CLAUDE.md`; decisions D110 to D117 (`decisions-2.md`).
- Mock 13.
- Every `attention` function: `collect_host.py`, `collect_services.py`, `collect_databases.py`, `collect_apps.py` (`app_problems`), `collect_network.py`, `collect_logs.py`; `handbook.attention_items`; `alerts.py` (`view`); `mcp.py` (`tool_needs_a_look`); `web/overview.js` (`attentionCard`), `web/alerts.js`.

## Rules
1. **Kinds** (D113): each attention item gets `kind` (a fixed string) and `subject` (a dict of the details the guidance needs: for example `{"unit": "x.service"}`, `{"app": .., "port": ..}`, `{"db": .., "path": .., "folder": ..}`). Field names must not look like secrets (no `key`, `token`, `pass`; masking would hide them). The kinds, at least: `unit-failed`, `backup-failed`, `backup-old`, `backup-not-run`, `disk-unreadable`, `disk-full`, `temperature`, `memory`, `throttling-now`, `throttling-boot`, `unit-restarts`, `db-new`, `db-missing`, `db-cannot-read`, `db-integrity`, `db-backup-folder`, `db-no-backup`, `db-backup-old`, `app-health`, `app-not-restarted`, `app-restarts`, `net-new-public`, `net-quick-tunnel`, `net-bypass`, `net-tunnel-down`, `net-outside-not-seen`, `logs-app-errors`, `kernel-power`, `kernel-oom`. The builder adds a kind wherever an item is raised that this list misses, and says so in the build record.
2. **Guidance** (D111, D112): new `server/smartdevops/guide.py` with `guide(item) -> {"means": str, "check": [{"cmd", "note"}], "fix": [{"cmd", "note", "changes": bool}], "caution": str | None, "page": str}` or None. Texts follow mock 13: short, plain, the owner's names filled in. Where no command can fix it (code or settings of an app), `fix` holds a note without `cmd`. Examples: failed unit (journal, then `systemctl start` / `reset-failed`), LAN bypass (`ss` for LAN connections, caution about LAN devices, bind to 127.0.0.1 in the app's settings), not restarted since deploy (`systemctl restart`), health 404 (`curl` the port, `health <app> /path` or `off` in `apps.conf`), quick tunnel (decide; `systemctl disable --now cloudflared` if not wanted, or mute), backup not run (find the timer or cron line), disk full (`du` on the largest folders), under-voltage (power supply and cable), out-of-memory (`journalctl -k` and the service that was killed).
3. **Safe commands** (D114): every value in a command goes through `shlex.quote`; values come only from what the board read (unit names, ports, paths, app names). A fix that changes the Pi is marked `changes: true` and starts with `sudo`. A test feeds a unit name with spaces, quotes and `;` and checks the command stays one quoted argument.
4. **Where it shows** (D115): `/api/overview` attention items carry `kind`, `subject` and `guide`; the overview's "Needs a look" items open and close on click as in mock 13 (one open at a time is fine), with a Copy button per command (Clipboard API), "Pi" in front of each command and "changes the Pi" on fixes that do. The Alerts page table gets the same opening row. The `needs_a_look` MCP tool adds `guide` to each item.
5. **No guidance** (D116): `guide()` returns None for an unknown kind; the page shows "No guidance yet for this item" and a link to the item's page. A test raises every kind (synthetic inputs to each attention function) and asserts each has guidance.
6. Every earlier rule stays: read-only; masked (guidance passes `mask_obj` like every answer); no real host data in tests.

## Acceptance criteria
1. Every attention item from every area has `kind` and `subject`; no field name is masked.
2. Every kind has guidance with at least `means` and one of `check` or `fix`; texts hold the item's own names.
3. Shell quoting test as in rule 3; fixes that change the Pi are marked and use `sudo`.
4. `/api/overview`, `/api/alerts` and the `needs_a_look` tool carry the guidance; `find_unmasked` finds nothing.
5. Page checked at 1280 px and 390 px: open and close, Copy works, "changes the Pi" shown.
6. All earlier tests pass.
7. On the Pi (owner checks): each current item opens with guidance that fits it.
8. Docs: `README.md`, `docs/architecture.md`, build record D119.

## May touch
New: `server/smartdevops/guide.py`, `tests/test_guide.py`. Changed: the six collectors' attention functions (and `collect_apps.app_problems`), `handbook.py` only if needed, `alerts.py` (`view`), `mcp.py`, `__main__.py` (overview payload), `web/overview.js`, `web/alerts.js`, `web/app.css`, tests of the touched modules, `README.md`, `docs/architecture.md`, the D119 row, "Open questions" here.

## Left out
Running commands from the board; AI-written advice; editing settings files from the board; per-item notes written by the owner.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

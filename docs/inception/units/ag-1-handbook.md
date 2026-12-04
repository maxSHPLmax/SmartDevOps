# Unit AG-1: infrastructure handbook

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: S0 to S6c (merged into `main`)
Kind: server (builder over the existing snapshots) and front end
Migration: none (nothing is stored)
Branch: unit/ag-1-handbook
Build record: D85

## Why
D27: SmartDevOps is also the memory of the Pi for agents. When the owner starts a new app, an agent should get correct, current facts: what runs, which ports are free, how apps are set up here. D29: the handbook first, live access (AG-2) later. Decisions D76 to D84, mock `docs/inception/mocks/10-handbook.html`.

## Reads first
- `CLAUDE.md`; decisions D27, D29, D30, D76 to D84.
- Mock 10.
- The views the handbook reads: `collect_host.overview`, `collect_services.services_view`, `collect_databases.databases_view`, `collect_apps.apps_view`, `collect_network.network_view`, `collect_logs.logs_view`, and how `__main__.overview_payload` combines the "Needs a look" items. `mask.py`, `config.py`, `web/pages.js`, `web/index.html`, `web/logs.js` (a recent page to copy the pattern from).

## Rules
1. **Builder** (D76, D83): new `server/smartdevops/handbook.py` with `build(store, config, now) -> dict`: `{"written_at", "sections": [{"id", "title", "as_of", "count", "blocks": [...]}]}`. A block is one of `{"h3": text}`, `{"p": text}`, `{"ul": [text, ...]}`, `{"ol": [text, ...]}`, `{"table": {"head": [...], "rows": [[...], ...]}}`, `{"note": text}`, `{"warn": text}`, `{"quote": text}`. Text may hold `code` in backticks and **bold** in double stars, nothing else. It reads only the latest snapshots through the existing view functions; it runs no command, opens no other file than the house-rules file (rule 6) and writes nothing.
2. **Markdown** (D83): `to_markdown(doc) -> str`: a title line, a privacy line, then per section `## <n>. <title>`, an "As of" line and its blocks (GitHub-flavoured tables; `|` in cells escaped). Stable headings (D77).
3. **Sections** (D77) and their sources:
   1. This Pi: host name, model, OS, architecture, Python version of the app, disks (root and backup mount) with size and use, memory; how it is reached (tailnet entries, quick tunnel or routes, LAN listeners) as counts.
   2. Apps: one row per app: services and timers, runs as (`User`), port(s), reached at (as on the Apps page), folder (working folder or repo folder from `apps.json`), version, database(s).
   3. Ports in use and free: listening ports grouped by scope with their service; then "Free for a new app" (rule 4).
   4. Exposure: one row per live entry point (entry, kind, target, app), public first.
   5. Databases and backups: name, app, file, size, last backup and where (or **none**).
   6. Host services: name, version, state, listens, used by.
   7. Adding a new app: rule 5, then "House rules (yours)" (rule 6).
   8. Needs a look now: the same items as the overview's "Needs a look", title and why, with the area.
   9. About this handbook: fixed text (how it is made, masking, keep it private).
   A section whose snapshot is missing says "No reading yet" and stays in place, so headings never move.
4. **Free ports** (D78):
   - Local app port: take the localhost TCP ports of your apps; if they share a step pattern (such as 7101, 7201, 7301: same last two digits, step 100) suggest the next three free ports in it; otherwise the next three free ports above the highest app port. "Free" means no listening socket on any address. Never below 1024.
   - Tailnet HTTPS port: the ports of `tailscale serve` entries; suggest the next three free from 8443 upward that are not 443, 8443 or 10000 and not in use.
   - Funnel: list which of 443, 8443 and 10000 are free; say "none left" when all are used.
5. **Adding a new app** (D79): a fixed ordered checklist in code (user and folder, port, systemd unit, reach, health, database and backup, tell the board). Each step names the live values (the suggested ports, the backup mount) and, where the board can see it, how many of your apps follow it today ("4 of 5 apps run as their own user": `User` differs from the app name or root; "3 of 5 apps answer a health path"; "2 of 3 apps with a database have a backup"). Wording follows mock 10.
6. **House rules** (D80): new setting `handbook_file` (`SDO_HANDBOOK_FILE`, default `/etc/smartdevops/handbook.md`). If it exists and is readable, its text (at most 20 KB, UTF-8 with replacement) is added as one or more `quote` blocks, split on blank lines. Missing: one `note` block saying how to add it. `install.sh` never creates or overwrites it; `deploy/handbook.md.example` (synthetic) shows the idea and `install.sh` copies only the example, as for `network.conf`.
7. **Masking** (D81): the whole `doc` goes through `mask_obj`, and every text through `mask_log`, before it is returned or turned into Markdown. Test: a house-rules file and a snapshot with secret-looking values leave none in either output.
8. **API** (D83): `GET /api/handbook` (JSON doc) and `GET /api/handbook.md` (`text/markdown; charset=utf-8`, `Content-Disposition: attachment; filename="handbook-<host>-<YYYY-MM-DD>.md"`, `Cache-Control: no-store`). Both need sign-in. No POST.
9. **Page** (D82): `web/handbook.js` as mock 10: menu entry "Handbook" (after Logs; in the phone "More" list), a toolbar ("Written HH:MM from readings of … · N sections · M lines", Copy Markdown, Download .md as a link to `/api/handbook.md`), the privacy banner, a contents list with counts that scrolls to a section, the document drawn from the blocks with `h()` (no `innerHTML`), and a drop-down contents list on a phone. Copy uses the Markdown from `/api/handbook.md` through the Clipboard API.
10. Every earlier rule stays: read-only; nothing stored; tests with synthetic data only.

## Acceptance criteria
1. `build` with synthetic snapshots of every kind gives the nine sections in order with their titles; with no snapshots at all it still gives nine sections, each with "No reading yet" where data is missing.
2. Free ports: the step pattern (7101, 7201, 7301 busy → 7401, 7501, 7601), the fallback (no pattern), skipping busy ports, never below 1024; tailnet suggestions skip 443, 8443, 10000 and busy ones; Funnel "none left".
3. Checklist counts on synthetic apps ("x of y").
4. House rules: present, missing, too large (cut at 20 KB), with secret-looking lines masked.
5. Markdown: headings `## 1. This Pi` to `## 9. About this handbook`, tables well-formed, `|` escaped; the JSON and Markdown hold the same facts.
6. API: both endpoints answer 401 without sign-in; the `.md` answer has the headers of rule 8; `find_unmasked` finds nothing in either.
7. `install.sh` copies `handbook.md.example` and never writes `/etc/smartdevops/handbook.md` (test as for `network.conf`).
8. Page checked at 1280 px and 390 px, light and dark, with synthetic data: contents list, scroll to section, Download, Copy.
9. All earlier tests pass.
10. On the Pi (owner checks): the Handbook page shows the real apps and suggests free ports that `ss -ltn` confirms free; the downloaded file opens as Markdown.
11. Docs: `README.md` (what the handbook is, keep it private, the house-rules file), `docs/architecture.md`, build record D85.

## May touch
New: `server/smartdevops/handbook.py`, `web/handbook.js`, `deploy/handbook.md.example`, `tests/test_handbook.py`.
Changed: `config.py` (`handbook_file`), `__main__.py` (two routes; the "Needs a look" combination may move into a function both the overview and the handbook use), `web.py` only if a non-JSON answer needs a helper, `web/pages.js`, `web/index.html`, `web/app.css`, `deploy/install.sh`, `tests/test_frontend.py` only if needed, `README.md`, `docs/architecture.md`, the D85 row, "Open questions" here.

## Left out
Live agent access (AG-2); AI-written text; writing the file anywhere (other repositories, the backup stick); history of handbooks; reading anything the snapshots do not already hold.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

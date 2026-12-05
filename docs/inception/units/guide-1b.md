# Unit GUIDE-1b: plain guidance for every item and every mark on every screen

**Status: proposed** (waiting for the owner's approval of mock 14 and D121 to D128, then "please implement")

Depends on: GUIDE-1 and DB-OWN (merged into `main`)
Kind: server (guidance texts, kinds for page marks) and front end (all pages)
Migration: no
Branch: unit/guide-1b
Build record: D129 (in `decisions-2.md`)

## Why
The owner, on the deployed GUIDE-1 ("heatpump: health 404"): "This is not an explanation. I don't know what it means." The "What it means" texts repeat the title in other words and use terms the owner does not know. The owner also sees many marks (warnings, problems, grey notes) on the other pages and asked for the same approach there. Decisions D121 to D128, mock `docs/inception/mocks/14-plain-guidance.html`.

## Reads first
- `CLAUDE.md`; D110 to D120 and D121 to D128 (`decisions-2.md`); `units/guide-1.md`.
- Mock 14 (all five page scenes, wide and phone).
- `server/smartdevops/guide.py`, `tests/test_guide.py`, `web/guide.js`.
- Where marks come from: `collect_services.py`, `collect_host.py`, `collect_databases.py` and `db_helper.py` (errors "changed while reading", "not opened", integrity "too slow", files "leftover"), `collect_apps.py` (`app_problems`, deploys), `collect_network.py` (entry `level`/`why`, `answers`, outside services), `collect_logs.py` and `logs_helper.py` (groups, line limit, helper errors).
- The pages: `web/services.js`, `web/host.js`, `web/databases.js`, `web/apps.js`, `web/network.js`, `web/logs.js`.

## Rules
1. **Shape of a guide** (D121). `guide()` returns `{"serious": {"level", "text"}, "seen", "means", "check", "fix", "caution", "page"}`.
   - `serious.level` is one of `now` ("Yes, act now"), `soon` ("Look soon"), `fine` ("Usually not") or `info` ("No, for information").
   - `serious.text` is one sentence about what it means for the owner: is an app down, is data at risk, or is it a false alarm.
   - `seen` says what the board looked at and what it got, with the real address, file, unit or number.
   - `means` explains what that tells the owner, in plain words.
   - `check` and `fix` stay as in GUIDE-1. Each note says what the command shows, and what to look for in its output.
   - The old field `means` keeps its name. The MCP tool returns the new fields as well.
2. **Plain words** (D122). A guide may use a technical word (systemd, timer, unit, port, LAN, funnel, tunnel, WAL, health check, kernel, journal…) only with a short explanation. The explanation goes either in the sentence itself or as a dotted-underline tooltip. The tooltips come from a fixed list of terms in `guide.py` (`WORDS`).
   - A test checks that each term in `WORDS` that appears in a guide text is marked for the page.
   - No guide text may only repeat the item's title.
3. **The verdict first** (D123):
   - In "Needs a look" (overview and Alerts), each item shows a small pill after its title: act now / look soon / usually fine / for information.
   - The open panel starts with the coloured "Is it serious?" box (mock 14).
   - Sorting is unchanged.
4. **The answer decides the text** (D124). For a health check and for a public entry's answer, the text depends on what came back:
   - **no answer**: down or stuck (`now`).
   - **404**: running, but the board asked an address with no page (`fine`). Check: try common addresses. Fix: a `health` line, or `off`.
   - **401/403**: running, but the address wants a login and the board does not log in (`fine`).
   - **3xx**: running, and it sends visitors on to another address (`fine`).
   - **5xx**: running, but it hit an error inside (`soon`). Check: the service's log.
   - **slow**: it answered, but slowly (`fine` once, `soon` if it stays slow).
   - **other**: state the number and what that number class means.
5. **Every mark on every page** (D125). Each warning, problem or grey note on Services, Host, Databases, Apps, Network and Logs opens the same panel in that row's detail pane, under "what this mark means" (mock 14).
   - Marks already raised as "Needs a look" items use their existing kind.
   - New kinds for marks that are not items:
     - `host-not-running`: enabled but not running.
     - `db-changed-while-reading`: "next hour".
     - `db-not-opened`.
     - `db-too-slow`.
     - `db-gone`.
     - `db-leftover`: the Files tab.
     - `db-column-changed`.
     - `net-lan-own`: "your service listens on the LAN".
     - `net-answer`: the answer of a public entry, shaped by rule 4.
     - `net-entry-gone`.
     - `net-outside-error`.
     - `logs-group`: rule 6.
     - `logs-line-limit`.
     - `helper-error`: a page's reading failed or a settings file has an error line.
   - The server sends each mark with `kind` and `subject`, next to the text it shows today.
   - The page gets the guidance from the same `guide()`, either in the page data or through `GET /api/guide?kind=..&...`; the builder picks one and records it.
   - An "inactive" unit or a grey dot that is only a state, not a mark, gets nothing.
   - Rows with a mark sort as they do today.
6. **Log messages** (D126). The `logs-group` guide explains the line, using its unit, level, count, first seen and whether it is new. It uses the first pattern from a fixed table in `guide.py` that matches the message. Each pattern gives a plain "what it means" and a hint for "what to check". The table holds at least:
   - connection refused
   - timed out
   - permission denied
   - no space left on device
   - address already in use
   - name resolution failed
   - certificate problems
   - database is locked
   - out of memory / killed
   - under-voltage
   - a Python traceback
   - systemd's "Failed with result" and "Start request repeated too quickly"
   - "Main process exited"

   With no match, the text says what an error or warning line is and how to read it.
   - **Serious:** `soon` for an error of the owner's app seen every hour or new in 24 h; `fine` for a few lines; `info` for warnings of system services.
   - **Check:** a `journalctl` command for the unit, quoted as in GUIDE-1.
7. **The texts** (D127). Every one of the 30 GUIDE-1 kinds is rewritten to rules 1 and 2, and every new kind is written the same way. The texts follow mock 14 and the drafts below. The builder may improve wording but keeps each draft's meaning and its serious level.
8. Every earlier rule stays:
   - Read-only: the board runs nothing, and commands have Copy only.
   - Values are shell-quoted.
   - Answers pass masking, and subject field names must not look like secrets.
   - No real host data goes in tests or fixtures.

## Drafts of the texts (serious level · what it means for the owner)
Names in angle brackets are filled in from the item.

| Kind | Serious | Draft of `serious.text` and the core of `means` |
|---|---|---|
| unit-failed (an app's service) | now | <app> is down: its program stopped with an error and the Pi's service manager did not start it again. |
| unit-failed (a timer job) | now / soon for a non-backup job | The last run of the job <unit> stopped with an error. If it is a backup, the newest copy may be missing. |
| backup-failed | now | The last backup of <app> did not finish, so your newest copy of its data may be missing. The app itself keeps working. |
| backup-old | soon | The newest backup is more than a day old; if the disk failed today, you would lose a day of data. |
| backup-not-run | soon / fine when cron runs it | Since the Pi last started, the service manager has no record of this backup finishing. Either it is started some other way (cron), or nothing starts it. |
| disk-unreadable | now for the backup stick | The board cannot look into <path>: for the backup stick this usually means it is unplugged or not mounted, so backups cannot be written. |
| disk-full | now above 95 %, soon above 90 % | When the card is full, apps can no longer save data and start failing. |
| temperature | soon | The Pi is hot; above 80 °C it slows itself down to cool off, so everything gets slower. |
| memory | soon | Almost all memory is used; if it runs out, the Pi stops a program by force. |
| throttling-now | now | The Pi is slowing itself down right now (too little power or too much heat). |
| throttling-boot | soon | At some point since it started, the Pi had to slow down; usually a weak power supply. |
| unit-restarts | soon | <unit> crashed and was started again <n> times in 24 h; it works between crashes. |
| db-new | info | The board found a database file it did not know; it only wants to know which app it belongs to. |
| db-missing | now | The file is gone from where it was. The app that uses it may have started with an empty database. |
| db-cannot-read | soon (fine if it appears once) | The board could not open the file this time; usually it was being written at that moment. |
| db-integrity | now | SQLite's self-check found damage in the file; data in it may be wrong or lost. |
| db-backup-folder | now | The folder where copies of this database should be cannot be read, so the board cannot tell whether backups exist. |
| db-no-backup | soon | The board found no copy of this database: if the card fails, its data is lost. |
| db-backup-old | soon | The newest copy of this database is more than a day old. |
| app-stopped | now | <app> is not running, so nobody can use it. |
| app-health | rule 4 | rule 4 |
| app-not-restarted | soon | You deployed new code, but the old version is still running until <app> restarts. |
| app-restarts | soon | <app> crashed and came back <n> times in 24 h. |
| net-new-public | soon (now if you did not do it) | Since <date>, <entry> can be opened by anyone on the internet. |
| net-quick-tunnel | soon | <app> is on the internet at a random trycloudflare.com address with no login; anyone who learns the address can open it. |
| net-bypass | soon (fine if a device on your network needs it) | Devices on your home network reach <app> directly, skipping the front door (funnel or tunnel) you put in front of it. Not the internet. |
| net-tunnel-down | now | Everything you publish through Cloudflare is unreachable right now. |
| net-outside-not-seen | fine | <app> did not talk to <name> for a day; a job that runs less than daily is the usual reason. |
| logs-app-errors | rule 6 | as `logs-group`, for the app's busiest group |
| kernel-power | now | The power supply gave too little voltage; that can damage the SD card. |
| kernel-oom | now | The Pi ran out of memory and stopped <program> by force. |
| host-not-running | soon | <unit> is set to start at boot but is not running now. |
| db-changed-while-reading | info | The app wrote while the board read; the board reads again within the hour. Nothing is wrong. |
| db-not-opened | info | The board did not open this file, because opening it would have created files next to it, and the board never writes. |
| db-too-slow | info | The file is too big to check within the time limit; the check is skipped, not failed. |
| db-gone | info | This database was removed; the row stays for 7 days so you notice. |
| db-leftover | fine | A file of an app that is no longer installed. It takes space; delete it by hand if you are sure. |
| db-column-changed | info | The app changed the shape of this table (usually after an update). |
| net-lan-own | fine | Your service accepts connections from your home network, not only from this Pi. |
| net-answer | rule 4 | rule 4, for the address behind the public entry |
| net-entry-gone | info | This public entry no longer exists; the row stays for 7 days. |
| net-outside-error | soon | The board could not check this outside service (a name that does not resolve, say). |
| logs-group | rule 6 | rule 6 |
| logs-line-limit | info | That service wrote so many lines that the board stopped reading at its limit; the counts are at least this high. |
| helper-error | soon | The board could not take this reading; the page shows the previous one. |

## Acceptance criteria
1. Every kind in `GUIDES` returns `serious` (one of the four levels, with text), `seen`, `means`, and `check` or `fix`. `means` does not equal the item's title or `why`.
2. The `app-health` and `net-answer` texts differ for no answer, 404, 401/403, 3xx, 5xx and slow, each with the level from rule 4.
3. `logs-group`: each pattern in the table is matched by a synthetic message, and a message with no match gets the general text.
4. Every term from `WORDS` that a guide text uses comes with its explanation (test).
5. The coverage test is extended: every kind raised for a page mark (scan of the collectors and helpers) has guidance.
6. Every page with marks (Services, Host, Databases, Apps, Network, Logs) shows the panel in the detail pane for a marked row. "Needs a look" items show the verdict pill. Checked at 1280 px and 390 px, light and dark, with no console errors.
7. The quoting and masking tests from GUIDE-1 pass for the new kinds. `find_unmasked` finds nothing on any page's API answer.
8. All earlier tests pass.
9. On the Pi (owner checks): the heatpump 404, the gymtracker backup, the quick tunnel and one log group read as plain explanations.
10. Docs: `README.md`, `docs/architecture.md`, build record D129.

## May touch
- **New:** `tests/test_guide_pages.py` if useful.
- **Changed:**
  - `server/smartdevops/guide.py`
  - the collectors and helpers named under "Reads first", only to add `kind` and `subject` to marks
  - `__main__.py`, if `/api/guide` is chosen
  - `alerts.py`
  - `mcp.py`
  - `web/guide.js`, `web/app.css`, `web/overview.js`, `web/alerts.js`
  - the six page modules
  - tests of the touched modules
  - `README.md`, `docs/architecture.md`
  - the D129 row
  - "Open questions" here

## Left out
- Running commands from the board.
- AI-written or online advice: all texts are fixed in the code.
- Explaining every possible log message: only the pattern table.
- Notes the owner writes per item.
- Changing alert messages: they stay counts and area names (D100s).

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

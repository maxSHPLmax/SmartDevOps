# Unit S6: Logs page, errors and warnings from the journal

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: S0 to S5c (merged into `main`)
Kind: root helper, collector and front end
Migration: none expected (groups live in a `logs` snapshot, counts in `sample`); if the builder finds one is needed, it stops and asks
Branch: unit/s6-logs
Build record: D70

## Why
US7: "I see the latest errors in the log of a service without opening a terminal." Decisions D61 to D69, mock `docs/inception/mocks/09-logs.html`.

## Reads first
- `CLAUDE.md`; decisions D16, D17, D26, D30, D61 to D69.
- Mock 09 (`docs/inception/mocks/09-logs.html`).
- The ports helper as the model for a root helper: `ports_helper.py`, `deploy/smartdevops-ports.service`, `.timer`, `.path`, how the app touches the request file on Refresh (`collect_services.py`, `__main__.py`), `install.sh`, `check.sh`.
- `run.py` (`HELPER_ALLOWED`, `Spec`, `UNIT_NAME`), `mask.py`, `collect_network.py` (collector, view, `attention`), `web/network.js`, `web/overview.js` (placeholder tile "Latest errors"), `web/pages.js` (placeholder `logs`), `web/index.html` (menu), `tests/test_network.py`, `tests/test_mask.py`.

## Rules
1. **Helper** (D61): new `logs_helper.py`, run as root by `smartdevops-logs.service` (oneshot, same hardening as the ports helper), `.timer` (about hourly, D66) and `.path` (on a `logs.request` file the app touches on Refresh). It writes `logs.json` (mode 0640, group `smartdevops`) in its own state directory. It never writes anywhere else.
2. **Journal calls**: new `HELPER_ALLOWED` entries, no shell:
   - `logs-all`: `journalctl --since=-24h --priority=warning -o json --output-fields=PRIORITY,_SYSTEMD_UNIT,SYSLOG_IDENTIFIER,MESSAGE,_TRANSPORT --no-pager -n 5000` (D62). (`-o json` also returns its own cursor and time fields; only the time is used.)
   - `logs-unit`: the same without `--priority`, with one extra argument `--unit=<UNIT_NAME>` (D63), called once per own service.
   No other field is used; every field not named here is dropped on reading.
3. **Your services**: the helper reads only the `SDO_OWN_UNITS=` line of `/etc/smartdevops/smartdevops.env`. It ignores every other line unread, and never stores or logs that file or any of its values. Each name must match `UNIT_NAME`, otherwise it is skipped.
4. **Level** (D62, D63): priority 0 to 3 = error, 4 = warning. For an own unit at priority 5 to 7: a line that starts `Traceback (most recent call last):`, or that has `ERROR` or `CRITICAL` as a level word (as a separate word, in the first 80 characters), is an error; `WARNING` or `WARN` is a warning; anything else is ignored. Every entry records why it was listed: the priority or the text rule.
5. **Grouping** (D64): consecutive lines of one unit within 1 s that follow a traceback start are joined into one entry (at most 30 lines; the last line is the message). The group key is unit + level + the message with numbers, IPv4 and IPv6 addresses, hex ids (6 or more hex digits) and paths replaced by placeholders. A group keeps: unit, level, why, count in 24 h, first and last seen, 24 hourly counts and the latest full text (at most 2 KB). Kernel lines (`_TRANSPORT=kernel`) are under unit `kernel`.
6. **Masking** (D65): every text goes through `mask_text`, then a new `mask_log` step in `mask.py` for hex or base64 runs of 32 characters or more, JWT-like strings (`eyJ<base64>.<base64>.<base64>`) and e-mail addresses, before `logs.json` is written. The collector masks again before storing. Test: a fixture with every pattern, none in `logs.json` or the store.
7. **Collector** (app side): new `collect_logs.py` reads `logs.json` hourly and on Refresh, merges groups into a `logs` snapshot (7-day counts by adding the newly seen ones; a group not seen for 7 days is dropped, D65), and writes hourly samples `logs:err:<unit>` and `logs:warn:<unit>` (30 days, D16). A missing or stale `logs.json` keeps the previous groups and says so on the page. `/api/logs` serves the view.
8. **Page** (D67): `web/logs.js` as mock 09: tiles, view buttons All, Errors, Warnings, Your apps, System; tabs Messages (Last seen, Level, Service, Times, Message; "new" mark for a group first seen in the last 24 h; detail panel with times 24 h and 7 d, last and first seen, why listed, 24 hourly bars, the latest masked text, up to 5 recent times, a `journalctl -u <unit> --since "-24h" -p warning` (or `-k`) command with a Copy button) and By service (errors 24 h, warnings 24 h, errors 7 d, 24 hourly bars). The menu entry Logs gets a count badge (error groups of the last 24 h). On a phone the list first, then the detail with a back button. Columns picker and kept choices as on the other tables. Strict CSP, `data-act` clicks.
9. **Needs a look and overview** (D68): an own app with an error group in the last 24 h is a **warning** item; a kernel message about under-voltage (`Undervoltage detected`, `under-voltage`) or an out-of-memory kill (`Out of memory: Killed process`, `oom-kill`) in the last 24 h is a **problem**. Warnings alone raise no item. The overview's "Latest errors" tile shows the top 3 groups (errors first, then latest) with a link to Logs.
10. Every earlier rule stays: read-only; nothing written outside the helper's and the app's own state; no real host data in tests (synthetic units `app-one` to `app-four`, documentation addresses `192.0.2.x`, `198.51.100.x`).

## Acceptance criteria
1. Allow-list: `logs-all` takes no extra argument; `logs-unit` takes exactly one `--unit=` argument that matches `UNIT_NAME`; anything else is refused (tests).
2. Env reading: only `SDO_OWN_UNITS` is taken from a synthetic env file that also holds secret-looking lines; none of them appear in `logs.json`, a log line or the store.
3. Levels: priority 2, 3 and 4 lines of any unit; priority 6 lines of an own unit with a traceback, `ERROR`, `CRITICAL`, `WARNING`; a priority 6 line of a host unit with `ERROR` is ignored; "why listed" is right for each.
4. Grouping: 300 lines that differ only in numbers, addresses and ids form one group with count 300; a 6-line traceback becomes one entry; two different messages stay two groups.
5. Masking: the fixture with key=value, Bearer, URL credentials, a 40-character hex string, a JWT-like string and an e-mail address shows only `***` in their place.
6. Collector: 7-day counts add up over runs; a group unseen for 7 days is dropped; samples per unit are written; a missing `logs.json` keeps the previous groups.
7. Needs a look: warning for an own app error, problem for under-voltage and an OOM kill, nothing for warnings only.
8. Page: checked at 1280 px and 390 px, light and dark, with synthetic data; overview tile real; menu badge.
9. All earlier tests pass.
10. On the Pi (owner checks): `check.sh` shows the logs helper's last run; the Logs page lists what `journalctl --since -24h -p warning` shows, grouped; an own app's traceback appears as one error.
11. Docs: `README.md` (what S6 shows, the new units, test command unchanged), `docs/architecture.md`, `deploy/smartdevops.env.example` only if a comment is needed, build record D70.

## May touch
New: `server/smartdevops/logs_helper.py`, `server/smartdevops/collect_logs.py`, `deploy/smartdevops-logs.service`, `.timer`, `.path`, `web/logs.js`, `tests/test_logs.py` (and fixtures under `tests/fixtures/`).
Changed: `run.py` (allow-list), `mask.py` (log masking step), `__main__.py` (collector, `/api/logs`, Refresh, overview payload), `web/pages.js`, `web/overview.js`, `web/index.html` (badge), `web/app.css` if needed, `deploy/install.sh`, `deploy/check.sh`, `tests/test_mask.py`, `tests/test_run.py`, `tests/test_frontend.py`, `README.md`, `docs/architecture.md`, the D70 row, "Open questions" here.

## Left out
Cron output; a full log viewer, paging or search on the Pi; log files outside the journal; any journal field beyond those in rule 2; alerts (D17); links from the Apps and Services pages to an app's errors; reading the journal of earlier boots beyond 24 h.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

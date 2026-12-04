# Unit S6b: logs line limit made visible and raised; user services named

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: S6 (merged into `main`)
Kind: root helper, collector and front end (small)
Migration: none
Branch: unit/s6b-logs-limits
Build record: D73

## Why
On the first Pi run of S6, one user service (`rpi-connect-wayvnc.service` under `user@1000.service`) failed every 30 to 35 seconds. Its error and warning lines filled exactly the 5000-line limit of `logs-all`: the page showed 2488 errors and 2487 warnings plus 25 other lines, the true counts may be higher, earlier lines of the day were not read, and nothing on the page said so. The service was shown only as "user@1000". Decisions D71 and D72.

## Reads first
- `CLAUDE.md`; decisions D61 to D72.
- `run.py` (`LOGS_ALLOWED`, `LOG_FIELDS`, `LOG_ARGS`, `Spec.max_output`), `logs_helper.py` (`collect`, `parse_journal`, `group`), `collect_logs.py` (`read_helper`, `collect`, `logs_view`), `web/logs.js`, `web/overview.js` (`logsTile`), `tests/test_logs.py`.

## Rules
1. **Limit** (D71): `LOG_ARGS` uses `-n 20000`; both logs entries set `max_output` to 16 MiB. Nothing else in the calls changes.
2. **Limit reached** (D71): the helper counts the parsed lines of each call. When a call returns 20000 lines (the `-n` value) or its output is cut at `max_output`, it adds the call to a new list `limit` in `logs.json`: `"all units"` for `logs-all`, the service name for `logs-unit`. The existing `truncated` list may be folded into `limit`; the page shows one message for both.
3. **Page** (D71): when `limit` is not empty, the Messages tab shows above the table: "Line limit reached for <names>: counts are a lower bound, older lines were not read." (warning colour). The Errors 24 h and Warnings 24 h tiles add "at least" before the note. The overview's Latest errors tile shows "lower bound" next to the error count. The helper's journal line names the calls that hit the limit (names only, no text).
4. **User services** (D72): `LOG_FIELDS` adds `_SYSTEMD_USER_UNIT`. In `parse_journal`, when `_SYSTEMD_UNIT` is a user manager (`user@<number>.service`) and `_SYSTEMD_USER_UNIT` is set and matches the unit name pattern, the record gets `user_unit`. The group key includes it, so each user service is its own group. A group holds `user_unit` (or null).
5. **Display** (D72): the Service column, the phone cards, the detail header and the By service tab show "user@1000 · rpi-connect-wayvnc" (`.service` dropped from both). By service lists each user service as its own row. The copy command for such a group is `journalctl _SYSTEMD_USER_UNIT=<user unit> --since "-24h" -p warning` (this is text for the owner, not a call the board makes). The kind stays `system` (a user service is never one of your apps).
6. Groups stored before S6b have no `user_unit`; they are shown as before and age out within 7 days. No migration.
7. Every earlier rule stays: read-only, masked, no real host data in tests (synthetic `user@1000.service` and `app-five-vnc.service` are fine).

## Acceptance criteria
1. Allow-list test: both entries carry `-n 20000`, `max_output` 16 MiB and the six output fields; `logs-unit` still takes exactly one `--unit=` argument.
2. Helper: a fake call that returns exactly 20000 lines puts it in `limit`; 19999 does not; a cut output does.
3. Page data: `logs_view` passes `limit` on; tile notes say "at least" when it is set (test of the view; the wording is checked in the browser).
4. User units: two user services under the same `user@1000.service` with the same message text form two groups, each with its `user_unit`; a `_SYSTEMD_USER_UNIT` that does not match the unit pattern is ignored; a system unit with a stray `_SYSTEMD_USER_UNIT` keeps no user unit.
5. All earlier tests pass.
6. Page checked at 1280 px and 390 px with synthetic data: the limit message, the "at least" notes, "user@1000 · app-five-vnc" in the table, the detail and By service.
7. On the Pi (owner checks): while the flood lasts, the Logs page says the line limit was reached or shows counts above 2500 each; the rows read "user@1000 · rpi-connect-wayvnc". After `rpi-connect vnc off` (the owner's own action, not the board's) the group stops growing.
8. Docs: `README.md`, `docs/architecture.md`, build record D73.

## May touch
`server/smartdevops/run.py`, `logs_helper.py`, `collect_logs.py`, `web/logs.js`, `web/overview.js`, `web/app.css` if needed, `tests/test_logs.py`, `README.md`, `docs/architecture.md`, the D73 row, "Open questions" here.

## Left out
Reading more than 24 hours; per-unit line budgets; any other field of the user session; changes to the services that flood the journal (the board stays read-only).

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

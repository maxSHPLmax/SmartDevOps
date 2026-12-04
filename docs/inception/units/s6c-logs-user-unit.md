# Unit S6c: name the user service from the manager's own lines

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: S6b (merged into `main`)
Kind: root helper (small)
Migration: none
Branch: unit/s6c-logs-user-unit
Build record: D75

## Why
After S6b the Pi still showed "user@1000" for a user service that fails every 30 seconds. Its lines come from the user's systemd manager, which names the failing service in `USER_UNIT`, not in `_SYSTEMD_USER_UNIT`. Decision D74.

## Reads first
- `CLAUDE.md`; decisions D61, D72, D74.
- `run.py` (`LOG_FIELDS`), `logs_helper.py` (`parse_journal`, `USER_MANAGER`), `tests/test_logs.py` (`S6bUserUnitTests`, `uline`).

## Rules
1. `LOG_FIELDS` adds `USER_UNIT` (seven fields). Nothing else in the calls changes.
2. In `parse_journal`, for a record whose unit matches `user@<number>.service`: the user unit is `_SYSTEMD_USER_UNIT` when it matches the unit name pattern and is not `init.scope`; otherwise `USER_UNIT` when it matches the pattern; otherwise none. For any other unit both fields are ignored.
3. The unit name pattern for these two fields accepts `.service`, `.scope`, `.socket`, `.timer` and `.target` names (the user manager reports on any of them), still starting with a letter or digit, at most 200 characters; `init.scope` is never a user unit. The allow-list pattern `UNIT_NAME` is unchanged.
4. Everything after `parse_journal` (grouping, display, samples) is unchanged from S6b.
5. Every earlier rule stays: read-only, masked, synthetic data in tests.

## Acceptance criteria
1. Allow-list test: the seven output fields in both entries.
2. A manager line (`_SYSTEMD_UNIT=user@1000.service`, `USER_UNIT=app-five-vnc.service`, no `_SYSTEMD_USER_UNIT`) gets user unit `app-five-vnc.service`; the same with `_SYSTEMD_USER_UNIT=init.scope` too.
3. A line written by the service itself (`_SYSTEMD_USER_UNIT=app-five-vnc.service`, `USER_UNIT=` other or missing) keeps `app-five-vnc.service`.
4. A bad `USER_UNIT` (not a unit name) gives none; a system unit with `USER_UNIT` set gives none.
5. A "Failed to start" line and a "Failed with result" line of the same user service end up in two groups with the same user unit, and By service shows one row for that service.
6. All earlier tests pass.
7. On the Pi (owner checks): the flood rows read "user@1000 · rpi-connect-wayvnc".
8. Docs: `README.md` only if its wording changes, `docs/architecture.md`, build record D75.

## May touch
`server/smartdevops/run.py`, `logs_helper.py`, `tests/test_logs.py`, `README.md`, `docs/architecture.md`, the D75 row, "Open questions" here.

## Left out
Any other journal field; changes to the page.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

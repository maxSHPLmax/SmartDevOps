# Unit S1: overview: health of the Pi and the overview page

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: S0
Kind: server and front-end
Migration: yes (0002)
Branch: unit/s1-overview
Build record: D20

## Reads first
- `CLAUDE.md`; `docs/inception/inception.md` sections 4, 5.1, 6 (US1), 8; decisions D10 to D18.
- Mock `docs/inception/mocks/01-overview.html` (approved, D18).
- The S0 code: `run.py`, `mask.py`, the store and migrations, the shell.

## Rules
1. **Collector `host`** runs every 5 minutes in the app's own thread and on "Refresh" (at most once per 30 s). It reads, without root:
   - `/proc/uptime`, `/proc/loadavg`, `/proc/stat` (CPU % between two reads), `/proc/meminfo` (memory, swap),
   - `os.statvfs` of `/` and of the backup mount (size, used, free),
   - `/sys/class/thermal/thermal_zone0/temp`,
   - `/etc/os-release` (pretty name) and `os.uname().machine`,
   - throttling via `vcgencmd get_throttled` **only if** it runs without extra groups; otherwise the card says "unknown".
2. **Last backup**: for each systemd unit in a configured list (default: every `*-backup.service`), read only the properties `Result`, `ExecMainStatus` and `ExecMainExitTimestamp` through `systemctl show --property=...` (allow-listed command, fixed property list). **Never** read `Environment`, `ExecStart` or any other property (risk in `inception.md` section 8).
3. **Failed units** for the "Needs a look" list: `systemctl list-units --state=failed --plain --no-legend --no-pager` (allow-listed). Names only.
4. Store (migration 0002): `snapshot(id, taken_at, kind, json)` for the latest state and `sample(taken_at, metric, value)` for trends (cpu, mem, disk_root, disk_backup, temp). Samples older than 30 days are deleted at each run (D16). The store path may point to the backup stick (env setting); default stays `/var/lib/smartdevops`.
5. API: `GET /api/overview` returns the latest snapshot, the 24-hour samples for the sparklines, and the "Needs a look" items, all masked through `mask.py`. `POST /api/refresh` runs the collector (rate-limited).
6. Page: the overview of mock 01. Built now: banner, the six health cards, "Needs a look" (failed units, backup failures, disk over 85 %, temperature over 75 °C, throttling), and the area tiles as **placeholders** that say which unit fills them (Exposure and Network: S5, Services: S2, Apps: S4, Databases: S3, Latest errors: S6). Each later unit fills its own tile.
7. Thresholds live in one place in code (warn and bad levels per metric) and are listed in `docs/architecture.md`.
8. Sparklines are inline SVG drawn by the front end; no chart library.
9. The snapshot age is shown; older than 15 minutes turns the dot amber, older than 1 hour red.
10. Phone layout as in the mock: two health cards per row, tiles stacked, bottom tab bar.

## Acceptance criteria
1. Unit tests read every `/proc` and `/sys` value from synthetic fixture trees (as the heat pump app's tests do) and fake every command; no test touches the real system.
2. A test asserts that the backup check calls `systemctl show` only with the fixed property list, and that no code path asks for `Environment` or `ExecStart`.
3. CPU % from two synthetic `/proc/stat` reads matches a hand-computed value.
4. Samples older than 30 days are deleted; a refresh within 30 s of the last does not run the collector again.
5. `/api/overview` is refused when signed out; its JSON passes the S0 secret scan.
6. The page matches mock 01 on a 1280 px and a 375 px wide window (owner checks both), light and dark.
7. On the Pi (owner checks): the six cards show live values; a stopped `*-backup.service` with a failed result appears under "Needs a look"; the snapshot dot is green after a refresh.
8. Docs: `README.md`, `docs/architecture.md` (collector, store tables, thresholds), build-record row D20.

## May touch
`server/smartdevops/` (new `collect_host.py`, API, store), `server/smartdevops/migrations/0002_*.sql`, `web/` (overview module and CSS), `tests/`, `README.md`, `docs/architecture.md`, `deploy/` (env example only, new store-path setting), the D20 row in `docs/inception/decisions.md`, the "Open questions" section of this brief.

## Left out
Services, databases, apps, network and log collectors (S2 to S6); alerts (D17); any root right or new group for the service user.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

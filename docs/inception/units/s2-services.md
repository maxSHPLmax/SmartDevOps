# Unit S2: services: systemd units, restarts, memory, ports and timers

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: S0, S1
Kind: server and front-end
Migration: yes (0003)
Branch: unit/s2-services
Build record: D28

## Reads first
- `CLAUDE.md`; `docs/inception/inception.md` sections 4, 5.1, 6 (US2), 8; decisions D15, D16, D23 to D26.
- Mock `docs/inception/mocks/02-services.html` (approved, D23).
- The S0 and S1 code: `run.py`, `mask.py`, `collect_host.py`, `web.py`, `__main__.build_app`, `overview.js`, `pages.js`, `deploy/install.sh`.
- Open item from D22: `install.sh` did not create the `tailscale serve` entry on the first install. Find the cause while touching `install.sh` and fix it, or write what was found under "Open questions".

## Rules
1. **Collector `services`** (non-root, in the app): runs about hourly and on Refresh (at most once per 30 s), D26.
   - Unit list: the existing allow-listed `service-units` command.
   - Details: `systemctl show` with a **fixed property list** and unit names as extra arguments (up to 100 per call, each matched by `UNIT_NAME`): `Id, Description, LoadState, ActiveState, SubState, ActiveEnterTimestamp, NRestarts, MemoryCurrent, MemoryPeak, User, Restart, ExecMainStatus, ExecMainExitTimestamp, FragmentPath, UnitFileState`. Never `Environment`, `ExecStart`, `ExecStartPre` or any other property (same test as S1, extended).
   - Timers: `systemctl list-timers --all --plain --no-legend --no-pager` (allow-listed), plus the last result of each timer's service through the same fixed property list.
   - Units shown: every loaded service that is active, failed or activating, plus every unit in `SDO_OWN_UNITS` whatever its state. Inactive system units are left out.
2. **"Yours" or "system"** (D25): `SDO_OWN_UNITS` in the env file, a comma-separated list of unit names without `.service`. The env example ships an empty list; the owner fills it. Unlisted units are "system".
3. **Restarts in 24 hours**: `NRestarts` is sampled at each run into `sample` as metric `restarts:<unit>`; the page shows the increase over 24 hours and the value since start. Kept 30 days like other samples.
4. **Root helper for ports** (D24), shipped in `deploy/` and installed by `install.sh`:
   - `smartdevops-ports.service` (root, oneshot, hardened: `ProtectSystem=strict`, `ProtectHome=read-only`, `NoNewPrivileges`, `PrivateTmp`, `StateDirectory=smartdevops-ports` with mode 0750 and group `smartdevops`) runs `python3 -m smartdevops.ports_helper`.
   - It writes `ports.json` atomically: for each listening TCP and UDP socket from `ss -ltunpH` the address, port, protocol, scope, process name (`comm` only) and owning unit (from `/proc/<pid>/cgroup`). **Never** the command line or environment of a process.
   - It also writes the parsed `tailscale serve status --json` (which HTTPS port proxies to which local port, and whether funnel is on for it) and the count of non-comment lines per user crontab in `/var/spool/cron/crontabs` (counts only, never content).
   - `smartdevops-ports.timer`: hourly. `smartdevops-ports.path`: starts the service when the app touches `/var/lib/smartdevops/ports.request` (Refresh). The app never runs anything as root.
   - Scope: `127.0.0.1`, `::1` = localhost; tailnet addresses (100.64.0.0/10, fd7a:115c:a1e0::/48, or bound to `tailscale0`) = tailnet; `0.0.0.0`, `::`, `*` = every interface; any other address = LAN. A local port that a serve entry with funnel on proxies to = public.
5. Store (migration 0003): no new tables are needed if snapshots use `kind = 'services'`; add only what the builder needs (for example an index). The 30-day pruning covers the new sample metrics.
6. API: `GET /api/services` (units, timers, ports, cron counts, snapshot age of both the app collection and `ports.json`), masked. `POST /api/refresh` also runs `services` and requests a ports run.
7. Page: as mock 02. Counts, filter chips (All, Problems, Yours, System, Listens on LAN), name filter, table with port chips coloured by scope, detail panel (state and since, runs as (empty `User` = root), restart policy, restarts 24 h and since start, last exit, memory and peak, listens on, unit file path), timers list, cron line count. Cards instead of the table below 760 px.
8. **Left for S6:** the "Recent state changes" list in the mock's detail panel needs the journal; S2 shows the last exit only and a line "History arrives with Logs (S6)".
9. Overview: the Services tile becomes real (running, failed, restarts 24 h, and up to four rows with problems first); failed units of S1 stay in "Needs a look"; a unit with 3 or more restarts in 24 hours is added there as a warning.
10. Ports on the overview "Needs a look": none in S2 (exposure is S5).

## Acceptance criteria
1. Unit tests with fake command outputs and a synthetic `/proc` tree; no test touches the real system.
2. Tests assert the fixed `systemctl show` property list, that no code path names `Environment` or `ExecStart`, and that the ports helper never reads `/proc/<pid>/cmdline` or `environ`.
3. Scope classification is tested for every case in rule 4, including IPv6 and `%tailscale0` suffixes.
4. Restarts in 24 hours come out right from synthetic samples.
5. The helper writes `ports.json` atomically (temporary file and rename) and the app copes with a missing, old or broken file (page shows "ports unknown" and the file age).
6. `/api/services` refused when signed out; its JSON passes the secret scan.
7. The page matches mock 02 at 1280 px and 375 px, light and dark.
8. On the Pi (owner checks): ports show their owning service; Refresh triggers a new `ports.json` within a minute; `install.sh` creates the serve entry on a clean run, or its output says why not.
9. Docs: `README.md`, `docs/architecture.md` (collector, helper, scopes, units), env example with `SDO_OWN_UNITS`, build record D28.

## May touch
`server/smartdevops/` (new `collect_services.py`, `ports_helper.py`, `run.py` allow-list, API wiring), `server/smartdevops/migrations/0003_*.sql`, `web/` (new `services.js`, `pages.js`, `overview.js`, CSS), `deploy/` (new helper units, `install.sh`, `check.sh`, env example), `tests/`, `README.md`, `docs/architecture.md`, the D28 row in `docs/inception/decisions.md`, the "Open questions" section of this brief.

## Left out
Journal history and error lines (S6); exposure overview and funnel warnings (S5); app versions and health checks (S4); any action on a unit (read-only).

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

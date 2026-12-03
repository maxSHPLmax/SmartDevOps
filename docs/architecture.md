# SmartDevOps architecture

Read-only board of the Pi it runs on. Python 3.11+ standard library, SQLite, plain JavaScript. This file is kept by the builder; the decision log wins.

## Runtime

| Part | What it is |
|---|---|
| `smartdevops.service` | `python3 -m smartdevops serve` as user `smartdevops` (system user, no login, no home). Hardened unit: `ProtectSystem=strict`, `ProtectHome=read-only`, `NoNewPrivileges`, `PrivateTmp`, `PrivateDevices`, empty capability set. Writes only `/var/lib/smartdevops`. |
| HTTP server | `ThreadingHTTPServer` on loopback only (`config.py` refuses any other address). Published to the tailnet by `tailscale serve`; never on funnel. |
| `smartdevops-backup.timer` | Daily 03:10, `python3 -m smartdevops backup`: SQLite backup API from a read-only connection, integrity check, keeps 14 copies on the backup stick; fails if the folder is missing (stick not mounted). |
| `/usr/local/bin/smartdevops-set-password` | Root-only wrapper that runs `set-password` as the service user. |

## Modules (`server/smartdevops/`)

| Module | Role |
|---|---|
| `config.py` | Settings from the env file (`SDO_*`). Loopback only. |
| `store.py` | The app's own store, numbered migrations in `migrations/NNNN_name.sql`, `schema_version` table, each migration in its own transaction. |
| `auth.py` | One password (PBKDF2-SHA256, 600 000 iterations, random salt) in `settings`; sessions as SHA-256 of a random token, 14 days; 5 wrong tries lock sign-in for 5 minutes (in memory). Changing the password ends every session. |
| `web.py` | Routes, static files, sign-in, JSON API. Security headers on every response (strict CSP without `unsafe-inline`, `nosniff`, `no-referrer`, `DENY` framing). POST accepts JSON only; the cookie is `HttpOnly; Secure; SameSite=Strict`. Every JSON answer passes through `mask.mask_obj`. Request logs hold method, path and status only. |
| `mask.py` | Masks values of secret-looking keys (`TOKEN`, `KEY`, `SECRET`, `PASS`, `PWD`, `AUTH`, `COOKIE`, `CREDENTIAL`, `DSN`), `user:pass@` in URLs, user parts in `*_URL` values and bearer tokens. `find_unmasked` backs the fixture scan test. |
| `run.py` | The only way to start a program: an allow-list in code (absolute path, fixed arguments, a regex per extra argument), argument list, no shell, timeout, minimal environment, output capped at 256 KiB. |
| `backup.py` | The daily copy of the store. |
| `collect_host.py` | S1 collector `host`: health of the Pi (see below). |
| `__main__.py` | `serve`, `migrate`, `set-password`, `backup`, `version`. |

## Store

| Table | Since | Content |
|---|---|---|
| `schema_version` | 0001 | Applied migrations. |
| `settings` | 0001 | `password_hash` and later app settings. |
| `sessions` | 0001 | `token_hash`, `created_at`, `expires_at`. |
| `snapshot` | 0002 | Latest masked state per collector (`kind`, `taken_at`, `json`); older rows of the same kind are deleted. |
| `sample` | 0002 | Trend values (`taken_at`, `metric`, `value`): `cpu`, `mem`, `temp`, `disk_root`, `disk_root_used`, `disk_backup`; kept 30 days (D16). |

## Collector `host` (S1)

Runs in a thread every 5 minutes and on Refresh (at most once per 30 s). Reads without root:
`/proc/uptime`, `/proc/loadavg`, `/proc/stat` (two reads 0.5 s apart for CPU %), `/proc/meminfo`,
`/sys/class/thermal/thermal_zone0/temp`, `/etc/os-release`, `os.statvfs` of `/` and of the backup stick
(the parent of `SDO_BACKUP_DIR`). Allow-listed commands (`run.py`):

| Name | Command | Why |
|---|---|---|
| `failed-units` | `systemctl list-units --state=failed --plain --no-legend --no-pager` | Failed unit names |
| `service-units` | `systemctl list-units --type=service --all --plain --no-legend --no-pager` | Find `*-backup.service` units |
| `backup-result` | `systemctl show --property=Result,ExecMainStatus,ExecMainExitTimestamp <unit>` | Backup result; **never** `Environment` or `ExecStart` |
| `throttled` | `vcgencmd get_throttled` | Throttling; reported as unknown when the service user cannot open the device (expected under `PrivateDevices=true`) |

Every snapshot passes through `mask.mask_obj` before it is stored.

Thresholds (warn, bad): disk 85 / 95 % used, temperature 75 / 80 °C, memory 90 / 97 % used. A backup unit is flagged
when its last result is not success, when it ended more than 26 hours ago, or when it has not run since boot.
The page turns the snapshot dot amber after 15 minutes and red after 1 hour.

API: `GET /api/overview` (latest snapshot, 24-hour CPU, temperature and memory samples, 7-day SD card growth,
"Needs a look" items, status), `POST /api/refresh` (runs the collector unless it ran in the last 30 s).

## Front end (`web/`)

One page shell (`index.html`) and a sign-in page, ES modules without a build step: `app.js` (navigation by hash, theme, sign-out, delegated `data-act` clicks), `api.js`, `dom.js` (elements built without `innerHTML`), `pages.js` (page registry; each unit replaces its placeholder), `overview.js` (S1: banner, six health cards with inline SVG sparklines, "Needs a look", placeholder tiles for S2 to S6; polls every 60 s), `app.css` (from mock 01). Sidebar on wide screens, bottom tab bar under 760 px, light and dark theme kept in `localStorage`.

## Security summary

Read-only towards the Pi; loopback bind plus tailnet-only publishing; password sign-in on top; masking on every API answer; allow-listed commands without a shell; no real host data in the repository (it is public).

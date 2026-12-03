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
| `__main__.py` | `serve`, `migrate`, `set-password`, `backup`, `version`. |

## Store

| Table | Since | Content |
|---|---|---|
| `schema_version` | 0001 | Applied migrations. |
| `settings` | 0001 | `password_hash` and later app settings. |
| `sessions` | 0001 | `token_hash`, `created_at`, `expires_at`. |

## Front end (`web/`)

One page shell (`index.html`) and a sign-in page, ES modules without a build step: `app.js` (navigation by hash, theme, sign-out, delegated `data-act` clicks), `api.js`, `dom.js` (elements built without `innerHTML`), `pages.js` (page registry; each unit replaces its placeholder), `overview.js`, `app.css` (from mock 01). Sidebar on wide screens, bottom tab bar under 760 px, light and dark theme kept in `localStorage`.

## Security summary

Read-only towards the Pi; loopback bind plus tailnet-only publishing; password sign-in on top; masking on every API answer; allow-listed commands without a shell; no real host data in the repository (it is public).

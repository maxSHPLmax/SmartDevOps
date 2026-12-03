# Unit S0: foundation: repository layout, store, sign-in, web shell, install on the Pi

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: none
Kind: server and front-end
Migration: yes (0001, the first)
Branch: unit/s0-foundation
Build record: D19

## Reads first
- `CLAUDE.md` (hard rules, code conventions).
- `docs/inception/inception.md` sections 4, 5.1, 8; decisions D1 to D18.
- Mock `docs/inception/mocks/01-overview.html` (approved, D18): only the shell is built here (sidebar, phone tab bar, top bar, theme toggle, empty overview area). The overview content is S1.
- For patterns only, not to copy blindly: DMCockpit's `deploy/` (unit file hardening, install script, backup timer) and its sign-in module.

## Rules
1. Layout: `server/smartdevops/` (Python package, standard library only), `server/smartdevops/migrations/NNNN_name.sql`, `web/` (static files: one HTML shell, ES modules, CSS), `deploy/`, `tests/`.
2. Server: `http.server` based, binds to **127.0.0.1 only**; published to the tailnet with `tailscale serve` (never `funnel`). Host and port come from an env file whose example (`deploy/smartdevops.env.example`) holds synthetic values only.
3. Store: one SQLite file in the data directory, opened by the app as read-write; numbered migrations applied at start, with a `schema_version` table. 0001 creates `schema_version`, `settings` and `sessions` only. Collector tables come with S1.
4. Sign-in: one user, the owner (D6). Password set once on the Pi with a command (`python3 -m smartdevops set-password`), stored as a salted PBKDF2-SHA256 hash. Session cookie: `HttpOnly`, `Secure`, `SameSite=Strict`, 14-day lifetime. Lock-out after 5 wrong tries for 5 minutes. Nothing about the password is logged.
5. Every response carries a strict CSP (`default-src 'self'`, no inline script or style, `frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`. The front end uses delegated clicks via `data-act`, no inline handlers.
6. Shell: matches mock 01 (sidebar on PC, bottom tab bar below 760 px, light and dark theme remembered in `localStorage`). Nav entries for Services, Databases, Apps, Network and Logs exist but show "Coming in S2 to S6".
7. A `/api/health` endpoint (no sign-in) answers `{"ok": true, "version": "<git commit>"}` and nothing else.
8. A **masking module** (`mask.py`) used by every later collector: masks values of keys that look secret (`TOKEN`, `KEY`, `SECRET`, `PASS`, `PWD`, `AUTH`, `COOKIE`, `CREDENTIAL`, `DSN`, `_URL` with a user part) and any `user:pass@` in a URL. Unit-tested with synthetic strings. A test scans `tests/fixtures/` and fails on unmasked secret-looking values.
9. A **command runner** (`run.py`): runs only commands from an allow-list in code, with an argument list, no shell, a timeout and an output size limit. S0 allow-lists nothing that touches the system; S1 adds its own entries.
10. Install on the Pi (`deploy/install.sh`, idempotent): system user `smartdevops` (no login, no home), code in `/opt/smartdevops`, data in `/var/lib/smartdevops`, env in `/etc/smartdevops/`, systemd unit hardened like DMCockpit's (`ProtectSystem=strict`, `ProtectHome=read-only`, `NoNewPrivileges`, `PrivateTmp`, empty `CapabilityBoundingSet`), `tailscale serve` on a free HTTPS port added without touching other entries. `deploy/check.sh` prints service state, health answer and serve entry.
11. Backup: daily timer copies the store with the SQLite backup API to the existing backup stick, keeps 14 copies; fails loudly if the stick is missing.
12. No real host data anywhere in the repository; the repository is public.

## Acceptance criteria
1. `python -m unittest discover -s tests` passes on Windows and on the Pi; the command is in `README.md`.
2. Migrations run on an empty and on an already-migrated store; the second run changes nothing.
3. Signed out, every page and API except `/api/health` and the sign-in page answer 401 or redirect to sign-in.
4. Sign-in works with the right password; a wrong one is refused; the sixth wrong try within 5 minutes is locked out; sign-out ends the session.
5. The response headers match rule 5 (tested).
6. The masking tests cover every key pattern in rule 8 and a URL with credentials; the fixture scan test fails on a planted secret.
7. The command runner refuses a command not on its list and never starts a shell (tested with a fake).
8. On the Pi (owner checks): `install.sh` runs twice without error, the service is active as user `smartdevops`, the page opens on the phone over the tailnet, `tailscale serve status` shows the new entry and the old entries unchanged, nothing new appears under `funnel`.
9. Docs: `README.md` (what it is, test command, install), `docs/architecture.md` (modules, store, security), build-record row D19 in the decision log.

## May touch
`server/`, `web/`, `deploy/`, `tests/`, `README.md`, `docs/architecture.md`, `.gitignore`, the D19 row in `docs/inception/decisions.md`, the "Open questions" section of this brief.

## Left out
Every collector and the overview content (S1); pages S2 to S6; history; alerts; any write to the Pi outside `/var/lib/smartdevops`; Docker.

## Open questions
- **OQ1 (for the owner, before build):** sign-in by password as above, or trust the Tailscale identity that `tailscale serve` passes in its request headers (no password, any of the owner's devices on the tailnet is signed in)? The brief assumes the password, as in DMCockpit; Tailscale identity is simpler but makes the tailnet the only lock.
- **OQ2:** which HTTPS port `tailscale serve` uses is picked at install time from the free ones; the owner sees it in `check.sh`.

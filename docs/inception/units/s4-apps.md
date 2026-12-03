# Unit S4: Apps and Host pages

**Status: approved for build** (owner: "please implement S4", 3 Dec 2026; mocks 06 and 07 approved, D39 to D43)

Depends on: S2 (services), S3b (databases and their app), the ports helper (listening sockets, Tailscale serve, tunnels)
Kind: root helper, collector and front end
Migration: no new table expected (snapshots `kind = 'apps'` and `kind = 'host'`); if one is needed, it is a new numbered migration
Branch: unit/s4-apps
Build record: D44

## Reads first
- `CLAUDE.md`; decisions D15, D24, D26, D30, D36, D39 to D43; mocks `06-apps.html` and `07-host.html`.
- `run.py` (allow-list, `SERVICE_PROPERTIES`), `collect_services.py`, `ports_helper.py`, `db_helper.py` (`app_from`), `collect_databases.py`, `web/services.js`, `web/databases.js`, `web/overview.js`.

## Rules
1. **Apps** (D40): an app is the owner's services (`SDO_OWN_UNITS`) and their timers that share a name prefix (`app-four-api`, `app-four-collector`, `app-four-backup.timer` = app-four). A database belongs to the app of the unit that holds it open, or of its folder (S3b). Optional `/etc/smartdevops/apps.conf` can rename an app, join or split units and set the health path; the board works without it. A malformed line is reported on the page, not fatal.
2. **Version and deploy** (D41): `WorkingDirectory` is added to the fixed property list (never `Environment`, `ExecStart` or any other new property). The root helper reads, in that folder only: `.git/HEAD`, the branch ref (loose or `packed-refs`), the newest tag pointing at that commit, and only the time and new commit of the last `.git/logs/HEAD` line; never the author, e-mail or message. Else a `VERSION` file (first line, at most 64 characters). Nothing else in the folder is read. A deploy is a new commit or a new install time compared with the previous snapshot; the Deploys tab lists the last 30 days with the next service restart and says "not restarted since" when the code changed and the service did not.
3. **Health** (D42): the app (not root) sends one `GET` to `127.0.0.1:<port>` of the app's listening socket, trying `/api/health`, `/health`, `/healthz`, then `/` (first that answers below 500), or the path from `apps.conf`; 3 s limit; hourly and on Refresh. Only the status code and time are kept, the body is read at most 4 KiB and thrown away. Slower than 1 s is a warning; no answer or 5xx is a problem. Never another method, never a body, never a non-localhost address, no redirects followed.
4. **Reached at**: from the ports helper's data (listening address, Tailscale serve and funnel, tunnel), shown as tags as in mock 06. Public (funnel or tunnel) is counted in the Public tile.
5. **Host page** (D43): a fixed list in the code (Tailscale, Cloudflare Tunnel, SSH, Samba, NFS, remote desktop, mail, Docker), each by unit name; shown only when the unit exists. State from systemd; version from the package list through a new allow-listed `dpkg-query -W -f=...` call with a fixed package list; kind (remote access, sharing, mail, containers); listens from the ports helper; "Used by" from rule 4. Settings files, keys and logins are never read. Serve entries and tunnels are shown on Network (S5), not here.
6. **Overview**: the Apps tile becomes real (apps, running, problems); a stopped app, a failed health check or "not restarted since" is a "Needs a look" item; slow health is a warning.
7. Every existing rule stays: read-only, commands from the allow-list without a shell, everything masked, no real host data in fixtures.
8. **Pages** as mocks 06 and 07 at 1280 px and 375 px, light and dark; menu gains Apps and Host.

## Acceptance criteria
1. Tests with synthetic units, a synthetic app folder tree (a fake `.git` with HEAD, refs, packed-refs, tags and a reflog; a VERSION-only folder; a folder with neither) and a fake HTTP server on localhost for health (fast, slow, 5xx, no answer, redirect not followed). No test touches the real system.
2. Grouping by prefix, `apps.conf` rename/join/split/path, malformed line.
3. The reflog test proves the author, e-mail and message never reach the result.
4. Deploy detection and "not restarted since" from synthetic snapshots.
5. Host page: only installed services listed; version from a faked `dpkg-query`.
6. All earlier tests still pass.
7. On the Pi (owner checks): every app shows with the right version and last deploy; health matches what the app answers; Host page lists the installed host services.
8. Docs: README, architecture, build record D44.

## May touch
`server/smartdevops/run.py` (one property and one `dpkg-query` entry), a new `apps_helper.py` (root, git metadata) and `collect_apps.py`, `collect_services.py` if needed, `ports_helper.py` if needed, `__main__.py`, `config.py`, `web/apps.js`, new `web/host.js`, `web/pages.js`, `web/overview.js`, `web/app.css`, `web/index.html` (menu), `deploy/` (new helper units, `apps.conf.example`, `install.sh`, `check.sh`), `tests/`, `README.md`, `docs/architecture.md`, the D44 row, "Open questions" here.

## Left out
Starting, stopping or restarting anything; reading commit messages, authors or diffs; health checks on public URLs; Network page details (S5); cron jobs outside systemd (later, if wanted).

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

- **Q-S4-1 (builder, 3 Dec 2026): tunnel on "Reached at".** Mock 06 shows "tunnel" for an app behind Cloudflare Tunnel, but which local port a tunnel serves is in the tunnel's settings, which S4 may not read (rule 5). The build shows funnel and tailnet only; the tunnel link is left for Network (S5). Owner to decide when S5 is planned.
- **After the first Pi run (3 Dec 2026):** no app showed a version, because repos sit above the start folder, some services have no start folder, and some apps run from a copy. Owner chose "A": D45.
- **Q-S4-2 (builder): grouping words.** The brief says units "that share a name prefix" form an app; plain prefix matching would join unrelated apps such as `app-one` and `app-two`. The build strips role words (`api`, `worker`, `collector`, `sync`, `backup`, `server`, `db` and similar) from the end of a name and joins a name that starts with another app's name and a dash. A pair that this misses can be joined in `apps.conf`. Owner to say if a different rule is wanted.

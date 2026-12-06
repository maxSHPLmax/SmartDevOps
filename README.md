# SmartDevOps

A read-only web board of the backend on the owner's Raspberry Pi: databases, services, connections, apps and tunnels, reachable from the owner's devices over the private network (Tailscale) only.

## Status

Construction. Built: S0 foundation (store, sign-in, shell, install), S1 overview (health of the Pi), S2 services (systemd services, restarts, memory, ports, timers), UI-1 (DMCockpit look), S3 databases (SQLite files: size, growth, schema, integrity, backups), S3b (databases found automatically), S4 (Apps and Host pages: version, deploys, health, host services) S5 (Network page: entry points, connections, outside services) S6 (Logs page: errors and warnings from the journal), AG-1 (infrastructure handbook), AG-2 (read-only agent access over MCP), ALERT-1 (Telegram alerts), GUIDE-1 (what to do for each item that needs a look) and GUIDE-1b (plain guidance for every mark on every page). PROJ-1 adds the Projects group (your GitHub repositories, where to continue, handovers) and PROJ-2 reads it from several GitHub owners (an account and organizations). NAV-1 groups the menu: Infrastructure, Projects (shown once its pages exist), Alerts and Documents in the rail (bottom bar on a phone), the pages of the open group as tabs under the header, with counts from "Needs a look" and open problems. Decisions in `docs/inception/decisions.md`, plans in `docs/inception/`.

## Tests

From the repository root (Python 3.11 or newer, standard library only):

```
python -m unittest discover -s tests
```

## Run locally (PC)

```
cd server
$env:SDO_DATA_DIR="$PWD\..\.localdata"; $env:SDO_WEB_DIR="..\web"; $env:SDO_SECURE_COOKIE="0"
python -m smartdevops set-password
python -m smartdevops serve
```

Then open http://127.0.0.1:8097.

## Install or update on the Pi

From a checkout on the Pi:

```
sudo bash deploy/install.sh --backup-dir /mnt/backup/smartdevops --serve-port 8446
sudo smartdevops-set-password        # first install only
sudo bash deploy/check.sh
```

Mark your own services in `/etc/smartdevops/smartdevops.env` (unit names without `.service`, comma-separated), then restart:

```
SDO_OWN_UNITS=app-one,app-two
```

The install also sets up the root ports helper (`smartdevops-ports.service`, hourly timer and a `.path` unit for Refresh). It reads which program and unit holds each listening port and writes `/var/lib/smartdevops-ports/ports.json`; the app only reads that file.

### Databases (S3, S3b)

Databases are found automatically: about hourly, and on Refresh, the root databases helper (`smartdevops-dbs.service`) looks in `/var/lib`, `/srv`, `/opt` and the home folders for SQLite files (by file ending, then by the SQLite header), up to 5 folders deep. It skips hidden folders, caches and system data. It shows which service holds each file open, sorts copies (`pre-update`, `backup`, `before`, a date in the name), empty files and leftovers of removed apps onto the "Copies and leftovers" tab, and looks for backup copies by name on the backup drive. A new app's database appears on its own, marked "new" for 7 days.

Each database is opened read-only (`mode=ro`) for sizes, settings, the schema, row counts per table and `PRAGMA quick_check`, never rows. A database in WAL mode without its `-wal` and `-shm` files (its app opens it only per request, or is stopped) is read in SQLite's immutable mode, which creates and changes nothing, because a normal open would create those files; if the file changes during that read, the result is thrown away and read again within the hour (D38).

`/etc/smartdevops/databases.conf` is optional (the install creates it from `deploy/databases.conf.example` and never overwrites it). Use it only to give a database a name, an app or a backup folder, to add one outside the searched folders, or to hide a file:

```
# name     app         file                               backup folder (or -)
notes      notes-api   /srv/notes/data/notes.db           /mnt/backup/notes
ignore /srv/notes/data/notes-old.db
```

### Apps and Host (S4)

An app is your services (`SDO_OWN_UNITS`) and their timers that share a name: words such as `api`, `worker`, `collector`, `sync`, `backup` or `server` at the end are dropped, so `app-four-api`, `app-four-collector` and `app-four-backup.timer` form the app `app-four`. Each app shows its state, restarts, version, last deploy, health, where it is reached and its databases.

Version and deploys come from the root apps helper (`smartdevops-apps.service`, hourly and on Refresh): for each service's `WorkingDirectory` it reads only git metadata (`HEAD`, the branch ref, tags on that commit, and the time and commit of the last `logs/HEAD` line, never the author, e-mail or message) or else the first line of a `VERSION` file. It looks in the start folder and up to two folders above it; for a service without a start folder it uses the folder of the app's database; a `folder` line in `apps.conf` names the repo of an app that runs from a copy (D45). It writes `/var/lib/smartdevops-apps/apps.json`. A deploy is a new commit or VERSION; the Deploys tab says "not restarted since" when the code changed but the service did not restart.

The health check is one `GET` from the app (not root) to `127.0.0.1` on the app's own port: `/api/health`, `/health`, `/healthz`, then `/`, 3 s in all, status code and time only; slower than 1 s is a warning, no answer or 5xx a problem. No redirect is followed, no other address is asked.

The Host page lists the known host services that are installed (Tailscale, Cloudflare Tunnel, SSH, remote desktop, Samba, NFS, Postfix or Exim, Docker) with state, version from `dpkg-query` and where they listen. Settings files, keys and logins are never read.

`/etc/smartdevops/apps.conf` is optional (created from `deploy/apps.conf.example`, never overwritten):

```
app notes = notes-api notes-worker notes-sync.timer   # name, join or split
health notes /status                                  # health path
health app-two off                                    # no health check
folder notes /srv/notes-repo                          # repo of an app that runs from a copy
uses notes Payment API api.pay.example.com:443        # an outside service the app uses (Network page)
```

### Network (S5)

The Network page lists every way into the Pi: Tailscale Funnel entries (public), Cloudflare Tunnel routes (public, declared by you), Tailscale serve entries (tailnet) and ports open on the LAN. Localhost-only ports are not entry points. A public entry seen for the first time is marked "new" for 7 days and goes to "Needs a look"; the first reading after the upgrade is the baseline. A port that is published through a proxy and also open on the LAN is a problem; one of your services on the LAN is a warning. "Target answers" is the app's health check or one local `GET /`; public URLs are never called.

It also shows established TCP connections per service (in, out; localhost, tailnet, LAN, internet; "in via funnel" and "in via tunnel"), and the outside services each app declares with `uses` lines in `apps.conf`: connected now, last seen, or not seen in 24 h. Addresses are kept for the current reading only.

All of it comes from the root ports helper, hourly and on Refresh. The Cloudflare routes cannot be read on the Pi (the tunnel is set up by token), so you list them in `/etc/smartdevops/network.conf` (root, 0600, never created or overwritten by `install.sh`; see `deploy/network.conf.example`):

```
route grades.example.org        http://localhost:5001
route hooks.example.com/api     http://127.0.0.1:9100
```

The host names in `uses` lines are looked up once per helper run; that is the only name lookup the board makes.

A Cloudflare quick tunnel (`cloudflared tunnel --url http://localhost:<port>`, no account, a random `*.trycloudflare.com` address) needs no line in `network.conf`: the ports helper finds it in the start command of `cloudflared.service` and takes the current address from its journal (S5b, D55). It shows as a public entry "quick tunnel" with a warning (no Cloudflare login, no fixed address); a new address after a restart is the same entry. The app behind it is tagged "quick tunnel" in Apps, Reached at, and counts as public there.

Whether the Cloudflare tunnel is connected comes from cloudflared itself (S5c, D59): the board finds cloudflared's local metrics port in the listening sockets and asks it `GET /ready` once per reading (only `status` and `readyConnections` are kept). The Host page's Cloudflare row says "tunnel up · N connections to Cloudflare", "tunnel down" (a problem in "Needs a look") or "tunnel state unknown". cloudflared talks QUIC over UDP, so `ss` cannot count its connections. Of the start command only the `--url` value is kept; a named tunnel's token is never stored.

### Logs (S6)

The root logs helper (`smartdevops-logs.service`, `.timer`, `.path`: about hourly and on Refresh) runs two allow-listed `journalctl` calls for the last 24 hours that return only time, priority, unit, identifier and message: every unit at warning and above, and each of your services (`SDO_OWN_UNITS`) at any priority. For your services a line also counts as an error when it starts a Python traceback or has `ERROR` or `CRITICAL` as its level word, and as a warning with `WARNING`, because systemd stores stderr at priority 6 (D63). Repeats are grouped (numbers, addresses, ids and paths ignored), a traceback is one entry, and every text is masked (key=value, bearer tokens, URL credentials, JWT-like strings, e-mail addresses, long hex or base64 runs) before `/var/lib/smartdevops-logs/logs.json` is written. Of the env file the helper reads only the `SDO_OWN_UNITS` line. The Logs page keeps 7 days of hourly counts per group; an error of your app in 24 h is a warning in "Needs a look", a kernel under-voltage or out-of-memory kill a problem. `check.sh` shows the helper's last run. Each call reads at most 20000 lines (16 MiB); when one reaches that limit the page says the counts are a lower bound (S6b, D71). A line of a user service is shown under its user manager and that service, such as "user@1000 · app-five-vnc" (D72).

### Handbook (AG-1)

The Handbook page (and `GET /api/handbook.md`, a Markdown download) is written on request from the board's latest readings: this Pi, apps, ports in use and the next free ones (local app port, `tailscale serve` port, Funnel ports), exposure, databases and backups, host services, a checklist for adding a new app filled with live values, and the current "Needs a look" items. It reads nothing new and stores nothing. Your own notes go in `/etc/smartdevops/handbook.md` (optional, root-owned, readable by the app; `install.sh` copies only `handbook.md.example`); they appear under "House rules". **The handbook names real hosts, ports and paths: keep it private and never commit it to a public repository.** Give it to an agent by pasting it or from a private folder.

### Agent access (AG-2)

An agent (Claude Code in another project) can ask the board for the same facts as the Handbook through a read-only MCP endpoint at `https://<board on the tailnet>/mcp`. Tools: `handbook`, `free_ports`, `check_port`, `apps`, `needs_a_look`; none changes anything. Each agent gets its own token, made on the Pi and shown once:

```
sudo smartdevops-agent-token add laptop-claude
```

On the computer where the agent runs, add it to **your user settings** (never a project's `.mcp.json`, which may be committed):

```
claude mcp add --scope user --transport http smartdevops https://<board on the tailnet>/mcp --header "Authorization: Bearer <token>"
```

`sudo smartdevops-agent-token list` shows names and last use; `remove <name>` revokes one. The Handbook page's Agent access tab shows the tokens and the calls of the last 7 days (tool and argument names only). The endpoint answers MCP revisions 2025-03-26, 2025-06-18 and 2025-11-25 (D96).

### Alerts (ALERT-1)

The board sends a Telegram message when its "Needs a look" list gets a new problem, once a day while a problem stays open, once when it clears, and a 07:00 summary when warnings are open. **A message holds counts and area names only** (for example "SmartDevOps: 1 new problem (Pi). 3 warnings open."); no names, ports, paths or log text leave the Pi. To turn it on: make a bot with @BotFather, send it one message, read your chat id from `https://api.telegram.org/bot<token>/getUpdates`, put `SDO_TELEGRAM_TOKEN` and `SDO_TELEGRAM_CHAT` in `/etc/smartdevops/smartdevops.env`, run `install.sh` again, then:

```
sudo smartdevops-alert-test
```

Summary time, quiet hours (they hold the summary and reminders, not new problems) and the daily cap (6) are settings in the same file. The Alerts page shows what is open, mutes ("Mute 7 d") and the exact text sent in the last 7 days. The board's outside calls are this one HTTPS POST to `api.telegram.org` and, since PROJ-1, the read-only GitHub reading below (`api.github.com`).

### What to do (GUIDE-1)

Click an item in "Needs a look" (overview) or on the Alerts page to see what it means, commands to check the cause and commands to fix it, each with a Copy button; fixes that change the Pi start with `sudo` and say so. The board runs nothing: you run the commands in an SSH window. The texts are written into the board for each kind of item (`server/smartdevops/guide.py`), with your names filled in; agents get the same text through the `needs_a_look` tool.

GUIDE-1b makes the guidance plain and puts it everywhere:

- Every item and every mark first answers **"Is it serious?"**: act now, look soon, usually fine, or for information, with one sentence on what it means for you. In "Needs a look" this shows as a pill next to the item.
- Then **what the board saw** (the real address, file, unit or number), **what it means** in plain words, and the commands to check and fix. Each command's note says what to look for in its output.
- Technical words (systemd, timer, port, LAN, funnel, tunnel, WAL, journal...) are dotted: click or tap one for a short explanation.
- A health check or a public entry is explained by its answer: 404 means "running, wrong address", 401/403 a login, 3xx a redirect, 5xx an error inside the app, no answer "down or stuck".
- On Services, Host, Databases, Apps, Network and Logs, the detail pane of a marked row explains the mark the same way. Marks of rows without a detail pane (timers, deploys, copies) and of the page itself (a failed reading, a settings line not understood, the line limit) are listed in a card that opens like "Needs a look".
- Log messages are explained from a fixed table of common ones (connection refused, timed out, permission denied, no space, address in use, name resolution, certificate, database locked, out of memory, under-voltage, Python traceback, systemd failure lines); other messages get a general text.

### Projects (PROJ-1, PROJ-2)

The Projects group (Projects, Where to continue, Handovers) shows your GitHub repositories as projects: what each is, its newest handover (`docs/handover/`), unmerged `unit/*` branches, and a **Copy prompt** button with the prompt that ends the last chat. The board reads GitHub itself every 15 minutes and keeps what it read in its own store. **GET only, `api.github.com` only, nothing is ever written to GitHub**; it shows what is pushed, not what exists only on your PC. It reads only `CLAUDE.md`, the files in `docs/handover/`, `docs/inception/queue.md`, the branch list and the open pull requests. All text is masked before it is stored or shown. Project states are not part of "Needs a look", the alerts or the agent tools.

**Several owners (PROJ-2).** `SDO_GITHUB_OWNER` takes a comma-separated list of GitHub accounts and organizations, for example `maxSHPLmax,DMCockpit`. A fine-grained token has exactly one resource owner, so each owner has its own token: `SDO_GITHUB_TOKEN` belongs to the **first** owner in the list (a PROJ-1 setup keeps working unchanged) and `SDO_GITHUB_TOKEN_<LOGIN>` to any owner (the login in capitals, every character outside A-Z and 0-9 an underscore: `DMCockpit` gives `SDO_GITHUB_TOKEN_DMCOCKPIT`; it wins over `SDO_GITHUB_TOKEN` for the first owner as well). An owner without a token is read for public repositories only. Repositories are shown as `owner / name` once there is more than one owner. One owner's failure (token refused, rate limit, timeout) never stops the others: that owner gets its own notice and keeps its last data. When a fine-grained token expires in 14 days or less, the Projects page says so quietly ("Token of DMCockpit expires 20 Dec 2026"); there is no alert for it.

On your PC (PowerShell), to get the code onto `main` and try it without a token (public repositories only; set a password first as under "Run locally"):

```
cd D:\Projects\SmartDevOps; git switch main; git merge --no-ff unit/proj-2; python -m unittest discover -s tests; git push origin main
cd server; $env:SDO_DATA_DIR="$PWD\..\.localdata"; $env:SDO_WEB_DIR="..\web"; $env:SDO_SECURE_COOKIE="0"; $env:SDO_GITHUB_OWNER="your-github-login,your-organization"; python -m smartdevops serve
```

For private repositories, make a **fine-grained token** on github.com (Settings, Developer settings, Personal access tokens, Fine-grained tokens) **once per owner**: choose the owner as "Resource owner" (your account, or the organization), only the repositories to show, Repository permissions Contents = Read-only and Metadata = Read-only, nothing else, and note the expiry date. An organization may need one of its owners to approve the token first (the organization's settings, Personal access tokens). A classic token cannot be limited to read-only and is not used. Keep it out of chats, files in the repository and your PC's history; it goes only into the Pi's settings file.

On the Pi (bash), after `git pull` in the checkout:

```
sudo nano /etc/smartdevops/smartdevops.env      # add SDO_GITHUB_OWNER=<your login>,<organization>  SDO_GITHUB_TOKEN=<token of the first owner>  SDO_GITHUB_TOKEN_<ORGANIZATION>=<token of the organization>  optionally SDO_GITHUB_DENY=name1,<owner>/name2
sudo bash deploy/install.sh
sudo systemctl restart smartdevops
sudo journalctl -u smartdevops -n 20 --no-pager  # no token appears in the log
```

The store is migrated (0007) when the service starts: the project cache is emptied and filled again by the first reading. The first reading happens a minute after the start; Refresh asks for one. `SDO_GITHUB_INTERVAL` (default 900, at least 300) changes the pace. Without `SDO_GITHUB_OWNER` the pages say "Projects off: no GitHub owner set". A wrong token shows "GitHub does not accept the token" with its guide (with several owners the notice names the owner and the setting to renew, for example `SDO_GITHUB_TOKEN_DMCOCKPIT`); the rate limit shows "GitHub rate limit, resets HH:MM". `SDO_GITHUB_DENY` takes `name` (hides it under every owner) or `owner/name` (one owner), in any case.

The app binds to 127.0.0.1 and is published to the tailnet with `tailscale serve` (never `funnel`). It runs as the system user `smartdevops`, without root and without a login shell.

## How the work is done

Same process as DMCockpit 2: decisions and mocks first, then one small unit at a time after the owner's "please implement". Rules in `CLAUDE.md`, the design session in `docs/inception/design-session.md`, the architecture in `docs/architecture.md`.

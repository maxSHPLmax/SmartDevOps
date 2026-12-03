# Decision log

One row per decision or delivered unit, appended at the end. IDs are never reused. When this file reaches 100 rows, the next rows go to `decisions-2.md` (and so on), and this line names the newest file. A build record row is written by the builder with the ID reserved in its brief.

| ID | Date | Decision |
|---|---|---|
| D1 | 3 Dec 2026 | SmartDevOps is built with the same approach and lifecycle as DMCockpit 2: Inception, then Construction one unit at a time (rules, mock, "Looks good", brief, "please implement", build with tests), then Operations on the Pi. |
| D2 | 3 Dec 2026 | Scope: information about the backend on the Raspberry Pi: databases, services, connections, apps, tunnels and similar. |
| D3 | 3 Dec 2026 | Read-only for now. The app takes no action on the Pi. |
| D4 | 3 Dec 2026 | It runs on the Pi and must be reachable from the owner's different devices. |
| D5 | 3 Dec 2026 | Work is done in Claude Code on the owner's PC (`D:\Projects\SmartDevOps`): a design session on `main` and a builder per `unit/<name>` branch, as in DMCockpit. |
| D6 | 3 Dec 2026 | One user only: the owner. No roles. |
| D7 | 3 Dec 2026 | Stack as DMCockpit: Python 3.11+ standard library, SQLite with numbered migrations, plain JavaScript with strict CSP, `unittest` with synthetic fixtures, systemd install on the Pi. |
| D8 | 3 Dec 2026 | The decision log is its own file (this one) and splits every 100 rows, so a session never has to search one very large file. |
| D9 | 3 Dec 2026 | The DMCockpit runner and board are ported later as unit OPS-1. Until then the owner merges and pushes. |
| D10 | 3 Dec 2026 | Gate 1 passed: Inception approved by the owner. Assumptions A1 to A7 in `inception.md` are confirmed as written. |
| D11 | 3 Dec 2026 | Databases: SQLite only on the Pi (PostgreSQL removed by the owner). Per database the board shows size, growth, tables with row counts, schema version, integrity check, and last backup with its target. Files are opened read-only; rows are never read. |
| D12 | 3 Dec 2026 | Tunnels: Tailscale serve and funnel entries and the Cloudflare Tunnel. Every entry is marked public or private, with its target and whether the target answers. Public entries are highlighted. |
| D13 | 3 Dec 2026 | Connections: both listening sockets with their scope (localhost, tailnet, every interface; anything beyond localhost and tailnet is flagged) and established connections, and a declared list of outside dependencies per app whose health is taken from the apps' own records. The board never calls an outside service. |
| D14 | 3 Dec 2026 | No Docker support (not installed). Revisit only through a read-only socket proxy. |
| D15 | 3 Dec 2026 | Apps: every app service, timer and cron job of the owner's apps, plus host services (Tailscale, Cloudflare Tunnel, Samba, remote desktop, SSH, mail, NFS). Per app: state and since when, restarts, deployed commit or tag, last deploy, URL and exposure, health check. Apps not deployed (GymTracker) are left off until they are. |
| D16 | 3 Dec 2026 | History: current state plus trends of disk, memory, CPU temperature, restarts per service and database size, sampled every 5 minutes and kept 30 days, written to the backup stick rather than the SD card where possible. |
| D17 | 3 Dec 2026 | Alerts: not in the first release; considered after S1 to S6. |
| D18 | 3 Dec 2026 | Mock 01 (shell and overview) approved by the owner ("Overview looks good"). |
| D21 | 3 Dec 2026 | Sign-in is by password (salted hash, lock-out, secure session cookie), on top of tailnet-only access. Not by Tailscale identity alone. |
| D19 | 3 Dec 2026 | Build record S0 (foundation): store with migrations, password sign-in with lock-out, security headers, masking, allow-listed command runner, web shell from mock 01, hardened systemd units, install and check scripts, daily backup. 40 unit tests pass on Windows (Python 3.12). Not verified on the Pi yet. Branch `unit/s0-foundation`. |
| D20 | 3 Dec 2026 | Build record S1 (overview): collector `host` (proc, sys, statvfs, four allow-listed read-only commands, backup results from a fixed property list only), migration 0002 (snapshot, sample, 30-day pruning), `/api/overview` and `/api/refresh`, overview page from mock 01 with placeholder tiles for S2 to S6. 52 unit tests pass on Windows (Python 3.12); page checked at 1280 px and 375 px with synthetic data. Not verified on the Pi yet; throttling is expected to show as unknown under `PrivateDevices=true`. Branch `unit/s1-overview` (on top of `unit/s0-foundation`). |
| D22 | 3 Dec 2026 | S0 and S1 deployed on the Pi and checked by the owner: service active as `smartdevops`, health answers, not on funnel, page opens on the PC over the tailnet. Open: `install.sh` did not create the `tailscale serve` entry (added by hand); cause not known yet. Throttling and backup result shown on the live page not yet confirmed. |
| D23 | 3 Dec 2026 | Mock 02 (Services) approved by the owner ("looks good"). |
| D24 | 3 Dec 2026 | Ports per service come from a small root-only helper (`smartdevops-ports.service`, a oneshot that writes the output of `ss -ltnpH` to a file the app may read). It runs about hourly and when the owner presses Refresh: the app requests a run by touching a file that a root `.path` unit watches. The app itself stays non-root. |
| D25 | 3 Dec 2026 | "Your" services are a list in the env file (`SDO_OWN_UNITS`), editable by the owner; every other service is "system". |
| D26 | 3 Dec 2026 | The owner opens the board rarely: slow collections (ports, later databases, apps) run about hourly plus on Refresh. Host health keeps its 5-minute samples (D16). |
| D27 | 3 Dec 2026 | Goal added: besides the board, SmartDevOps feeds an infrastructure agent. It gathers what runs on the Pi into documentation, so that when the owner starts a new app, an agent can join the work and support it with infrastructure facts (ports in use, services, tunnels, backups, conventions). Proposed units AG-1 and AG-2 in `inception.md` section 10; the approach is open (Q8). |
| D28 | 3 Dec 2026 | Reserved: build record of unit S2. |
| D29 | 3 Dec 2026 | Q8 answered: agents get the facts through the infrastructure handbook first (AG-1); live access (AG-2) comes after it. |

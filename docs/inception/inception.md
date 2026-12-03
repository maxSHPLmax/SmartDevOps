# SmartDevOps: Inception

Phase: **Inception**. Started 3 December 2026. Status: **approved, gate 1 passed on 3 December 2026 (D10)**. Nothing here is built. Everything marked *proposed* needs the owner's decision.

No secrets, real host names, IP addresses or other real host data belong in this file.

## How we work

Same as DMCockpit 2, in three phases, each ending in a gate the owner approves in chat:

1. **Inception** (this file): intent, decisions, assumptions, user stories, units of work. Gate 1 = "Inception approved".
2. **Construction**, one unit at a time: rules, mock, "Looks good" on the mock, brief, "please implement", build with tests on `unit/<name>`, the owner merges and pushes.
3. **Operations**: deploy on the Pi, check on the live system, record what is still unverified.

Rules that keep context across sessions: notes live in the repository; decisions are appended to `decisions.md`; every chat ends with a handover in `docs/handover/`; nothing is implemented before the owner says so.

## 1. Intent

One page, opened from the PC or the phone, that shows what runs on the Raspberry Pi backend and whether it is healthy: databases, services, connections, apps, tunnels and the machine itself. Read-only (D3), for the owner only (D6).

## 2. Decisions so far

D1 to D17 in `decisions.md` (3 December 2026).

## 3. Current state

The repository is empty apart from these documents. The Pi already runs DMCockpit (`/opt/dmcockpit`, systemd, backups to an external drive, reached over Tailscale), so it is the first app SmartDevOps will show.

## 4. Assumptions (confirmed, D10)

| ID | Assumption |
|---|---|
| A1 | Access from other devices is over Tailscale, like DMCockpit. No public URL. |
| A2 | SmartDevOps runs **on the Pi it watches**, so it reads the state locally (systemd, `/proc`, sockets, files) and needs no SSH and no agent. |
| A3 | It runs as its own system user with only the read rights it needs (for example the `systemd-journal` group to read logs). Not root. |
| A4 | Collected state is stored as snapshots in its own SQLite file, refreshed every few minutes and on demand; history is kept for 30 days **[TBD]**. |
| A5 | Other apps' databases are opened read-only (`mode=ro`), and only metadata is read (size, tables, row counts, schema version, last backup), never rows. |
| A6 | Values that could be secret (environment variables, unit `Environment=` lines, connection strings) are masked before they are stored. |
| A7 | The page works on a phone screen as well as on the PC. |

## 5. Questions (answered, D11 to D17)

| ID | Question |
|---|---|
| Q1 | **Databases:** which ones run on the Pi (the SQLite files of DMCockpit, PostgreSQL, others)? What do you want to see for each: size, tables and row counts, schema version, last backup? |
| Q2 | **Tunnels:** which kind (Tailscale, Cloudflare Tunnel, SSH tunnels, other)? |
| Q3 | **Connections:** do you mean the ports open on the Pi and who is connected, or the outside services your apps talk to (Atlassian, Gmail, Telegram, Claude), or both? |
| Q4 | **Docker:** do containers run on the Pi? Reading Docker needs the `docker` group, which is as strong as root; the safer option is a read-only socket proxy. |
| Q5 | **Apps:** which apps besides DMCockpit should be listed, and what about each (version or commit, last deploy, URL, health check)? |
| Q6 | **History:** is the current state enough, or do you want trends (disk, memory, restarts) over days? |
| Q7 | **Alerts:** a Telegram notice when something is down (counts only, like DMCockpit), now or later? |

### 5.1 Answers (3 December 2026, approved as D11 to D17)

Read first from the owner's repositories, then checked against a read-only inventory of the Pi that the owner ran the same day (running services, timers, listening sockets, Tailscale serve and funnel status, disks, database files). Host names, addresses, ports, users and paths are left out on purpose: this repository is public.

The Pi runs Debian 13 on an SD card (about half full), with a USB stick for backups. It runs more than the repositories show.

| ID | Proposed answer | Evidence |
|---|---|---|
| Q1 | **SQLite only** (after cleanup). SQLite files: DMCockpit, the heat pump app (system of record, a staging copy and a stray empty file), the school-grades dashboard, Mimika, and two old copies. A PostgreSQL 17 server with one empty leftover database was found and **removed** by the owner on 3 December 2026 (final dump kept on the backup stick). No other database servers. No InfluxDB. Show per database: size, growth, tables with row counts, schema version, integrity check, last backup and where it went. If a database server is installed again, it gets its own tile. | Inventory: database files, running units |
| Q2 | **Tailscale and Cloudflare Tunnel.** Tailscale: three entries are **Funnel (public)**: the heat pump API, the grades dashboard and Mimika; two are tailnet only: DMCockpit and a second entry for the grades dashboard. A `cloudflared` service also runs; it is configured by token, so its routes live in the Cloudflare dashboard and cannot be read on the Pi **[TBD]**. No WireGuard or SSH tunnels. Show every entry, **public or private**, its target, and whether the target answers. | Inventory: serve and funnel status, running units |
| Q3 | **Both.** (a) Listening sockets with their scope (localhost, tailnet, every interface) and established connections by process. Several services listen on every interface today, including file sharing and remote desktop; the board should flag every non-localhost, non-tailnet listener. (b) Outside dependencies as a declared list per app (Tauron, Open-Meteo, PVGIS, PSE, Telegram bots, Google Drive, GitHub, Atlassian, Claude, Librus; LAN devices: eBUS adapter, Tapo plug and hub, LG TV, room sensor boards), with their health taken from the apps' own records, never by calling the services. | Inventory: listening sockets; heat pump interfaces I-01 to I-11 |
| Q4 | **No Docker** (not installed). Leave it out. | Inventory |
| Q5 | Apps (systemd): DMCockpit, heat pump API, heat pump database server, heat pump door monitor, `ebusd`, the school-grades dashboard, Mimika. Timers: heat pump autodeploy and collector, DMCockpit backup. About a dozen cron jobs. **GymTracker is not deployed** and is left off until it is. The unused fitness API "bfit180" and its Funnel path were removed by the owner on 3 December 2026. The old Grafana monitor is not running. Host services worth a tile: Tailscale, Cloudflare Tunnel, Samba, remote desktop (RDP and VNC), SSH, mail transport, NFS. Per app: state and since when, restarts, deployed commit or tag, last deploy time, URL and exposure, health check result. | Inventory: running units and timers |
| Q6 | Current state plus **light trends**: disk, memory, CPU temperature, restarts per service and database size, sampled every 5 minutes, kept 30 days. Written to the USB stick, not the SD card, where possible. | Recommendation; SD card wear is the limit |
| Q7 | **Later**, after S1 to S6. The heat pump app already has a Telegram "system" channel. | Heat pump notification module |

### 5.2 Still open

- What the Cloudflare Tunnel publishes (only visible in the Cloudflare dashboard) **[TBD]**.
- The repository of the heat pump database server (a Python process listening on every interface) **[TBD]**.
- Whether a non-root user can read Tailscale serve and funnel status **[TBD]**.
- How SmartDevOps reads databases and logs that live in the owner's home directory without broad rights (a read-only group or ACL on named files) **[TBD]**.
- How to list cron jobs without root (cron entries in the journal are the likely answer) **[TBD]**.

## 6. User stories (proposed)

| ID | Story |
|---|---|
| US1 | From my phone I see at a glance whether the Pi is healthy: uptime, CPU, memory, disk, temperature, last backup. |
| US2 | I see every service I care about with its state, since when, restart count and the ports it listens on. |
| US3 | I see each database with its size, location, schema version and last backup. |
| US4 | I see each app with its version, last deploy, URL and whether its health check answers. |
| US5 | I see the tunnels and private-network links and whether they are up. |
| US6 | I see which ports are open on the Pi and which connections are established. |
| US7 | I see the latest errors in the log of a service without opening a terminal. |

## 7. Units of work (proposed order)

Mock order: the shell and the overview page first, then one page per area.

| Unit | Content |
|---|---|
| S0 | Foundation: repository layout, store and migrations, single-user sign-in, web shell, systemd install and backup on the Pi, test command |
| S1 | Overview: health of the Pi (US1) and one tile per area |
| S2 | Services: systemd units, state, restarts, ports (US2) |
| S3 | Databases (US3) |
| S4 | Apps (US4) |
| S5 | Network: open ports, connections, tunnels (US5, US6) |
| S6 | Logs: latest errors per service (US7) |
| OPS-1 | Port the runner and the board from DMCockpit |

## 8. Risks

| Risk | Answer |
|---|---|
| A read right that is too broad (Docker group, root) turns a read-only board into a way to control the Pi. | A3, Q4: own user, least rights, allow-listed commands without a shell. |
| A secret shown on the page or stored in a snapshot. | A6, hard rule in `CLAUDE.md`, a test that fails on unmasked values in fixtures. |
| A unit file on the Pi keeps a token in an inline `Environment=` line, so reading a unit's environment (for example `systemctl show`) would expose it. | Never read the environment of a unit; read only named, non-secret properties (allow-list), and mask anyway (A6). |
| Three apps are published to the internet through Tailscale Funnel, and a Cloudflare Tunnel runs; a mistake there is the biggest exposure on the Pi. | The board marks every funnel entry as public, in its own colour, on the overview. |
| This repository is public on GitHub. | No real host names, addresses, ports, users or paths in any committed file (hard rule in `CLAUDE.md`). |
| The board slows down the Pi (SD card writes, frequent polling). | Snapshots every few minutes, small history, write to the external drive where possible **[TBD]**. |

## 9. Gates

| Gate | State |
|---|---|
| Gate 1: Inception approved | Passed 3 December 2026 (D10) |

## 10. Infrastructure agent (D27, proposed)

Intent: SmartDevOps is also the memory of the Pi for agents. When the owner starts a new app, an agent (Claude Code in that app's repository) can ask what runs on the Pi and how things are done there, and get correct, current answers: free ports, existing services and their users, tailnet and funnel entries, databases and their backups, install conventions (system user, `/opt`, `/var/lib`, hardened unit, `tailscale serve`), known risks.

| Unit | Content (proposed) |
|---|---|
| AG-1 | **Infrastructure handbook**: the app writes a Markdown handbook from its latest snapshots (one page per area plus "how to add a new app on this Pi"), served behind sign-in and downloadable. Masked like every other output. Never committed to this public repository. |
| AG-2 | **Agent access**: a read-only MCP server (or a read-only JSON endpoint with its own token) that an agent in another project can query over the tailnet: inventory, free ports, conventions, the handbook. No write tools. |

| ID | Question |
|---|---|
| Q8 | How should agents reach the facts? **Answered (D29): the handbook first (AG-1), then live access (AG-2).** |

Real host data appears only inside the running app (behind sign-in on the tailnet) and in what it serves, never in this repository.

# SmartDevOps: Inception

Phase: **Inception**. Started 3 December 2026. Status: **draft 0.1, gate 1 not yet passed**. Nothing here is built. Everything marked *proposed* needs the owner's decision.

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

D1 to D9 in `decisions.md` (3 December 2026).

## 3. Current state

The repository is empty apart from these documents. The Pi already runs DMCockpit (`/opt/dmcockpit`, systemd, backups to an external drive, reached over Tailscale), so it is the first app SmartDevOps will show.

## 4. Assumptions (proposed, to confirm)

| ID | Assumption |
|---|---|
| A1 | Access from other devices is over Tailscale, like DMCockpit. No public URL. |
| A2 | SmartDevOps runs **on the Pi it watches**, so it reads the state locally (systemd, `/proc`, sockets, files) and needs no SSH and no agent. |
| A3 | It runs as its own system user with only the read rights it needs (for example the `systemd-journal` group to read logs). Not root. |
| A4 | Collected state is stored as snapshots in its own SQLite file, refreshed every few minutes and on demand; history is kept for 30 days **[TBD]**. |
| A5 | Other apps' databases are opened read-only (`mode=ro`), and only metadata is read (size, tables, row counts, schema version, last backup), never rows. |
| A6 | Values that could be secret (environment variables, unit `Environment=` lines, connection strings) are masked before they are stored. |
| A7 | The page works on a phone screen as well as on the PC. |

## 5. Questions (open)

| ID | Question |
|---|---|
| Q1 | **Databases:** which ones run on the Pi (the SQLite files of DMCockpit, PostgreSQL, others)? What do you want to see for each: size, tables and row counts, schema version, last backup? |
| Q2 | **Tunnels:** which kind (Tailscale, Cloudflare Tunnel, SSH tunnels, other)? |
| Q3 | **Connections:** do you mean the ports open on the Pi and who is connected, or the outside services your apps talk to (Atlassian, Gmail, Telegram, Claude), or both? |
| Q4 | **Docker:** do containers run on the Pi? Reading Docker needs the `docker` group, which is as strong as root; the safer option is a read-only socket proxy. |
| Q5 | **Apps:** which apps besides DMCockpit should be listed, and what about each (version or commit, last deploy, URL, health check)? |
| Q6 | **History:** is the current state enough, or do you want trends (disk, memory, restarts) over days? |
| Q7 | **Alerts:** a Telegram notice when something is down (counts only, like DMCockpit), now or later? |

### 5.1 Proposed answers (from the owner's repositories, 3 December 2026, not yet confirmed)

Read from the deploy scripts, unit files, crontab copies and architecture documents of the owner's repositories. They describe what *should* run; what really runs on the Pi is not verified yet (see 5.2). Host names, addresses, ports and paths are left out on purpose: this repository is public.

| ID | Proposed answer | Evidence |
|---|---|---|
| Q1 | All databases are **SQLite files**, one per app: DMCockpit, GymTracker, the heat pump app (system of record, plus a staging copy), the school-grades dashboard and the Mimika backup server. No PostgreSQL or InfluxDB (the heat pump app rejected both in its ADR-02). Show per file: size, growth, tables with row counts, schema version, integrity-check result, last backup and where it went. | Unit files and env examples of each app; heat pump architecture ADR-02 |
| Q2 | **Tailscale only.** Two kinds: `tailscale serve` (private to the tailnet: DMCockpit, GymTracker, Mimika) and `tailscale funnel` (public HTTPS on the internet: the heat pump API with bearer tokens, the grades dashboard with a password). The heat pump app runs a funnel watchdog that restarts `tailscaled`. No Cloudflare Tunnel, WireGuard or SSH tunnels found. Show each serve and funnel entry, whether it is **public or private**, its target, and whether the target answers. | Install scripts of each app; heat pump funnel watchdog |
| Q3 | **Both.** (a) Listening sockets, flagged when bound beyond localhost, and established connections by process. (b) Outside dependencies as a declared list per app (Tauron, Open-Meteo, PVGIS, PSE, Telegram bots, Google Drive, GitHub, Atlassian, Claude, Librus; LAN devices: eBUS adapter, Tapo plug and hub, LG TV, room sensor boards), with their health taken from the apps' own records (last successful import, last backup upload), never by calling the services. | Heat pump architecture interfaces I-01 to I-11; DMCockpit and grades dashboard docs |
| Q4 | **No Docker** in any repository. Leave Docker out; add it later through a read-only socket proxy only if containers appear. | No match for docker or compose in any repository |
| Q5 | Six apps: DMCockpit, GymTracker, heat pump API (with staging and the tag-driven autodeploy timer), heat pump door monitor, school-grades dashboard, Mimika backup server; plus `ebusd` as a system service and about ten cron collectors of the heat pump app. Per app: systemd state and since when, restarts, deployed git commit or tag, last deploy time, URL and exposure (serve or funnel), result of its health check. The old heat pump Grafana monitor is probably retired **[TBD]**. | Unit files, timers, crontab copy, install scripts |
| Q6 | Current state plus **light trends**: disk, memory, CPU temperature, restarts per service and database size, sampled every 5 minutes, kept 30 days. Nothing finer. | Recommendation; SD card wear is the limit |
| Q7 | **Later**, after S1 to S6. The heat pump app already has a Telegram "system" channel; SmartDevOps should not add a second noisy channel before the board itself is trusted. | Heat pump notification module |

### 5.2 Not determined from the repositories

- What actually runs on the Pi today, and anything not kept in a repository (other system services, the old Grafana monitor, OS version, disk layout).
- Whether `tailscale serve status` and `tailscale funnel status` can be read by a non-root user.
- How SmartDevOps can read the heat pump app's database and logs, which live in the owner's home directory, without broad rights (a read-only group or ACL on named files) **[TBD]**.
- How to list cron jobs without root (the cron entries in the journal are the likely answer) **[TBD]**.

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
| Two apps are published to the internet through Tailscale Funnel; a mistake there is the biggest exposure on the Pi. | The board marks every funnel entry as public, in its own colour, on the overview. |
| This repository is public on GitHub. | No real host names, addresses, ports, users or paths in any committed file (hard rule in `CLAUDE.md`). |
| The board slows down the Pi (SD card writes, frequent polling). | Snapshots every few minutes, small history, write to the external drive where possible **[TBD]**. |

## 9. Gates

| Gate | State |
|---|---|
| Gate 1: Inception approved | Open |

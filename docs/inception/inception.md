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
| The board slows down the Pi (SD card writes, frequent polling). | Snapshots every few minutes, small history, write to the external drive where possible **[TBD]**. |

## 9. Gates

| Gate | State |
|---|---|
| Gate 1: Inception approved | Open |

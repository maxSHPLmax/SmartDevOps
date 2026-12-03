# Working rules for this repository

SmartDevOps is a read-only web board of the owner's backend on the Raspberry Pi (databases, services, connections, apps, tunnels). It follows the same process as DMCockpit 2 (`D:\Projects\dmcp`).

## Process
1. Discuss and decide in `docs/inception/`. Each decision gets an ID (D1, D2, ...) in `docs/inception/decisions.md`.
2. Show every screen as a mock (a small self-contained HTML file with synthetic data) first.
3. Build only after the owner says "please implement". A mock approval ("Looks good") is not that.
4. Build in small units. Each unit ends with tests, updated docs and a short report.
5. The builder commits on its own `unit/<name>` branch when a unit is finished and its tests pass, and never pushes or merges. The owner merges and pushes (until the runner is ported, unit OPS-1).

## Hard rules
- **Read-only.** The app never changes anything on the Pi: no service restart, no write to another app's files, no write to another app's database (databases are opened read-only, `mode=ro`). Collectors run only commands from an allow-list in the code, without a shell.
- **No secrets shown or stored.** Environment values, tokens, passwords, keys and connection strings are masked before they reach the store, the page or a log. No secrets in chat, in the repository or in logs.
- **Private access only.** The app is reached over the private network (Tailscale or LAN). No public URL, no port opened to the internet.
- **No real host data in the repository.** Fixtures and examples use synthetic host names, IP addresses, users and paths.
- Plans, documents and code comments are in English.

## Working style
- Always give copy-paste commands in code blocks: PowerShell for the owner's PC (separate lines or semicolons, never commas between commands), bash for the Pi.
- Keep reports short: what changed, what was tested, what was not verified, what to check.
- Git commit messages end with the attribution lines the session provides.

## Chat handover
- At the end of a chat, or when the owner says "new chat", Claude writes `docs/handover/handover-YYYY-MM-DD.md` (state, decisions, open items, next step, a prompt to paste) and gives the owner the prompt.
- Claude says when the chat gets long and suggests a new chat with a handover.

## Code conventions
- Python 3.11+. The core uses the standard library only. Third-party packages are allowed only behind adapter modules, pinned, with the licence recorded.
- SQLite store with numbered SQL migrations.
- Plain JavaScript front end (ES modules, no bundler, no build step), delegated clicks via `data-act`, no inline handlers (strict CSP).
- Every module has tests (`unittest`, synthetic data, fakes for every external command). The test command is kept in `README.md` once code exists.

## Two roles: design session and builder
- The **design session** (Claude Code on `main`, see `docs/inception/design-session.md`) discusses, proposes, draws mocks and records decisions. It writes only under `docs/inception/` and `docs/handover/`, reserves decision IDs and does not edit code. It commits its own documents on `main` and never pushes or merges.
- The **builder** (Claude Code on `unit/<name>`) builds one approved unit. It owns code, tests, `README.md` and the architecture doc, and writes the build-record row with the reserved ID in the decision log.
- Every unit has a **brief** in `docs/inception/units/<unit>.md`: decision IDs, mock files, rules, acceptance criteria, files it may touch, what is left out, the reserved build-record ID and an "Open questions" section. A unit is built only when its brief says `Status: approved for build` with the owner's "please implement" and its date.
- When the brief has a gap, the builder stops, writes the question under "Open questions" and does not decide it.

## Owner preferences and deploy
- Every time a deploy is needed, give the Pi (bash) commands as well as the PC (PowerShell) commands.
- The owner wants SmartDevOps to look modern and well structured, and to work on a phone as well as on the PC.

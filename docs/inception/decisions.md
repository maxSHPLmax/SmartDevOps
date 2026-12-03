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

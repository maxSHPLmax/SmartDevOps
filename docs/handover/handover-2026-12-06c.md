# Handover 6 December 2026, third state (NAV-1 and PROJ-1 deployed)

## State
- `main` is at bd825ec (merge of `unit/proj-1`). NAV-1 (D139) and PROJ-1 (D140) are built, merged, pushed and deployed on the Pi; the owner checked the grouped menu and the Projects pages and said they work.
- The menu has four groups: Infrastructure, Projects (Projects, Where to continue, Handovers), Alerts, Documents (Handbook). Projects are read from GitHub by the board (read-only GET, `api.github.com` only), with the owner's new read-only fine-grained token in `/etc/smartdevops/smartdevops.env` (`SDO_GITHUB_OWNER`, `SDO_GITHUB_TOKEN`). The queue is empty again. Last decision ID: D140.
- Pi deploy facts: the checkout is `~/smartdevops` (lowercase); the app runs from the installed copy `/opt/smartdevops`, so after every `git pull` run `sudo bash deploy/install.sh --backup-dir /mnt/backup/smartdevops --serve-port 8446` (a pull or a restart alone keeps the old version; this caused one "no Projects group" scare).
- The owner now works in the terminal: design session on `main`, builder on `unit/<name>`; the owner merges, pushes and deploys.

## Open items
- Not answered yet: did the Pi backup permission fix work (one app's backup service wrote straight into a shared backup folder of another user)? Ask again.
- The token: the owner made a new read-only token; note its expiry date (when it expires the Projects page shows "GitHub does not accept the token").
- Not checked in a browser for GUIDE-1b: light theme, Databases, Apps and Host panes.
- Backlog small items: `install.sh` serve entry (D22), `check.sh` without sudo, old open questions (Q-S3-2, Q-S3b-1, Q-S3b-2, Q-S4-2, Q-UI1-1).
- Ideas mentioned, not decided: a PC scanner for uncommitted and unpushed state, a Pi link per project card, more pages in Documents.

## Next step
Ask about the backup fix, then propose the next unit with the owner (candidates: the small clean-up unit, a browser check of the GUIDE-1b panes, new wishes).

## Prompt to paste into a new Claude Code session in D:\Projects\SmartDevOps
```
You are the design session of SmartDevOps. Read CLAUDE.md, docs/inception/design-session.md, this handover (docs/handover/handover-2026-12-06c.md), docs/inception/decisions-2.md (D101 onwards), docs/inception/queue.md and docs/inception/backlog.md. Then report the state briefly, ask whether the backup permission fix on the Pi worked, and propose what to do next.
```

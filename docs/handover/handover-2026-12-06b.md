# Handover 6 December 2026, second chat (grouped menu and Projects)

## State
- `main` holds the design work of this chat; no code changed. Last app code is still the GUIDE-1b merge (a6a40db, 352 tests pass, 2 skipped).
- Mocks drawn and approved: 15 Projects, 16 grouped menu, 17 Handovers (`docs/inception/mocks/`).
- Decisions D130 to D138 recorded in `docs/inception/decisions-2.md`; D139 (NAV-1) and D140 (PROJ-1) are reserved build records, text `[TBD]`.
- Briefs `docs/inception/units/nav-1.md` and `proj-1.md` are `approved for build` (owner: "Approve both, please implement", 6 Dec 2026). Queue: `nav-1`, then `proj-1`.
- The owner merges, pushes and deploys; the builder commits on `unit/<name>` and never pushes or merges.

## What was decided
- Menu in four groups: Infrastructure (Overview, Services, Databases, Apps, Network, Host, Logs), Projects (Projects, Where to continue, Handovers), Alerts, Documents (Handbook). Group rail, page tabs under the header, badges, no "More" page (D130, D131).
- Projects are read by the Pi from GitHub, read-only, every 15 min (D132 to D138). Owner has some private repositories, so a read-only fine-grained token goes in the env file (`SDO_GITHUB_TOKEN`), plus `SDO_GITHUB_OWNER`, `SDO_GITHUB_DENY`, `SDO_GITHUB_INTERVAL`. Decision search is not wanted. Project states are not in alerts or "Needs a look".

## Open items
- Not answered yet: did the Pi backup permission fix work (one app's backup service wrote into a shared folder of another user)? Ask again.
- Mocks 15 to 17 were checked by script only (their JavaScript parses), not clicked through in a browser by the design session; the owner opened them.
- Not checked in a browser for GUIDE-1b: light theme, Databases, Apps and Host panes.
- Backlog small items: `install.sh` serve entry (D22), `check.sh` without sudo, old open questions (Q-S3-2, Q-S3b-1, Q-S3b-2, Q-S4-2, Q-UI1-1).
- Before PROJ-1 runs on the Pi the owner must create a read-only token (Contents and Metadata, only the chosen repositories) and set `SDO_GITHUB_OWNER`.

## Next step
1. The owner starts the builder in a terminal on `unit/nav-1` (commands in the chat), merges it when tests pass, then builds `proj-1`.
2. Design session, when asked: answer builder questions written under "Open questions" in the briefs; write build-record text only by the builder.

## Prompt for the design session (new chat in D:\Projects\SmartDevOps)
```
You are the design session of SmartDevOps. Read CLAUDE.md, docs/inception/design-session.md, this handover (docs/handover/handover-2026-12-06b.md), docs/inception/decisions-2.md (D101 onwards), docs/inception/queue.md and docs/inception/backlog.md. Then report the state briefly (is unit/nav-1 built or merged? any open questions in the briefs?), ask whether the backup permission fix on the Pi worked, and propose what to do next.
```

## Prompt for the builder (terminal, branch unit/nav-1)
```
You are the builder of SmartDevOps on branch unit/nav-1. Read CLAUDE.md and docs/inception/units/nav-1.md (Status: approved for build), then the decisions it names (D30, D130, D131 in docs/inception/decisions.md and decisions-2.md) and mock docs/inception/mocks/16-navigation.html. Build only this unit. Run python -m unittest discover -s tests, update README.md and docs/architecture.md, write the build record text into the D139 row of decisions-2.md, check the pages at 1280 px and 390 px, commit on this branch, and give a short report. If the brief has a gap, stop and write it under "Open questions" in the brief. Do not push or merge.
```

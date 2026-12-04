# Unit AG-2: agent access over MCP

**Status: approved for build** (owner: "Please implement", 4 Dec 2026; D86 to D94)

Depends on: AG-1 (merged into `main`)
Kind: server (MCP endpoint, tokens, migration), front end (a tab) and deploy (a command wrapper)
Migration: yes (0004)
Branch: unit/ag-2-agent-access
Build record: D95

## Why
D27, D29: after the handbook, an agent working on a new app should ask the board directly. Decisions D86 to D94, mock `docs/inception/mocks/11-agent-access.html`.

## Reads first
- `CLAUDE.md`; decisions D21, D27, D29, D76 to D94.
- Mock 11.
- `handbook.py` (sections, free ports, `attention_items`), `web.py` (routing, `_api`, security headers, `Raw`), `auth.py` (hashing and lock-out), `store.py` and `migrations/`, `__main__.py` (commands, routes), `deploy/install.sh` (the `smartdevops-set-password` wrapper), `web/handbook.js`.
- The MCP specification (transports: Streamable HTTP; lifecycle; tools), read at build time.

## Rules
1. **Endpoint** (D86): `POST /mcp` with `Content-Type: application/json`, one JSON-RPC 2.0 request per body (a batch array is refused with error -32600). Methods: `initialize` (answer `protocolVersion`, `capabilities: {"tools": {}}`, `serverInfo: {"name": "smartdevops", "version": <app version>}`), `notifications/initialized` (HTTP 202, no body), `ping`, `tools/list`, `tools/call`. Any other method: error -32601. Answers are `application/json` (never `text/event-stream`). `GET /mcp` answers 405. No session id is issued; an `Mcp-Session-Id` header from the client is ignored.
2. **Protocol version**: the board knows a fixed list of MCP protocol versions, checked against the specification at build time (at least "2025-06-18" and "2025-03-26"). It answers `initialize` with the client's requested version if it is on the list, else the newest on the list. It accepts any request whose `MCP-Protocol-Version` header is on the list or missing, otherwise HTTP 400. The builder records the list in the D95 row. If Claude Code needs anything rule 1 leaves out (for example streaming), the builder stops and writes an open question.
3. **Tools** (D87), each with a JSON Schema `inputSchema` and a one-line description; every result is one `text` content item (Markdown or JSON text) that starts with an "As of …" line, plus `isError: true` for a bad argument:
   - `handbook` `{section?: "summary"|"apps"|"ports"|"exposure"|"databases"|"host"|"new-app"|"attention"|"about"}`: the handbook as Markdown (`handbook.to_markdown`), whole or one section.
   - `free_ports` `{}`: JSON with `local` (ports and why), `tailnet`, `funnel`.
   - `check_port` `{port: integer 1..65535}`: JSON `{port, in_use, listeners: [{service, address, scope, proto}], serve: [...], note}`.
   - `apps` `{}`: JSON list of apps as in the handbook's Apps table, as fields.
   - `needs_a_look` `{}`: JSON list of `{level, area, title, why}`.
   Tools read the same views as the handbook; they never run a command, touch a request file or write anything but the call log.
4. **Tokens** (D88): `python3 -m smartdevops agent-token add <name>` / `remove <name>` / `list`, run as the `smartdevops` user through a root wrapper `/usr/local/bin/smartdevops-agent-token` that `install.sh` writes like `smartdevops-set-password`. A name is 1 to 40 characters `[A-Za-z0-9._-]` and unique. `add` prints a new random token (at least 32 bytes, URL-safe) once, with the `claude mcp add` line; only its SHA-256 is stored. `remove` deletes the row. `list` prints names, made and last used, never a token.
5. **Request checks** (D89), in this order, before any tool runs: path `/mcp` and method POST; `Origin`, when present, must equal the board's own origin as the browser sees it (`https://<Host header>`), else 403; `Authorization: Bearer <token>` must match a stored hash (constant-time compare), else 401 with `WWW-Authenticate: Bearer`; per token at most 60 calls in a sliding minute, else 429 with `Retry-After`; 5 bad tokens within a minute (from any client) lock `/mcp` for 5 minutes (429). The session cookie is ignored on `/mcp`, and a bearer token is ignored on every other path. Body size limit as for other POSTs; the existing JSON-only rule stays.
6. **Masking and log** (D90): every tool result passes through `mask_obj`/`mask_log` before it is sent. Table `agent_call` (time, token name or "unknown", method, tool, argument names joined, result "ok" or the refusal reason); rows older than 7 days are deleted on write. No answer text and no argument value is stored. `last_used` of the token is updated on every accepted call.
7. **Migration** (D93): `0004_agent_access.sql` adds `agent_token (name TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, last_used_at TEXT)` and `agent_call (id INTEGER PRIMARY KEY, at TEXT NOT NULL, token_name TEXT NOT NULL, method TEXT, tool TEXT, args TEXT, result TEXT NOT NULL)` with an index on `agent_call(at)`.
8. **Page** (D91, D92): the Handbook page gets folder tabs Handbook and Agent access (`#/handbook`, `#/handbook/agents`), as mock 11. `GET /api/agents` (signed in) returns the endpoint URL as the browser should use it (`https://<Host>/mcp`), the tools (name and description), the tokens (name, created, last used, calls in 24 h) and the last 50 calls. The connect steps show `sudo smartdevops-agent-token add <name>` and `claude mcp add --scope user --transport http smartdevops <endpoint> --header "Authorization: Bearer <token>"` with Copy buttons, and the warning that the token belongs in user settings, never in a project's `.mcp.json`. Phone: one column.
9. Every earlier rule stays: read-only towards the Pi; tailnet only; masked; synthetic data in tests; no token, host name or address of the real Pi in the repository.

## Acceptance criteria
1. JSON-RPC: `initialize` (known and unknown requested version), `notifications/initialized` (202), `ping`, `tools/list` (five tools with schemas), unknown method (-32601), batch (-32600), bad JSON (-32700), `GET /mcp` (405), a bad `MCP-Protocol-Version` header (400).
2. Each tool on synthetic snapshots: `handbook` whole and one section; an unknown section gives `isError`; `free_ports`; `check_port` for a busy port, a free port and 0 or 70000 (`isError`); `apps`; `needs_a_look`. Every result starts with "As of".
3. Auth: no token 401; wrong token 401 and logged as "unknown"; a cookie alone does not open `/mcp`; a token does not open `/api/overview`; foreign `Origin` 403; same-origin `Origin` accepted; 61st call in a minute 429; 5 bad tokens lock for 5 minutes.
4. Tokens: `add` prints a token once and stores only its hash; duplicate and bad names refused; `remove`; `list` shows no token.
5. Log: one row per call with argument names only; rows older than 7 days removed; `last_used` updated.
6. Masking: a snapshot value that looks secret never appears in a tool result.
7. Migration 0004 applies on a store at 0003 and on a new store.
8. `install.sh` writes the `smartdevops-agent-token` wrapper (test as for set-password).
9. Page checked at 1280 px and 390 px with synthetic data: both tabs, Copy buttons, tokens and calls.
10. All earlier tests pass.
11. On the Pi and the PC (owner checks): add a token, run the `claude mcp add` line on the PC, `claude mcp list` shows smartdevops connected, and in a chat the agent gets free ports from the board; the call appears in Recent calls.
12. Docs: `README.md` (connect an agent, keep the token in user settings), `docs/architecture.md`, build record D95.

## May touch
New: `server/smartdevops/mcp.py` (protocol and tools), `server/smartdevops/agents.py` (tokens, checks, log) or one module if smaller, `server/smartdevops/migrations/0004_agent_access.sql`, `tests/test_agents.py`.
Changed: `web.py` (route `/mcp` before cookie auth, bearer handling, Origin check), `__main__.py` (`agent-token` command, `/api/agents`), `handbook.py` (only to share small helpers), `web/handbook.js`, `web/app.css`, `deploy/install.sh`, `tests/test_frontend.py` only if needed, `README.md`, `docs/architecture.md`, the D95 row, "Open questions" here.

## Left out
Write tools; MCP resources and prompts; streaming answers; sessions; a public endpoint; OAuth; tokens made or shown on the web page; expiry dates on tokens.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

**Q-AG2-1 (4 Dec 2026, builder, before writing code).** Rules 1 and 2 assume the `initialize` handshake. The current MCP specification (revision 2026-07-28, read at build time) removed `initialize`. In that revision every POST must carry `MCP-Protocol-Version` (otherwise 400, error -32020) and a matching `_meta` version. Tool results need `resultType: "complete"`. A server that does not support the requested version answers 400 with `UnsupportedProtocolVersionError` (-32022), listing the versions it supports. Earlier revisions (2025-03-26, 2025-06-18, 2025-11-25) keep `initialize`. Which revision today's Claude Code uses first is not known from the repository. Options:
- (A) Build rules 1 and 2 as written for 2025-03-26, 2025-06-18 and 2025-11-25. Answer a 2026-07-28 request with 400 `UnsupportedProtocolVersionError` listing those three, so a client can fall back. Check with the real Claude Code on the PC (acceptance criterion 11) and add 2026-07-28 later if it does not fall back.
- (B) Also implement 2026-07-28 now (no handshake, header and `_meta` checks, `resultType`). This needs the full 2026-07-28 schema, which was only partly read.
Not decided by the builder.
**Answer (owner, 4 Dec 2026): option A (D96).**

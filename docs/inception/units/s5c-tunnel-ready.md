# Unit S5c: Cloudflare tunnel state from cloudflared's /ready

**Status: draft, waiting for the owner's "please implement"** (D59, 4 Dec 2026)

Depends on: S5 and S5b (merged into `main`)
Kind: collector and front end (small); no helper change, no new allow-list entry
Migration: none (the state lives in the `network` snapshot)
Branch: unit/s5c-tunnel-ready
Build record: D60

## Why
cloudflared talks to Cloudflare over QUIC through one unconnected UDP socket, so `ss` shows no connections and the Host row said "0 connections" for a working tunnel. cloudflared's local metrics server answers `GET /ready` with `{"status":200,"readyConnections":N,...}`.

## Reads first
- `CLAUDE.md`; decisions D50, D52, D53, D55, D59.
- `collect_network.py` (`answers`, `NetworkCollector.collect`, `network_view`, `attention`), `collect_apps.py` (`check_health`, `http_get`, Host rows), `web/network.js`, `web/host.js`, `tests/test_network.py`, `tests/test_quick_tunnel.py`.

## Rules
1. **Metrics port**: from `ports.json` sockets, a `tcp` socket whose address is a loopback address (`127.0.0.1` or `::1`) and whose unit is `cloudflared.service` (or, without a unit, whose process is `cloudflared`). The lowest such port if there are several. None found: state **unknown**, note "no metrics port".
2. **Check**: the network collector sends one `GET /ready` to `127.0.0.1:<port>` (or `[::1]`) per run, with the same limits as `check_health` (3 s, no redirects, no body sent, body read at most 4 KiB). It parses the body as JSON and keeps only `status` (int) and `readyConnections` (int, 0 to 1000). Every other field is dropped before anything is stored. A body that is not JSON or lacks the fields: **down**, note "unexpected answer".
3. **States** (D59): **up** = HTTP 200, `status` 200 and `readyConnections` ≥ 1; **down** = any other answer, a timeout or a refused connection; **unknown** = no metrics port or no `cloudflared.service` in the sockets. The snapshot holds `tunnel: {"state", "connections", "port", "at", "note"}`.
4. **Host page**: the Cloudflare row note becomes "[quick tunnel to port N · ][M routes declared | no routes declared (network.conf)] · tunnel up · K connection(s) to Cloudflare" (or "tunnel down", "tunnel state unknown"). The TCP count for cloudflared goes away. The Host row reads the latest `network` snapshot; when there is none, it says "tunnel state unknown".
5. **Network page**: the quick tunnel and route entries' detail panels show "Tunnel: up · K connection(s) to Cloudflare" (or down, unknown); the KPI and entries are unchanged.
6. **"Needs a look"**: "Cloudflare tunnel down" is a **problem** (red) when the state is down and `cloudflared.service` owns a listening socket (that is, it runs). Unknown is not an item.
7. No sample, no history of the state (left out). The GET goes to a loopback address only, never to Cloudflare.
8. Every earlier rule stays: read-only, masked, no real host data in tests (use port 20241 and synthetic bodies).

## Acceptance criteria
1. Tests with a fake HTTP getter: up (200, readyConnections 1 and 4), down (503 with readyConnections 0; 200 with readyConnections 0; timeout; not JSON), unknown (no cloudflared socket; cloudflared socket only on `*`); the `connectorId` from the body appears nowhere in the snapshot.
2. Metrics port picked from synthetic sockets (loopback only, lowest port).
3. Host row note for up, down and unknown; no TCP count for cloudflared.
4. "Needs a look" problem for down, none for up or unknown.
5. All earlier tests pass.
6. On the Pi (owner checks): the Host row says "tunnel up · 1 connection to Cloudflare"; after `sudo systemctl stop cloudflared` and a Refresh it says "tunnel state unknown" (no metrics port while stopped), and after `sudo systemctl start cloudflared` it is up again.
7. Docs: `README.md`, `docs/architecture.md`, build record D60.

## May touch
`collect_network.py`, `collect_apps.py` (Host row note), `__main__.py` only if needed, `web/network.js`, `web/host.js` only if needed, `tests/`, `README.md`, `docs/architecture.md`, the D60 row, "Open questions" here.

## Left out
Reading other metrics (`/metrics`), the connector id, the Cloudflare edge locations; UDP connections in general; a trend of the tunnel state; any change to cloudflared.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

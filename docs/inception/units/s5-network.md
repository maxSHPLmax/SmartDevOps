# Unit S5: Network page (entry points, connections, outside services)

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: S2 (ports helper), S4 (apps, health check, `apps.conf`)
Kind: root helper, collector and front end
Migration: no new table expected (snapshot `kind = 'network'`, first-seen marks kept in the snapshot as in S3b, samples in `sample`); if one is needed, it is a new numbered migration
Branch: unit/s5-network
Build record: D54

## Reads first
- `CLAUDE.md`; decisions D12, D13, D16, D24, D26, D30, D37, D42, D46 to D53; mock `docs/inception/mocks/08-network.html`.
- `run.py` (`HELPER_ALLOWED`), `ports_helper.py`, `collect_services.py` (ports file, Refresh request), `collect_apps.py` (`parse_conf`, `check_health`, `reached`, host list), `collect_databases.py` (new and gone marks with a version), `__main__.py`, `web/overview.js`, `web/apps.js`, `web/host.js`, `web/pages.js`, `deploy/smartdevops-ports.service`, `deploy/install.sh`, `deploy/apps.conf.example`.

## Rules
1. **One unit** (D46): entry points, connections and outside services on one Network page. The ports helper is extended; no new helper and no new systemd unit.
2. **Entry points** (D49): built from the ports helper's data:
   - Tailscale serve entries: funnel ones are **public**, the rest **tailnet** (already read; host names stay dropped).
   - Cloudflare routes from `/etc/smartdevops/network.conf` (D48), read by the ports helper (root; the file is root 0600). Line format `route <hostname>[/path] <service>`; `#` starts a comment; a malformed line is reported on the page, not fatal; a missing file means "no routes declared". Every route is **public** and marked "declared".
   - Listening sockets (TCP and UDP, as `ss -ltunpH` already reads) with scope `all` or `lan`: **LAN**. Localhost-only sockets are not entry points.
   - Each entry has its target, the app (by the target port's unit, or by the declared service's port), reach, target answers and first seen.
   - One of your services (`SDO_OWN_UNITS`) on the LAN is a warning. A port that is a target of a funnel, serve entry or route and also listens on the LAN is a problem. Host services on the LAN are shown without a warning.
   - A route whose service is not a localhost address or port on this Pi (for example `ssh://` to another machine, `http_status:404`) is shown as "target not on this Pi" and not checked.
3. **Target answers** (D50): reuse the app's health result (D42) when the target port is that app's health port. Otherwise the app (not root) sends one `GET /` to `127.0.0.1:<target port>` with the same limits as `check_health` (3 s, no redirects, no body sent, status and time kept, body read at most 4 KiB and thrown away). Never the entry's own path, never a public URL. LAN entries: "not checked".
   - Note against the mock: the detail panel of mock 08 says "path /hooks"; the build uses `/` (or the app's health path), as D50 says.
4. **New and gone** (D51): every entry point has a stable key (kind + port + path, or kind + hostname + path, or proto + address + port). First seen is kept; a public entry first seen within 7 days is "new": page banner and a warning in "Needs a look"; an entry that disappears stays as "gone" for 7 days. The first S5 read is the baseline: nothing is marked new on it, and marks carry a version as in the S3b fix (D37).
5. **Connections** (D53): one new `HELPER_ALLOWED` entry, `/usr/bin/ss -tnpH state established` (no extra arguments). Each connection is mapped to its unit through `/proc/<pid>/cgroup` and `comm`, as listening sockets are. "In" = local port is one the same unit listens on; "out" = otherwise. Scope of the remote address: localhost, tailnet (the existing ranges), LAN (RFC 1918, link-local, unique-local), internet. A loopback connection whose other end belongs to `tailscaled` is "in via Tailscale" (shown "via funnel" when the target port is served only by funnel entries); to `cloudflared`, "in via tunnel". Connections without a known unit are "other".
   - Remote addresses are kept in `ports.json` and the current snapshot only, never in `sample` or history. Per unit, the count is sampled hourly as `conn:<unit>` for 30 days.
   - Internet peers of your services are shown as address and port; host services show counts only.
6. **Outside services** (D47): `apps.conf` gets a line `uses <app> <name> <host>[:<port>]` (parsed in `parse_conf`; a malformed line is reported, not fatal). The ports helper reads these lines, looks up each declared host name once per run (`socket.getaddrinfo`, at most 50 names, 2 s each; an IP address is not looked up) and writes name → addresses into `ports.json`. A declared service is "connected now" when an established connection from one of the app's units goes to one of its addresses (and port, if given); "last seen hh:mm" from earlier hourly reads; "not seen in 24 h" is a warning, never a problem. The board never connects to them. This is the only name lookup the board makes.
7. **Pages and other screens:**
   - Network page as mock 08 (tiles, view buttons, three tabs, detail panels), at 1280 px and 375 px, light and dark; the `network` placeholder in `pages.js` is replaced.
   - Overview: the Exposure tile becomes real (public entries, LAN ports; red while a public entry is new); a new public entry, a problem LAN socket, and a declared outside service not seen in 24 h are "Needs a look" items.
   - Apps (D52, answers Q-S4-1): Reached at gains a `cloudflare` tag from the declared routes; the Public tile counts it.
   - Host (D52): the Cloudflare Tunnel row shows "N routes declared · M connections"; the note no longer says "arrive on Network (S5)".
8. Every existing rule stays: read-only, commands from the allow-list without a shell, everything masked, no real host data in fixtures or examples.
9. The ports helper keeps working when `network.conf` or `apps.conf` is missing or unreadable, and when a lookup fails (the error is listed, the rest is written).

## Acceptance criteria
1. Tests with synthetic `ss` output (listening and established), a fake `/proc` tree, synthetic serve JSON, synthetic `network.conf` and `apps.conf`, and a faked resolver. No test touches the real system or the network.
2. Entry points: funnel, serve, route and LAN rows built correctly; localhost sockets left out; the "also on the LAN" problem and the own-service LAN warning; "target not on this Pi"; malformed `network.conf` line reported.
3. Target answers: health reused for an app's port; otherwise one `GET /` to the target (fake HTTP server); the entry's path is never requested.
4. New and gone: baseline read marks nothing new; a later new funnel entry is new with a "Needs a look" warning; a removed entry is gone for 7 days, then dropped.
5. Connections: in and out, the four scopes, "via Tailscale" and "via tunnel" pairing, "other"; remote addresses absent from `sample`; `conn:<unit>` samples written.
6. Outside services: `uses` parsing, IP without lookup, name lookup through the fake resolver, connected now / last seen / not seen in 24 h, lookup failure listed and not fatal.
7. Overview Exposure tile, Apps Reached at `cloudflare` tag and Host Cloudflare row from synthetic data.
8. All earlier tests still pass.
9. On the Pi (owner checks): every funnel and serve entry shows with the right app and answer; the declared routes show; no localhost port is listed as an entry point; connections per service look plausible; the Exposure tile matches the page.
10. Docs: `README.md`, `docs/architecture.md`, `deploy/apps.conf.example` (`uses` line), a new `deploy/network.conf.example` with synthetic hostnames, build record D54.

## May touch
`server/smartdevops/run.py` (one `HELPER_ALLOWED` entry), `ports_helper.py`, a new `collect_network.py`, `collect_apps.py` (`uses` lines, `cloudflare` tag, Host row), `collect_services.py` if needed, `__main__.py`, `config.py`, `store.py` only if a migration is needed, a new numbered migration only if needed, `web/network.js` (new), `web/pages.js`, `web/overview.js`, `web/apps.js`, `web/host.js`, `web/app.css`, `deploy/smartdevops-ports.service` (only if the lookup needs a change; no wider rights), `deploy/install.sh` (copy `network.conf.example` as a hint, never create or overwrite `network.conf`), `deploy/check.sh`, `deploy/apps.conf.example`, new `deploy/network.conf.example`, `tests/`, `README.md`, `docs/architecture.md`, the D54 row, "Open questions" here.

## Left out
Starting, stopping or changing anything; calling a public URL or an outside service; looking up any address other than the declared outside services; reading the Cloudflare dashboard or `cloudflared` settings, credentials or journal; firewall rules (`nft`, `iptables`); the list of tailnet devices; UDP connections; per-connection history; dependency health from the apps' own records (D13, a later unit if wanted).

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

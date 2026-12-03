# Unit S5b: Cloudflare quick tunnel detected on its own

**Status: approved for build** (owner: "Please implement", 3 Dec 2026; D55)

Depends on: S5 (`unit/s5-network`, merged into `main`)
Kind: root helper, collector and front end (small)
Migration: none (the entry lives in the `network` snapshot)
Branch: unit/s5b-quick-tunnel
Build record: D56

## Why
On the Pi, `cloudflared` runs a quick tunnel: `cloudflared tunnel --url http://localhost:<port>`. There is no Cloudflare account behind it, no dashboard and no fixed hostname, so a `route` line in `network.conf` (D48) can only hold a stand-in name. The port behind it is on the public internet. The board should see this by itself.

## Reads first
- `CLAUDE.md`; decisions D48 to D55; mock `docs/inception/mocks/08-network.html` (entry row and detail panel).
- `run.py` (`HELPER_ALLOWED`), `ports_helper.py` (`collect`, `parse_routes`, `parse_service`), `collect_network.py` (`build_entries`, `answers`, `mark_entries`, `attention`), `web/network.js`, `tests/test_network.py`.

## Rules
1. **Two new allow-list entries**, fixed arguments, no shell:
   - `quick-tunnel-cmd`: `/usr/bin/systemctl show -p ExecStart --value cloudflared.service`
   - `quick-tunnel-log`: `/usr/bin/journalctl -u cloudflared.service -b -o cat --no-pager -n 2000`
2. **Start command** (D55): from the `ExecStart` output, find the argument list (the `argv[]=` part, or the plain command line). A quick tunnel is a `cloudflared` command with `tunnel` and `--url <url>` (also `--url=<url>`) and without `run`, `--token` or `--config`. Keep only the `--url` value, parsed with `parse_service`, and only when its host is a local name (`LOCAL_NAMES`). Every other argument is dropped in memory: never written to `ports.json`, the store, the page or a log. A command that is not a quick tunnel gives `quick_tunnel: null`.
3. **Address**: only when a quick tunnel was found, read the journal and keep the last match of `https://[a-z0-9-]{1,63}(\.[a-z0-9-]{1,63})*\.trycloudflare\.com` (lower case, at most 253 characters). No other journal line is kept. No match: address `null`.
4. `ports.json` gains `quick_tunnel: {"port", "scheme", "address" | null, "ok"}` or `null`. A command that fails or times out keeps the S5 rule: the source is marked not read, the previous entry is carried over, the rest is written.
5. **Entry point** (`build_entries`): id `quick:<port>`, kind "Cloudflare quick tunnel", reach **public**, target port and app as for a route, target answers as D50, note "quick tunnel · address changes on restart", detail shows the address or "address not found in the journal". The address changing is not a new entry; first-seen and the 7-day "new" mark work as for any public entry (D51), with the S5 baseline.
6. A quick tunnel and a declared route to the same port both show; no merging.
7. **"Needs a look"**: one warning per quick tunnel, "public without Cloudflare login, no fixed address". Not a problem (red).
8. **Host page**: the Cloudflare row note says "quick tunnel to port N" when one is found (before the route count).
9. The address is kept in the current snapshot only, never in `sample` or history, never in a log line.
10. Every S5 rule stays: read-only, allow-list without a shell, masking, no real host data in tests or examples (use synthetic names like `sample-words-here.trycloudflare.com`).

## Acceptance criteria
1. Tests with synthetic `systemctl show` output: quick tunnel (`argv[]=` form and plain form, `--url x` and `--url=x`), named tunnel with `--token` (gives `null`, and the token text appears nowhere in the result), `--config` tunnel (`null`), a non-local `--url` (`null`).
2. Journal parsing: last address wins; no address; other `trycloudflare`-like text that does not match is ignored.
3. Failure of either command: carried over, not fatal, the rest of `ports.json` written.
4. Entry row, app mapping, target answer, warning in "Needs a look", Host row note; an address change keeps the same id and first seen.
5. The spy test of the helper allows only the two new commands in addition to the S5 set.
6. All earlier tests pass.
7. On the Pi (owner checks): the Network page shows the quick tunnel to port 5000 with the app behind it and the current address; the warning shows on the overview; after `sudo systemctl restart cloudflared` and a Refresh the address changes and the entry is not marked new.
8. Docs: `README.md` (Network section), `docs/architecture.md`, `deploy/network.conf.example` comment (a quick tunnel needs no line), build record D56.

## May touch
`server/smartdevops/run.py` (two `HELPER_ALLOWED` entries), `ports_helper.py`, `collect_network.py`, `collect_apps.py` (Host row note only), `__main__.py` only if needed, `web/network.js`, `web/host.js`, `web/app.css` only if needed, `deploy/network.conf.example`, `tests/`, `README.md`, `docs/architecture.md`, the D56 row, "Open questions" here.

## Left out
Changing the tunnel or `cloudflared`; calling the `trycloudflare.com` address; reading `cloudflared` settings files, credentials or any journal line other than the address; reading `config.yml` ingress rules of a locally managed named tunnel (a later unit if one appears); quick tunnels run outside `cloudflared.service`.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

- **Q-S5b-1** (builder, 3 Dec 2026): the brief lets `collect_apps.py` change the Host row note only. So the app behind a quick tunnel gets no `quick tunnel` tag in the Apps page's Reached at, is not counted as public there, and the Host page's Cloudflare row does not list it under "used by" (a declared route does both, D52). Should the quick tunnel be added to Reached at and "used by" as well? Left as it is.
  - **Answer** (owner, 3 Dec 2026: "Yes, add both", D57): yes. Built on `unit/s5b-reached`, build record D58.

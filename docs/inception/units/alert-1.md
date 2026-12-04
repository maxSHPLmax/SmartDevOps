# Unit ALERT-1: Telegram alerts, counts and areas only

**Status: approved for build** (owner: "Please implement", 4 Dec 2026; D99 to D107; detail 1 of the proposal, reminders held in quiet hours, accepted with it)

Depends on: AG-2 (merged into `main`)
Kind: server (evaluator, sender, migration), front end (a page) and deploy (a test command wrapper)
Migration: yes (0005)
Branch: unit/alert-1
Build record: D108 (in `docs/inception/decisions-2.md`)

## Why
D17 and Q7: a message when something needs the owner, without opening the board (the WayVNC loop ran unseen for days). Decisions D99 to D107, mock `docs/inception/mocks/12-alerts.html`.

## Reads first
- `CLAUDE.md`; decisions D17, D30, D99 to D107 (D101 onward are in `decisions-2.md`).
- Mock 12.
- `handbook.py` (`gather`, `attention_items`: the same "Needs a look" list as the overview), `__main__.py` (collectors, routes, commands), `config.py`, `mask.py`, `agents.py` (a recent example of a table, a command and a wrapper), `web.py` (POST handling, JSON only), `deploy/install.sh` (wrappers), `deploy/smartdevops.env.example`.

## Rules
1. **Source** (D99): the evaluator reads `handbook.gather` and `handbook.attention_items` (the overview's list). An item's key is its area and its title with every run of digits replaced by `#` (so "app-four: 6 errors in 24 h" and "... 9 errors ..." are one item). Level `bad` = problem, `warn` = warning, `info` is ignored.
2. **Message text** (D100): only counts and area names, from fixed templates:
   - new problem: `SmartDevOps: <n> new problem(s) (<areas>). <m> warning(s) open.` (the second sentence only when m > 0);
   - reminder: `SmartDevOps: <n> problem(s) still open (<areas>).`;
   - cleared: `SmartDevOps: problem cleared (<areas>). <state>` where state is `Nothing open.` or `<n> problem(s), <m> warning(s) open.`;
   - summary: `SmartDevOps morning: <n> problem(s), <m> warning(s) (<areas>).`;
   - first run: `SmartDevOps alerts on: <n> problem(s), <m> warning(s) open.`;
   - test: `SmartDevOps test message. Alerts work.`
   Area names come from a fixed list (Pi, Services, Backup, Disk, Databases, Apps, Network, Logs; anything else is sent as `Other`). No title, why, name, port, path or address is ever put in a message. A test asserts that every sent text matches one of these templates.
3. **Channel** (D101, D102): settings `SDO_TELEGRAM_TOKEN` and `SDO_TELEGRAM_CHAT` in the env file (both masked everywhere; the token never appears in a log, an error text, the store or the page). Sending: one HTTPS POST to `https://api.telegram.org/bot<token>/sendMessage` with `chat_id` and `text` (form or JSON body), 5 s timeout, no redirects, response read at most 4 KiB, success = HTTP 200 and `"ok": true`. An error is stored as a short reason without the URL (for example "HTTP 401", "timeout", "no network"). Nothing else is ever called. Without both settings, alerts are off: nothing is sent and the page says "Alerts off: no Telegram settings".
4. **Timing** (D103): the evaluator runs every 60 s in its own thread (starting 60 s after start). The host health reading every 5 minutes gives "within about 5 minutes"; other areas change at their hourly readings.
   - A problem key that was not open at the last evaluation, and is not muted, is new; new problems found in one evaluation go out in one message.
   - A problem open for 24 hours since its last message gets one reminder; reminders found together go in one message.
   - A problem key that disappears gives one "cleared" message (several together in one).
   - At 07:00 local time (`SDO_ALERT_SUMMARY`, default `07:00`) a summary is sent only when any warning or problem is open and not muted.
   - Quiet hours (`SDO_ALERT_QUIET`, default `23:00-07:00`) hold the summary and reminders; new problems and cleared messages still go out.
   - At most `SDO_ALERT_MAX_PER_DAY` (default 6) messages per local day; past that, nothing is sent and the next allowed message (after midnight) counts what was held ("+ <k> held").
   - The first evaluation after the table is empty sends the "alerts on" message once and treats what is open as known (no flood after install).
5. **Mute** (D104): `POST /api/alerts/mute` `{"key", "days": 7}` and `POST /api/alerts/unmute` `{"key"}` (signed in, JSON only) set or clear `muted_until` of an open item. A muted item sends nothing and is not counted in messages; it shows as muted on the page. Only the board's own store changes.
6. **Store** (migration `0005_alerts.sql`): `alert_item (key TEXT PRIMARY KEY, area, level, title, first_seen, last_sent, muted_until, open INTEGER)` and `alert_sent (id, at, kind, text, result)`, rows older than 7 days deleted on write. `title` is kept for the page only (it never goes into a message).
7. **Page** (D105): `web/alerts.js` as mock 12, menu entry "Alerts" (and in the phone "More" list): tiles (channel, open now, messages 7 d, muted, quiet hours), "Needs a look now" table with level, area, item, since, alert state and Mute 7 d / Unmute, the "Sent" table with the exact text and result, a phone preview of the last two messages, and the rules list. `GET /api/alerts` (signed in) feeds it; it says whether the channel is configured, never the token or chat id.
8. **Test command** (D106): `python3 -m smartdevops alert-test` sends the test message and prints "sent" or the short reason; it is logged in `alert_sent` as kind `test`. `install.sh` writes the root wrapper `/usr/local/bin/smartdevops-alert-test` (as for `smartdevops-agent-token`). `deploy/smartdevops.env.example` gets the four settings, commented, with how to make a bot and find the chat id.
9. Every earlier rule stays: read-only towards the Pi; nothing about the Pi leaves it except the template text; synthetic data in tests (a fake sender; no test ever calls Telegram).

## Acceptance criteria
1. Keys: titles that differ only in numbers are one item; info items are ignored.
2. Templates: every kind of message, singular and plural, with and without warnings; a test feeds titles holding names, ports, paths and a secret-looking value and asserts none appears in any text.
3. Timing with a fake clock: new problem at once; two new problems in one evaluation give one message; reminder after 24 h; cleared; summary at 07:00 only when something is open; quiet hours hold summary and reminders, not new problems; the daily cap and the "+ k held" count; first run sends "alerts on" once and no flood.
4. Mute and unmute: a muted problem sends nothing and is not counted; unmute restores it; the endpoints need sign-in and JSON.
5. Sender with a fake HTTP layer: success; HTTP 401; timeout; the token never appears in the stored reason, a log line or `/api/alerts`.
6. Alerts off without settings: nothing sent; the page says so.
7. Migration 0005 on a store at 0004 and on a new store.
8. `install.sh` writes the `smartdevops-alert-test` wrapper; the env example has the four settings and no real values.
9. Page checked at 1280 px and 390 px with synthetic data.
10. All earlier tests pass.
11. On the Pi (owner checks): settings in the env file, `sudo smartdevops-alert-test` gives a Telegram message; the "alerts on" message arrives after the restart; muting an item from the page stops its reminders.
12. Docs: `README.md` (set up the bot, what a message holds), `docs/architecture.md`, build record D108 in `decisions-2.md`.

## May touch
New: `server/smartdevops/alerts.py`, `server/smartdevops/migrations/0005_alerts.sql`, `web/alerts.js`, `tests/test_alerts.py`.
Changed: `config.py` (four settings), `__main__.py` (thread, routes, `alert-test` command), `web/pages.js`, `web/index.html`, `web/app.css`, `deploy/install.sh`, `deploy/smartdevops.env.example`, `README.md`, `docs/architecture.md`, the D108 row, "Open questions" here.

## Left out
E-mail and other channels; alerts with details or per app; acting on an alert; alerts about the board being down; a test button on the page; editing the alert rules on the page.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

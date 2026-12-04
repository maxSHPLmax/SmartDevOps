# Decision log, part 2

Rows D101 onward (D8: the log splits every 100 rows; D1 to D100 are in `decisions.md`). One row per decision or delivered unit, appended at the end. IDs are never reused. A build record row is written by the builder with the ID reserved in its brief.

| ID | Date | Decision |
|---|---|---|
| D101 | 4 Dec 2026 | Approved by the owner ("Approve both", mock 12): the channel is Telegram through SmartDevOps's own bot; the bot token and chat id live in `/etc/smartdevops/smartdevops.env` (root-owned, never shown, masked). The board never reads another app's token or files; the owner may point the bot at the same chat as the heat pump app's system channel. |
| D102 | 4 Dec 2026 | Approved by the owner ("Approve both", mock 12): the board's first outbound internet call: made by the app (not root), only to `api.telegram.org` over HTTPS, 5-second limit, the message text only; nothing else is called. |
| D103 | 4 Dec 2026 | Approved by the owner ("Approve both", mock 12): timing: a new problem gives a message within about 5 minutes for the Pi's health and after the next reading for the other areas; a problem still open gives one reminder a day; a cleared problem gives one "cleared" message; warnings go into a 07:00 summary only when any are open; at most 6 messages a day, the rest folded into the next one; quiet hours 23:00 to 07:00 hold warnings only. |
| D104 | 4 Dec 2026 | Approved by the owner ("Approve both", mock 12): "Mute 7 d" and "Unmute" per item on the page; this writes only to the board's own store. |
| D105 | 4 Dec 2026 | Approved by the owner ("Approve both", mock 12): Alerts page as mock 12 in the look of D30: a menu entry, channel status (configured, last sent, last error), what is open and its alert state, mutes, the exact text sent in the last 7 days, and a phone preview of the messages. |
| D106 | 4 Dec 2026 | Approved by the owner ("Approve both", mock 12): setup and test happen on the Pi: `sudo smartdevops-alert-test` sends one test message and prints the result; there is no test button on the page; without a token alerts are off and the page says so. |
| D107 | 4 Dec 2026 | Approved by the owner ("Approve both", mock 12): left out of alerts: e-mail and other channels, alerts per app or with details, acting on an alert, alerts about the board itself being down. |
| D108 | 4 Dec 2026 | Reserved: build record ALERT-1 (alerts, D99 to D107), branch `unit/alert-1`, brief `units/alert-1.md`. |

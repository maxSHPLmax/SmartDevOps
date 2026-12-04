#!/usr/bin/env bash
# Read-only status of SmartDevOps on the Pi. Changes nothing. Contains no secrets: paste it into the chat.
set -uo pipefail
ETC="${SDO_ETC:-/etc/smartdevops}"
PORT="$(sed -n 's/^SDO_PORT=//p' "$ETC/smartdevops.env" 2>/dev/null | tail -1 | tr -d '[:space:]')"; PORT="${PORT:-8097}"
BACKUP="$(sed -n 's/^SDO_BACKUP_DIR=//p' "$ETC/smartdevops.env" 2>/dev/null | tail -1 | tr -d '[:space:]')"

echo "== Code";      cat /opt/smartdevops/server/smartdevops/VERSION 2>/dev/null || echo "not installed"
echo "== Service";   systemctl is-active smartdevops; systemctl show smartdevops --property=MainPID,ActiveEnterTimestamp,NRestarts,User --no-pager
echo "== Health";    for i in 1 2 3 4 5 6 7 8 9 10; do curl -fsS --max-time 5 "http://127.0.0.1:$PORT/api/health" 2>/dev/null && break; [ "$i" = 10 ] && echo "no answer after 10 s: see journalctl -u smartdevops -n 30"; sleep 1; done; echo
echo "== Listening"; ss -ltnH "sport = :$PORT"
echo "== Serve";     tailscale serve status 2>&1 | grep -B1 -A1 "127.0.0.1:$PORT" || { echo "no serve entry for 127.0.0.1:$PORT; tailscale serve status says:"; tailscale serve status 2>&1 | head -20; }
echo "== Funnel";    if tailscale serve status 2>/dev/null | grep -B1 "127.0.0.1:$PORT" | grep -qi "funnel on"; then echo "WARNING: SmartDevOps is on funnel (public). Remove it."; else echo "not on funnel (good)"; fi
echo "== Backup";    systemctl list-timers smartdevops-backup.timer --no-pager --no-legend
                     systemctl show smartdevops-backup --property=Result,ExecMainExitTimestamp --no-pager
                     [ -n "$BACKUP" ] && { ls -1 "$BACKUP" 2>/dev/null | tail -3 || echo "folder not readable or missing: $BACKUP"; }
echo "== Ports helper"; systemctl list-timers smartdevops-ports.timer --no-pager --no-legend
                     systemctl show smartdevops-ports --property=Result,ExecMainExitTimestamp --no-pager
                     ls -l /var/lib/smartdevops-ports/ports.json 2>/dev/null || echo "no ports.json yet"
                     journalctl -u smartdevops-ports -n 20 -o cat --no-pager 2>/dev/null | grep -E '^ports.json' | tail -1 | grep . || echo "no run logged yet"
                     ls -l /etc/smartdevops/network.conf 2>/dev/null || echo "no network.conf (no Cloudflare routes declared)"
echo "== Databases helper"; systemctl list-timers smartdevops-dbs.timer --no-pager --no-legend
                     systemctl show smartdevops-dbs --property=Result,ExecMainExitTimestamp --no-pager
                     journalctl -u smartdevops-dbs -n 20 -o cat --no-pager 2>/dev/null | grep -E '^dbs.json' | tail -1 | grep . || echo "no run logged yet"
echo "== Apps helper"; systemctl list-timers smartdevops-apps.timer --no-pager --no-legend
                 systemctl show smartdevops-apps --property=Result,ExecMainExitTimestamp --no-pager
                 journalctl -u smartdevops-apps -n 20 -o cat --no-pager 2>/dev/null | grep -E '^apps.json' | tail -1 | grep . || echo "no run logged yet"
echo "== Logs helper"; systemctl list-timers smartdevops-logs.timer --no-pager --no-legend
                 systemctl show smartdevops-logs --property=Result,ExecMainExitTimestamp --no-pager
                 journalctl -u smartdevops-logs -n 20 -o cat --no-pager 2>/dev/null | grep -E '^logs.json' | tail -1 | grep . || echo "no run logged yet"
                     [ -f "$ETC/databases.conf" ] && echo "overrides: $(grep -cvE '^[[:space:]]*(#|$)' "$ETC/databases.conf") lines in $ETC/databases.conf"

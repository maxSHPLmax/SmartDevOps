#!/usr/bin/env bash
# Read-only status of SmartDevOps on the Pi. Changes nothing. Contains no secrets: paste it into the chat.
set -uo pipefail
ETC="${SDO_ETC:-/etc/smartdevops}"
PORT="$(sed -n 's/^SDO_PORT=//p' "$ETC/smartdevops.env" 2>/dev/null | tail -1 | tr -d '[:space:]')"; PORT="${PORT:-8097}"
BACKUP="$(sed -n 's/^SDO_BACKUP_DIR=//p' "$ETC/smartdevops.env" 2>/dev/null | tail -1 | tr -d '[:space:]')"

echo "== Code";      cat /opt/smartdevops/server/smartdevops/VERSION 2>/dev/null || echo "not installed"
echo "== Service";   systemctl is-active smartdevops; systemctl show smartdevops --property=MainPID,ActiveEnterTimestamp,NRestarts,User --no-pager
echo "== Health";    curl -fsS --max-time 5 "http://127.0.0.1:$PORT/api/health" || echo "no answer"; echo
echo "== Listening"; ss -ltnH "sport = :$PORT"
echo "== Serve";     tailscale serve status 2>/dev/null | grep -B1 -A1 "127.0.0.1:$PORT" || echo "no serve entry"
echo "== Funnel";    if tailscale funnel status 2>/dev/null | grep -q "127.0.0.1:$PORT"; then echo "WARNING: SmartDevOps is on funnel (public). Remove it."; else echo "not on funnel (good)"; fi
echo "== Backup";    systemctl list-timers smartdevops-backup.timer --no-pager --no-legend
                     systemctl show smartdevops-backup --property=Result,ExecMainExitTimestamp --no-pager
                     [ -n "$BACKUP" ] && { ls -1 "$BACKUP" 2>/dev/null | tail -3 || echo "folder not readable or missing: $BACKUP"; }

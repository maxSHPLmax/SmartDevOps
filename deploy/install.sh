#!/usr/bin/env bash
# Install or update SmartDevOps on the Pi (Debian with systemd and Python 3.11+).
# Run as root from a checkout:
#   sudo bash deploy/install.sh --backup-dir /mnt/backup/smartdevops --serve-port 8446
# Safe to run again: it updates code and units and keeps the data, the env file and the password.
# --dry-run prints what it would do. It never touches another app's files, units or serve entries,
# and it never uses `tailscale funnel`.
set -euo pipefail

BACKUP_DIR=""
SERVE_PORT="8446"
DRY=0
START=1
while [ $# -gt 0 ]; do
  case "$1" in
    --backup-dir) BACKUP_DIR="${2:?--backup-dir needs a path}"; shift 2 ;;
    --serve-port) SERVE_PORT="${2:?--serve-port needs a number}"; shift 2 ;;
    --no-serve) SERVE_PORT=""; shift ;;
    --dry-run) DRY=1; shift ;;
    --no-start) START=0; shift ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(dirname "$HERE")"
APP=/opt/smartdevops
DATA=/var/lib/smartdevops
ETC="${SDO_ETC:-/etc/smartdevops}"
UNITS=/etc/systemd/system
BIN=/usr/local/bin/smartdevops-set-password
TOKBIN=/usr/local/bin/smartdevops-agent-token
ALERTBIN=/usr/local/bin/smartdevops-alert-test

say() { echo "==> $*"; }
run() { if [ "$DRY" = 1 ]; then echo "    would run: $*"; else "$@"; fi; }

if [ "$DRY" = 0 ] && [ "$(id -u)" != 0 ]; then echo "Run as root (sudo)." >&2; exit 1; fi
command -v python3 >/dev/null || { echo "python3 is missing." >&2; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || { echo "Python 3.11 or newer is needed." >&2; exit 1; }
[ -d "$REPO/server/smartdevops" ] || { echo "Run this from a SmartDevOps checkout." >&2; exit 1; }

say "Tests on this machine"
if [ "$DRY" = 0 ]; then
  (cd "$REPO" && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -q) || { echo "Tests failed. Nothing was installed." >&2; exit 1; }
fi

say "Service user"
if ! id smartdevops >/dev/null 2>&1; then
  run useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin smartdevops
fi

say "Code to $APP"
run install -d -m 0755 "$APP"
run rm -rf "$APP/server.new" "$APP/web.new"
run cp -r "$REPO/server" "$APP/server.new"
run cp -r "$REPO/web" "$APP/web.new"
run find "$APP/server.new" -name __pycache__ -type d -prune -exec rm -rf {} +
COMMIT="$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || echo dev)"
if [ "$DRY" = 1 ]; then echo "    would write: $APP/server.new/smartdevops/VERSION ($COMMIT)"; else echo "$COMMIT" > "$APP/server.new/smartdevops/VERSION"; fi
run chown -R root:root "$APP/server.new" "$APP/web.new"
for d in server web; do
  if [ "$DRY" = 1 ] || [ -e "$APP/$d" ]; then run rm -rf "$APP/$d.old"; run mv "$APP/$d" "$APP/$d.old"; fi
  run mv "$APP/$d.new" "$APP/$d"
done

say "Data directory $DATA (private)"
run install -d -m 0700 -o smartdevops -g smartdevops "$DATA"

say "Settings $ETC/smartdevops.env"
run install -d -m 0750 -o root -g smartdevops "$ETC"
if [ -f "$ETC/smartdevops.env" ]; then
  echo "    keeping the existing file"
else
  run install -m 0640 -o root -g smartdevops "$HERE/smartdevops.env.example" "$ETC/smartdevops.env"
  [ -n "$BACKUP_DIR" ] && run sed -i "s|^SDO_BACKUP_DIR=.*|SDO_BACKUP_DIR=$BACKUP_DIR|" "$ETC/smartdevops.env"
fi
EFFPORT="$(sed -n 's/^SDO_PORT=//p' "$ETC/smartdevops.env" 2>/dev/null | tail -1 | tr -d '[:space:]' || true)"
EFFPORT="${EFFPORT:-8097}"
EFFBACKUP="$(sed -n 's/^SDO_BACKUP_DIR=//p' "$ETC/smartdevops.env" 2>/dev/null | tail -1 | tr -d '[:space:]' || true)"
EFFBACKUP="${EFFBACKUP:-$BACKUP_DIR}"

if [ "$DRY" = 0 ] && ! systemctl is-active --quiet smartdevops 2>/dev/null; then
  if ss -ltnH "sport = :$EFFPORT" | grep -q .; then
    echo "Port $EFFPORT is already used by another program. Set SDO_PORT in $ETC/smartdevops.env and run again." >&2
    exit 1
  fi
fi

say "Databases overrides $ETC/databases.conf (optional; databases are found automatically)"
if [ -f "$ETC/databases.conf" ]; then
  echo "    keeping the existing file"
else
  run install -m 0640 -o root -g smartdevops "$HERE/databases.conf.example" "$ETC/databases.conf"
  echo "    created from the example (only needed for a name, a backup folder or ignore lines)"
fi

say "Backup folder"
if [ -n "$EFFBACKUP" ]; then
  PARENT="$(dirname "$EFFBACKUP")"
  if [ "$DRY" = 0 ] && ! mountpoint -q "$PARENT" 2>/dev/null; then
    echo "    $PARENT is not a mounted drive: the backup folder is not created (the timer will report it)."
  else
    run install -d -m 0700 -o smartdevops -g smartdevops "$EFFBACKUP"
    # The stick's root may be private to another app; give this user traverse (x) only, nothing to read.
    if [ "$DRY" = 1 ] || ! sudo -u smartdevops test -x "$PARENT"; then
      if command -v setfacl >/dev/null || [ "$DRY" = 1 ]; then
        run setfacl -m u:smartdevops:--x "$PARENT"
      else
        echo "    setfacl is missing: run 'sudo apt install acl' and this script again, or the backup cannot reach $EFFBACKUP." >&2
      fi
    fi
  fi
  run install -d -m 0755 "$UNITS/smartdevops-backup.service.d"
  if [ "$DRY" = 1 ]; then
    echo "    would write: $UNITS/smartdevops-backup.service.d/backup-dir.conf (ReadWritePaths=-$EFFBACKUP)"
  else
    printf '[Service]\nReadWritePaths=-%s\n' "$EFFBACKUP" > "$UNITS/smartdevops-backup.service.d/backup-dir.conf"
  fi
  # The databases helper looks for backup copies by name on the same drive (D36).
  run install -d -m 0755 "$UNITS/smartdevops-dbs.service.d"
  if [ "$DRY" = 1 ]; then
    echo "    would write: $UNITS/smartdevops-dbs.service.d/backup-root.conf (SDO_DBS_BACKUP_ROOT=$PARENT)"
  else
    printf '[Service]
Environment=SDO_DBS_BACKUP_ROOT=%s
' "$PARENT" > "$UNITS/smartdevops-dbs.service.d/backup-root.conf"
  fi
else
  echo "    no backup folder set: the daily backup is not enabled"
fi

say "Apps overrides $ETC/apps.conf (optional; apps are put together automatically)"
if [ -f "$ETC/apps.conf" ]; then
  echo "    keeping the existing file"
else
  run install -m 0640 -o root -g smartdevops "$HERE/apps.conf.example" "$ETC/apps.conf"
  echo "    created from the example (only needed to name, join or split apps, or set a health path)"
fi

say "Cloudflare routes $ETC/network.conf (optional, D48; never created or overwritten here)"
run install -m 0644 "$HERE/network.conf.example" "$ETC/network.conf.example"
if [ -f "$ETC/network.conf" ]; then
  echo "    $ETC/network.conf exists (the ports helper reads it)"
else
  echo "    no $ETC/network.conf: the Network page shows no Cloudflare routes. See $ETC/network.conf.example."
fi

say "Handbook house rules $ETC/handbook.md (optional, D80; never created or overwritten here)"
run install -m 0644 "$HERE/handbook.md.example" "$ETC/handbook.md.example"
if [ -f "$ETC/handbook.md" ]; then
  echo "    $ETC/handbook.md exists (shown under House rules on the Handbook page)"
else
  echo "    no $ETC/handbook.md: the Handbook has no house rules. See $ETC/handbook.md.example (root-owned, mode 0644)."
fi

say "systemd units and the set-password command"
for f in smartdevops.service smartdevops-backup.service smartdevops-backup.timer \
         smartdevops-ports.service smartdevops-ports.timer smartdevops-ports.path \
         smartdevops-dbs.service smartdevops-dbs.timer smartdevops-dbs.path \
         smartdevops-apps.service smartdevops-apps.timer smartdevops-apps.path \
         smartdevops-logs.service smartdevops-logs.timer smartdevops-logs.path; do
  run install -m 0644 "$HERE/$f" "$UNITS/$f"
done
if [ "$DRY" = 1 ]; then
  echo "    would write: $BIN"
else
  cat > "$BIN" <<WRAP
#!/usr/bin/env bash
# Sets the SmartDevOps password (asks twice; signs out every open session).
set -euo pipefail
[ "\$(id -u)" = 0 ] || { echo "Run with sudo." >&2; exit 1; }
set -a; . $ETC/smartdevops.env; set +a
exec sudo -u smartdevops env SDO_DATA_DIR="\$SDO_DATA_DIR" PYTHONPATH=$APP/server python3 -m smartdevops set-password
WRAP
  chmod 0755 "$BIN"
fi
# AG-2 (D88): agent tokens are made and removed only here, as the smartdevops user.
if [ "$DRY" = 1 ]; then
  echo "    would write: $TOKBIN"
else
  cat > "$TOKBIN" <<WRAP
#!/usr/bin/env bash
# SmartDevOps agent tokens (AG-2): add <name> | remove <name> | list. A new token is shown once.
set -euo pipefail
[ "\$(id -u)" = 0 ] || { echo "Run with sudo." >&2; exit 1; }
set -a; . $ETC/smartdevops.env; set +a
exec sudo -u smartdevops env SDO_DATA_DIR="\$SDO_DATA_DIR" PYTHONPATH=$APP/server python3 -m smartdevops agent-token "\$@"
WRAP
  chmod 0755 "$TOKBIN"
fi
# ALERT-1 (D106): one Telegram test message, as the smartdevops user (reads the bot settings from the env file).
if [ "$DRY" = 1 ]; then
  echo "    would write: $ALERTBIN"
else
  cat > "$ALERTBIN" <<WRAP
#!/usr/bin/env bash
# SmartDevOps alerts: sends one test message to the Telegram chat in the env file and prints the result.
set -euo pipefail
[ "\$(id -u)" = 0 ] || { echo "Run with sudo." >&2; exit 1; }
set -a; . $ETC/smartdevops.env; set +a
# The bot settings pass through the environment (--preserve-env), never on the command line, which any user could read.
exec sudo -u smartdevops --preserve-env=SDO_TELEGRAM_TOKEN,SDO_TELEGRAM_CHAT,SDO_ALERT_SUMMARY,SDO_ALERT_QUIET,SDO_ALERT_MAX_PER_DAY env SDO_DATA_DIR="\$SDO_DATA_DIR" PYTHONPATH=$APP/server python3 -m smartdevops alert-test
WRAP
  chmod 0755 "$ALERTBIN"
fi
run systemctl daemon-reload

if [ "$START" = 1 ]; then
  say "Start"
  run systemctl enable smartdevops.service
  if ! run systemctl restart smartdevops.service; then
    echo "The service did not start. Previous code is in $APP/server.old and $APP/web.old." >&2
    exit 1
  fi
  if [ -n "$EFFBACKUP" ]; then run systemctl enable --now smartdevops-backup.timer; fi
  # Ports helper (root, read-only, D24): hourly, and on Refresh through the .path unit.
  run systemctl enable --now smartdevops-ports.timer smartdevops-ports.path
  run systemctl start smartdevops-ports.service || echo "    the ports helper failed once: see journalctl -u smartdevops-ports"
  # Databases helper (root, read-only, D33): hourly, and on Refresh through its own .path unit.
  run systemctl enable --now smartdevops-dbs.timer smartdevops-dbs.path
  run systemctl start smartdevops-dbs.service || echo "    the databases helper failed once: see journalctl -u smartdevops-dbs"
  # Apps helper (root, read-only, D41): git metadata of each service's folder, hourly and on Refresh.
  run systemctl enable --now smartdevops-apps.timer smartdevops-apps.path
  run systemctl start smartdevops-apps.service || echo "    the apps helper failed once: see journalctl -u smartdevops-apps"
  # Logs helper (root, read-only, D61): masked errors and warnings from the journal, hourly and on Refresh.
  run systemctl enable --now smartdevops-logs.timer smartdevops-logs.path
  run systemctl start smartdevops-logs.service || echo "    the logs helper failed once: see journalctl -u smartdevops-logs"
  run rm -rf "$APP/server.old" "$APP/web.old"
fi

say "Tailscale serve (tailnet only, never funnel)"
SERVE_RESULT="skipped"
if [ -z "$SERVE_PORT" ]; then
  echo "    skipped (--no-serve)"
elif [ "$DRY" = 1 ]; then
  echo "    would run: tailscale serve --bg --https=$SERVE_PORT http://127.0.0.1:$EFFPORT"
elif ! command -v tailscale >/dev/null; then
  SERVE_RESULT="tailscale command not found"
else
  STATUS="$(tailscale serve status 2>&1 || true)"
  if grep -A3 -- ":$SERVE_PORT " <<<"$STATUS" | grep -q -- "127.0.0.1:$EFFPORT"; then
    SERVE_RESULT="already serving on :$SERVE_PORT"
  elif grep -q -- ":$SERVE_PORT " <<<"$STATUS"; then
    SERVE_RESULT="HTTPS port $SERVE_PORT is used by another serve entry: run again with --serve-port <free port>"
  elif OUT="$(tailscale serve --bg --https="$SERVE_PORT" "http://127.0.0.1:$EFFPORT" 2>&1)"; then
    if tailscale serve status 2>/dev/null | grep -A3 -- ":$SERVE_PORT " | grep -q -- "127.0.0.1:$EFFPORT"; then
      SERVE_RESULT="added on :$SERVE_PORT"
    else
      SERVE_RESULT="tailscale accepted the command but the entry is not listed: $OUT"
    fi
  else
    SERVE_RESULT="tailscale serve failed: $OUT"
  fi
  echo "    $SERVE_RESULT"
fi

cat <<MSG

Done ($COMMIT). Tailscale serve: $SERVE_RESULT
  1. Set the password (first install only):   sudo smartdevops-set-password
  2. Check:                                     sudo bash $HERE/check.sh
  3. Open on any of your devices on the tailnet: https://<this Pi's tailnet name>:$SERVE_PORT
MSG

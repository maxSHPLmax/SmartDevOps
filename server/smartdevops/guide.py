"""GUIDE-1 (D110 to D117): what to do about each "Needs a look" item.

Every item carries a stable `kind` and its `subject` (unit, port, database, app), set where it is raised.
`guide(item)` turns that into plain guidance: what it means, commands to check the cause, commands (or a pointer
to the app's own settings) to fix it. The board runs none of them: the page shows them with Copy buttons.
Every value put into a command is shell-quoted with `shlex.quote` and comes from what the board itself read.
"""
from __future__ import annotations

import shlex
from typing import Callable

PAGES = {"Services": "services", "Backup": "", "Disk": "", "Pi": "", "Databases": "databases", "Apps": "apps",
         "Network": "network", "Logs": "logs"}
DB_CONF = "/etc/smartdevops/databases.conf"
APPS_CONF = "/etc/smartdevops/apps.conf"


def q(value) -> str:
    return shlex.quote(str(value))


def svc(unit: str | None) -> str:
    """A unit name as given, with .service added when it has no type suffix."""
    u = str(unit or "")
    return u if "." in u.rsplit("/", 1)[-1] else u + ".service"


def check(cmd: str, note: str = "") -> dict:
    return {"cmd": cmd, "note": note}


def fix(cmd: str | None, note: str = "") -> dict:
    """A fix; one that starts with sudo changes the Pi."""
    return {"cmd": cmd, "note": note, "changes": bool(cmd) and cmd.startswith("sudo ")}


def _g(means: str, checks=(), fixes=(), caution: str | None = None) -> dict:
    return {"means": means, "check": list(checks), "fix": list(fixes), "caution": caution}


# ---- one function per kind --------------------------------------------------------------------

def unit_failed(s):
    u = svc(s.get("unit"))
    return _g("%s stopped with an error and systemd marked it failed. If it is an app's main service, that app is down; "
              "if it is a job run by a timer, its last run did not finish." % u,
              [check("journalctl -u %s -n 50 --no-pager" % q(u), "The last lines usually name the cause."),
               check("systemctl status %s --no-pager" % q(u))],
              [fix("sudo systemctl restart %s" % q(u), "After fixing the cause: start it again (this also clears the failed state)."),
               fix("sudo systemctl reset-failed %s" % q(u), "Only clears the failed mark, for a one-off job you do not want to run again.")])


def backup_failed(s):
    u = svc(s.get("unit"))
    return _g("The backup job %s ended with an error the last time it ran, so its newest copy may be missing. "
              "The app itself keeps running." % u,
              [check("journalctl -u %s -n 40 --no-pager" % q(u),
                     "A missing folder, \"Permission denied\", or a full or unmounted backup disk are the usual causes.")],
              [fix("sudo systemctl start %s && systemctl status %s --no-pager" % (q(u), q(u)),
                   "After fixing the cause, run it once by hand; this also clears the failed state.")])


def _timer_of(u: str) -> str:
    return u.rsplit(".", 1)[0] + ".timer"


def backup_old(s):
    u = svc(s.get("unit"))
    return _g("The backup job %s has not run for more than a day, so the newest copy is old." % u,
              [check("systemctl list-timers --all --no-pager | grep -F %s" % q(_timer_of(u)), "Is its timer there, and when is it due next?"),
               check("journalctl -u %s -n 20 --no-pager" % q(u))],
              [fix("sudo systemctl enable --now %s" % q(_timer_of(u)), "If the timer is there but not active."),
               fix("sudo systemctl start %s" % q(u), "Run one backup now.")])


def backup_not_run(s):
    u = svc(s.get("unit"))
    stem = u.rsplit(".", 1)[0]
    return _g("systemd has no record of %s finishing since the Pi started. It may run from cron or by hand, or its timer may be missing." % u,
              [check("systemctl list-timers --all --no-pager | grep -F %s" % q(stem)),
               check("sudo grep -rF %s /etc/cron* /var/spool/cron 2>/dev/null" % q(stem), "A line here means cron runs it; then this warning only means systemd has no record.")],
              [fix("sudo systemctl start %s" % q(u), "Run it once now."),
               fix(None, "If cron or you run it on purpose, mute this item on the Alerts page.")])


def disk_unreadable(s):
    p = s.get("path") or "/mnt/backup"
    return _g("The board cannot read %s (%s). For the backup stick this usually means it is not plugged in or not mounted." % (s.get("disk") or "the disk", p),
              [check("findmnt %s" % q(p), "No output: nothing is mounted there."), check("ls -ld %s" % q(p))],
              [fix("sudo mount -a", "Mounts everything listed in /etc/fstab, after you plug the stick in."),
               fix(None, "If it is not in /etc/fstab, add a line for it so it mounts at boot.")])


def disk_full(s):
    p = s.get("path") or "/"
    return _g("%s is almost full. When it fills up, databases and logs can no longer be written and apps fail." % (s.get("disk") or p),
              [check("df -h %s" % q(p)),
               check("sudo du -xh --max-depth=2 %s 2>/dev/null | sort -h | tail -15" % q(p), "The biggest folders."),
               check("journalctl --disk-usage")],
              [fix("sudo journalctl --vacuum-size=200M", "Shrinks the system journal to 200 MB."),
               fix("sudo apt-get clean", "Removes downloaded package files."),
               fix(None, "Old backup copies or logs of an app are the next place to look; delete by hand only what you are sure about.")])


def temperature(s):
    return _g("The Pi is hot. Above about 80 °C it slows itself down.",
              [check("vcgencmd measure_temp"), check("top -bn1 | head -15", "Which program uses the CPU.")],
              [fix(None, "Give the Pi air: a case with a fan or a heat sink, away from other heat. If one program uses the CPU all the time, look at that app.")])


def memory(s):
    return _g("Most of the memory is in use. If it runs out, the kernel kills a program (see the Logs page).",
              [check("free -h"), check("ps -eo pid,user,rss,comm --sort=-rss | head -10", "The biggest programs.")],
              [fix(None, "If one app keeps growing, restart it and look for a leak; a MemoryMax= line in its unit limits it.")])


def throttling(now: bool):
    def f(s):
        return _g(("The Pi is slowing itself down right now" if now else "The Pi slowed itself down at least once since it started")
                  + ", because of low voltage or heat.",
                  [check("vcgencmd get_throttled"), check("journalctl -k --no-pager | grep -iE 'voltage|throttl' | tail -20")],
                  [fix(None, "Low voltage is the usual cause: use the official power supply and a short, thick cable. For heat, see the temperature item.")])
    return f


def unit_restarts(s):
    u = svc(s.get("unit"))
    return _g("%s crashed and was started again several times in 24 hours." % u,
              [check("journalctl -u %s --since -24h --no-pager | grep -iE 'error|exception|killed|traceback' | tail -30" % q(u)),
               check("systemctl show %s -p NRestarts,Result --no-pager" % q(u))],
              [fix(None, "The cause is in the app or its settings; the lines above usually name it.")])


def _db_line(s) -> str:
    return "%s %s %s %s" % (s.get("db") or "name", s.get("app") or "app", s.get("path") or "/path/to/file", s.get("folder") or "-")


def db_new(s):
    return _g("A database file the board had not seen before: %s." % (s.get("path") or s.get("db")),
              [check("ls -l %s" % q(s.get("path") or ""))],
              [fix(None, "If it belongs to an app, name it in %s with a line like: %s" % (DB_CONF, _db_line(s))),
               fix(None, "If it is a leftover, you may delete it by hand once you are sure; the board never deletes anything.")])


def db_missing(s):
    p = s.get("path") or ""
    return _g("The database file %s is listed but not there any more." % p,
              [check("ls -l %s" % q(p.rsplit("/", 1)[0] or "/"))],
              [fix(None, "If the app moved it, change its line in %s. If it was lost, restore the newest copy from its backup folder." % DB_CONF)])


def db_cannot_read(s):
    p = s.get("path") or ""
    return _g("The board could not open %s to read it. A write in progress, a lock or file permissions are the usual causes." % p,
              [check("sudo ls -l %s*" % q(p), "The file and its -wal and -shm files.")],
              [fix(None, "If it shows once, wait for the next reading. If it stays, check that the files are readable by root and that the app is not stuck.")])


def db_integrity(s):
    p = s.get("path") or ""
    return _g("SQLite's own check found damage in %s." % p,
              [check("sudo sqlite3 -readonly %s 'PRAGMA integrity_check;'" % q(p), "Needs the sqlite3 package.")],
              [fix(None, "Stop the app, copy the damaged file aside, restore the newest good copy from %s, then start the app." % (s.get("folder") or "its backup folder"))],
              caution="Do not run the app on a damaged database longer than needed; copy the file aside before you change anything.")


def db_backup_folder(s):
    f = s.get("folder") or ""
    return _g("The backup folder %s for %s cannot be read." % (f, s.get("db")),
              [check("ls -ld %s" % q(f))],
              [fix(None, "Create it or fix its permissions, or correct the folder in its line in %s." % DB_CONF)])


def db_no_backup(s):
    f = s.get("folder")
    return _g("No backup copy of %s was found%s." % (s.get("db"), " in %s" % f if f else ""),
              [check("ls -lt %s | head" % q(f)) if f else check("systemctl list-timers --all --no-pager | grep -i backup")],
              [fix(None, "Set up a backup for %s: a %s-backup.timer that copies the file to the backup stick (see the Handbook, Adding a new app)." % (s.get("app"), s.get("app")))])


def db_backup_old(s):
    f = s.get("folder") or ""
    return _g("The newest backup copy of %s is more than a day old." % s.get("db"),
              [check("ls -lt %s | head" % q(f)), check("systemctl list-timers --all --no-pager | grep -iF %s" % q(s.get("app") or ""))],
              [fix(None, "Run the app's backup job by hand, and check its timer; a failed backup also shows as its own item.")])


def _services(s) -> list[str]:
    return [svc(u) for u in (s.get("services") or [])]


def app_stopped(s):
    us = _services(s)
    return _g("Not all services of %s are running." % s.get("app"),
              [check("systemctl status %s --no-pager" % " ".join(q(u) for u in us))] + [check("journalctl -u %s -n 40 --no-pager" % q(u)) for u in us[:2]],
              [fix("sudo systemctl start %s" % " ".join(q(u) for u in us), "After fixing the cause.")])


def app_health(s):
    port, path, status = s.get("port"), s.get("path") or "/", s.get("status")
    url = "http://127.0.0.1:%s%s" % (port, path)
    means = ("%s does not answer its health check at all." % s.get("app") if status is None
             else "%s answers its health check with %s." % (s.get("app"), status) if status != 200
             else "%s answers its health check slowly (%s ms)." % (s.get("app"), s.get("ms")))
    fixes = [fix(None, "If the app has a real health address, tell the board in %s: health %s /that/path" % (APPS_CONF, s.get("app"))),
             fix(None, "Or switch the check off: health %s off" % s.get("app")),
             fix("sudo nano %s" % APPS_CONF, "Edit the file; the next apps reading uses it.")]
    if status is None:
        fixes = [fix("sudo systemctl restart %s" % " ".join(q(u) for u in _services(s)), "If the app is stuck.")] + fixes
    return _g(means,
              [check("curl -sS -o /dev/null -w '%%{http_code} %%{time_total}s\\n' %s" % q(url)) if port else check("systemctl status %s --no-pager" % " ".join(q(u) for u in _services(s)))],
              fixes)


def app_not_restarted(s):
    us = _services(s)
    return _g("New code of %s is on disk, but its service started before it arrived, so it still runs the old version." % s.get("app"),
              [check("systemctl status %s --no-pager" % " ".join(q(u) for u in us))],
              [fix("sudo systemctl restart %s" % " ".join(q(u) for u in us))])


def app_restarts(s):
    us = _services(s)
    return _g("%s crashed and was started again several times in 24 hours." % s.get("app"),
              [check("journalctl -u %s --since -24h --no-pager | grep -iE 'error|exception|traceback' | tail -30" % q(us[0])) if us else check("systemctl --failed")],
              [fix(None, "The cause is in the app; the Logs page groups its errors.")])


def net_new_public(s):
    port = s.get("port")
    kind = s.get("kind_of_entry")
    fixes = [fix(None, "If this was intended, nothing to do: the warning goes away after 7 days.")]
    if kind == "funnel" and port:
        fixes.append(fix("sudo tailscale funnel --https=%s off" % q(port), "If it was not intended: take it off the internet (it stays on your tailnet)."))
    elif kind == "cloudflare":
        fixes.append(fix(None, "If it was not intended: remove the route in the Cloudflare dashboard and its line in /etc/smartdevops/network.conf."))
    return _g("%s is now reachable from the internet (%s)." % (s.get("entry"), s.get("app") or "no app found"),
              [check("tailscale funnel status")], fixes)


def net_quick_tunnel(s):
    return _g("A Cloudflare quick tunnel publishes %s (port %s) on a random trycloudflare.com address, without any Cloudflare login. "
              "Anyone who has the address can reach it, and the address changes when cloudflared restarts." % (s.get("app") or "an app", s.get("port")),
              [check("systemctl status cloudflared --no-pager")],
              [fix(None, "If you use it on purpose (a phone app, a webhook), mute this item on the Alerts page."),
               fix("sudo systemctl disable --now cloudflared", "If you do not need it: stop the tunnel.")],
              caution="Stopping cloudflared breaks whatever uses the trycloudflare.com address today.")


def net_bypass(s):
    port, app = s.get("port"), s.get("app") or "the app"
    unit = s.get("unit")
    fixes = [fix(None, "In %s's own settings, make it listen on 127.0.0.1 instead of 0.0.0.0." % app)]
    if unit:
        fixes.append(fix("sudo systemctl restart %s" % q(unit), "Then restart it."))
    return _g("%s listens on every network interface (port %s), so any device on your home network reaches it directly, "
              "without the funnel or tunnel in front of it." % (app, port),
              [check("sudo ss -tnp state established '( sport = :%s )'" % int(port or 0),
                     "Connections from LAN addresses (192.168.x.x and similar) mean a device on your network uses this port.")],
              fixes,
              caution="If a sensor or another device on your network talks to this port, binding to localhost breaks it. Then keep it and mute the item instead.")


def net_tunnel_down(s):
    return _g("cloudflared runs but has no connection to Cloudflare, so everything published through it is unreachable.",
              [check("journalctl -u cloudflared -n 30 --no-pager"), check("systemctl status cloudflared --no-pager")],
              [fix("sudo systemctl restart cloudflared")])


def net_outside_not_seen(s):
    return _g("%s has not talked to %s (%s) for 24 hours. A daily job that has not run yet is a common, harmless reason." % (s.get("app"), s.get("name"), s.get("host")),
              [check("getent hosts %s" % q(s.get("host") or ""), "Does the name still resolve?")],
              [fix(None, "If %s no longer uses %s, remove its uses line from %s." % (s.get("app"), s.get("name"), APPS_CONF))])


def logs_app_errors(s):
    units = [svc(u) for u in (s.get("units") or [])]
    return _g("%s wrote errors to its log in the last 24 hours. The Logs page groups them." % s.get("app"),
              [check("journalctl -u %s --since -24h --no-pager | grep -iE 'error|critical|traceback' | tail -30" % q(u)) for u in units[:2]],
              [fix(None, "The cause is in the app or what it talks to; the Logs page shows each message with its count.")])


def kernel_power(s):
    return _g("The kernel reported low voltage. That can corrupt the SD card and makes the Pi slow itself down.",
              [check("vcgencmd get_throttled"), check("journalctl -k --since -24h --no-pager | grep -i volt")],
              [fix(None, "Use the official power supply and a short, thick cable; USB devices that draw much power (disks) need their own power.")])


def kernel_oom(s):
    return _g("The kernel ran out of memory and killed a program.",
              [check("journalctl -k --since -24h --no-pager | grep -iE 'out of memory|oom'", "Names the program that was killed."), check("free -h")],
              [fix(None, "Look at the app that was killed: restart it, find what makes it grow, or limit it with MemoryMax= in its unit.")])


GUIDES: dict[str, Callable[[dict], dict]] = {
    "unit-failed": unit_failed, "backup-failed": backup_failed, "backup-old": backup_old, "backup-not-run": backup_not_run,
    "disk-unreadable": disk_unreadable, "disk-full": disk_full, "temperature": temperature, "memory": memory,
    "throttling-now": throttling(True), "throttling-boot": throttling(False), "unit-restarts": unit_restarts,
    "db-new": db_new, "db-missing": db_missing, "db-cannot-read": db_cannot_read, "db-integrity": db_integrity,
    "db-backup-folder": db_backup_folder, "db-no-backup": db_no_backup, "db-backup-old": db_backup_old,
    "app-stopped": app_stopped, "app-health": app_health, "app-not-restarted": app_not_restarted, "app-restarts": app_restarts,
    "net-new-public": net_new_public, "net-quick-tunnel": net_quick_tunnel, "net-bypass": net_bypass,
    "net-tunnel-down": net_tunnel_down, "net-outside-not-seen": net_outside_not_seen,
    "logs-app-errors": logs_app_errors, "kernel-power": kernel_power, "kernel-oom": kernel_oom,
}


def guide(item: dict) -> dict | None:
    """Guidance for one "Needs a look" item, or None (the page then says "No guidance yet")."""
    f = GUIDES.get(item.get("kind") or "")
    if f is None:
        return None
    g = f(item.get("subject") or {})
    g["page"] = PAGES.get(item.get("area"), "")
    return g


def with_guides(items: list[dict]) -> list[dict]:
    for i in items:
        i["guide"] = guide(i)
    return items

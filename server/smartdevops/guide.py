"""GUIDE-1 (D110 to D117) and GUIDE-1b (D121 to D128): what an item or a mark means and what to do about it.

Every "Needs a look" item and every mark on a page carries a stable `kind` and its `subject` (unit, port, database,
app...), set where it is raised. `guide(item)` turns that into plain guidance:

- `serious`: {level now/soon/fine/info, label, text}: is it serious, and what it means for the owner, first;
- `seen`: what the board looked at and what it got, with the real names;
- `means`: what that tells the owner, in plain words;
- `check` / `fix`: commands to copy (the board runs none of them), each with a note on what to look for;
- `caution`, `page`, and `words`: the technical terms used in the texts with a short explanation (D122).

Every value put into a command is shell-quoted with `shlex.quote` and comes from what the board itself read.
All texts are fixed here: no AI and no outside call (D126).
"""
from __future__ import annotations

import re
import shlex
from typing import Callable

PAGES = {"Services": "services", "Backup": "services", "Disk": "", "Pi": "", "Databases": "databases", "Apps": "apps",
         "Network": "network", "Logs": "logs", "Host": "host"}
DB_CONF = "/etc/smartdevops/databases.conf"
APPS_CONF = "/etc/smartdevops/apps.conf"
HEALTH_SLOW_MS = 1000

SERIOUS = {"now": "Yes, act now", "soon": "Look soon", "fine": "Usually not", "info": "No, for information"}
PILL = {"now": "act now", "soon": "look soon", "fine": "usually fine", "info": "for information"}

# D122: technical words a text may use, each with a plain explanation (shown as a dotted-underline word on the page).
WORDS = {
    "systemd": "the Pi's service manager: it starts, stops and watches every program that runs in the background.",
    "unit": "systemd's name for one thing it manages: a service (a program that keeps running) or a timer.",
    "timer": "a schedule in systemd that starts a job at set times, like a scheduled task.",
    "cron": "an older way to run jobs at set times, from lines in /etc/crontab or a user's crontab.",
    "port": "a numbered door a program listens on; other programs connect to it by that number.",
    "LAN": "your home network: the devices on your Wi-Fi or cable at home.",
    "funnel": "Tailscale Funnel: puts an app on the internet at an https address of your tailnet.",
    "tailnet": "your private Tailscale network: only your own devices that are signed in to Tailscale.",
    "tunnel": "a connection the Pi keeps open to Cloudflare, so visitors reach an app through Cloudflare without an open port at home.",
    "health check": "every reading, the board opens one web address of each app, the way a browser would, to see that it answers.",
    "journal": "the Pi's central log, where every service writes its messages; journalctl reads it.",
    "kernel": "the core of the Pi's operating system; it manages memory, disks and devices.",
    "SQLite": "a database kept in one ordinary file; most of your apps use it.",
    "WAL": "a side file (its name ends in -wal) where SQLite keeps recent changes before it writes them into the main file.",
    "mounted": "attached to a folder so its files can be read; an unplugged or unmounted stick shows as an empty folder.",
    "throttling": "the Pi lowering its own speed to protect itself from heat or too little power.",
    "quick check": "SQLite's own test of a database file for damage.",
    "proxy": "the front door in front of an app (a funnel or a tunnel) that handles https and, where set up, a login.",
    "0.0.0.0": "\"every network\" when a program listens: it accepts connections from your LAN as well as from this Pi.",
    "127.0.0.1": "\"this Pi only\" when a program listens: only programs on the Pi itself can connect.",
    "deploy": "putting a new version of an app's code on the Pi.",
    "fstab": "the file /etc/fstab that lists the disks and sticks the Pi attaches at boot.",
    "SSH": "the terminal window you use to log in to the Pi from your PC.",
    "handover": "the note written at the end of a chat: where the project stands, what is still open and what to do next.",
    "branch": "a separate line of work in a project's history (git); the main line is usually called main.",
    "merge": "joining the work of a branch into the main line of the project.",
}
_WORD_RE = {w: re.compile(r"(?<![\w/:.-])%s(?![\w-]|:\d|\.\w|/)" % re.escape(w), 0 if w.isupper() or w[0].isdigit() else re.I) for w in WORDS}


def q(value) -> str:
    return shlex.quote(str(value))


def svc(unit: str | None) -> str:
    """A unit name as given, with .service added when it has no type suffix."""
    u = str(unit or "")
    return u if "." in u.rsplit("/", 1)[-1] else u + ".service"


def app_of(unit: str) -> str:
    """The app a unit belongs to, by name: gymtracker-backup.service -> gymtracker."""
    stem = str(unit or "").rsplit(".", 1)[0]
    return re.sub(r"-(backup|api|collector|server|db-server|worker)$", "", stem) or stem


def check(cmd: str, note: str = "", where: str = "") -> dict:
    """A read-only command to copy. `where` "pc" marks one that runs on the owner's PC (PowerShell), not on the Pi."""
    return {"cmd": cmd, "note": note, **({"where": where} if where else {})}


def fix(cmd: str | None, note: str = "") -> dict:
    """A fix; one that starts with sudo changes the Pi."""
    return {"cmd": cmd, "note": note, "changes": bool(cmd) and cmd.startswith("sudo ")}


def say(note: str) -> dict:
    """A step without a command."""
    return {"cmd": None, "note": note, "changes": False}


def _g(serious: str, stext: str, seen: str, means: str, checks=(), fixes=(), caution: str | None = None) -> dict:
    return {"serious": {"level": serious, "label": SERIOUS[serious], "pill": PILL[serious], "text": stext},
            "seen": seen, "means": means, "check": [c for c in checks if c], "fix": [f for f in fixes if f], "caution": caution}


def _n(n, word: str) -> str:
    return "%s %s%s" % (n, word, "" if n == 1 else "s")


def _status_cmd(units: list[str]) -> str:
    return "systemctl status %s --no-pager" % " ".join(q(u) for u in units)


# ---- services and backups ---------------------------------------------------------------------

def _is_backup(u: str) -> bool:
    return "backup" in u.lower()


def unit_failed(s):
    u = svc(s.get("unit"))
    look = check("journalctl -u %s -n 50 --no-pager" % q(u),
                 "Shows the last 50 log lines of %s. The cause is usually in the last few: an error message, \"Permission denied\", "
                 "a missing file or folder." % u)
    if _is_backup(u):
        return _g("now", "The last backup of %s did not finish, so your newest copy of its data may be missing. %s itself keeps working."
                  % (app_of(u), app_of(u)),
                  "The Pi's service manager (systemd) reports %s as failed: the last time it ran, it stopped with an error." % u,
                  "%s is a backup job: a timer starts it, it copies %s's data to the backup stick and stops. "
                  "\"Failed\" means the copy did not complete." % (u, app_of(u)),
                  [look],
                  [fix("sudo systemctl start %s && systemctl status %s --no-pager" % (q(u), q(u)),
                       "After fixing the cause, run the backup once by hand. This also clears the failed mark."),
                   fix("sudo systemctl reset-failed %s" % q(u), "Only clears the failed mark, without running it.")])
    return _g("now", "If %s is the main program of an app, that app is down now; if it is a job a timer runs, its last run did not finish." % u,
              "The Pi's service manager (systemd) reports %s as failed: it stopped with an error and was not started again." % u,
              "A program run by systemd ended with an error code. systemd gives up after a few quick retries and marks the unit failed "
              "until someone starts it again.",
              [look, check(_status_cmd([u]), "The \"Active:\" line says since when it is failed, and why (exit-code, signal, timeout).")],
              [fix("sudo systemctl restart %s" % q(u), "After fixing the cause, start it again. This also clears the failed mark."),
               fix("sudo systemctl reset-failed %s" % q(u), "Only clears the failed mark, for a one-off job you do not want to run again.")])


def backup_failed(s):
    u = svc(s.get("unit"))
    app = app_of(u)
    res = s.get("result")
    return _g("now", "The last backup of %s did not finish, so your newest copy of its data may be missing. %s itself keeps working." % (app, app),
              "The last run of the backup job %s ended with the result \"%s\" instead of \"success\"." % (u, res or "unknown"),
              "\"exit-code\" means the backup script itself reported an error; \"timeout\" means it took too long and was stopped; "
              "\"signal\" means it was killed. The copy of %s's data on the backup stick may be missing or half written." % app,
              [check("journalctl -u %s -n 40 --no-pager" % q(u),
                     "Look at the last lines: a missing folder, \"Permission denied\", \"No space left on device\" or a backup stick "
                     "that is not mounted are the usual causes.")],
              [fix("sudo systemctl start %s && systemctl status %s --no-pager" % (q(u), q(u)),
                   "After fixing the cause, run it once by hand. \"Active: inactive (dead)\" with status=0/SUCCESS means it worked; "
                   "this also clears the failed mark.")])


def _timer_of(u: str) -> str:
    return u.rsplit(".", 1)[0] + ".timer"


def backup_old(s):
    u = svc(s.get("unit"))
    hours = s.get("hours")
    return _g("soon", "Your newest backup of %s is more than a day old: if the SD card failed today, you would lose that day of data." % app_of(u),
              "The backup job %s last ran %s ago." % (u, _n(hours, "hour") if hours is not None else "more than a day"),
              "A timer normally starts this job every day. Either the timer is off, or the Pi was off at the planned time.",
              [check("systemctl list-timers --all --no-pager | grep -F %s" % q(_timer_of(u)),
                     "One line means the timer exists: NEXT says when it runs next. No line: there is no timer for it."),
               check("journalctl -u %s -n 20 --no-pager" % q(u), "The last run and how it ended.")],
              [fix("sudo systemctl enable --now %s" % q(_timer_of(u)), "If the timer exists but is not active: turn it on."),
               fix("sudo systemctl start %s" % q(u), "Run one backup now.")])


def backup_not_run(s):
    u = svc(s.get("unit"))
    stem = u.rsplit(".", 1)[0]
    return _g("soon", "Either this backup is started some other way (then all is well), or nothing starts it and %s has no fresh backup." % app_of(u),
              "Since the Pi last started, systemd has no record of %s finishing." % u,
              "The board learns when a backup ran from systemd. A backup that cron or you start by hand runs outside systemd, "
              "so systemd never records it, and the board cannot see it.",
              [check("systemctl list-timers --all --no-pager | grep -F %s" % q(stem), "A line here: a timer starts it, and NEXT says when."),
               check("sudo grep -rF %s /etc/cron* /var/spool/cron 2>/dev/null" % q(stem),
                     "A line here means cron runs it. Then the backup is fine and only the board cannot see it.")],
              [fix("sudo systemctl start %s" % q(u), "Run it once now through systemd, so the board sees a result."),
               say("If cron or you run it on purpose, mute this item on the Alerts page.")])


def unit_restarts(s):
    u = svc(s.get("unit"))
    n = s.get("n")
    return _g("soon", "%s works between crashes, but each crash interrupts whoever uses it, and something keeps making it crash." % u,
              "%s stopped unexpectedly and systemd started it again%s in the last 24 hours." % (u, " %s" % _n(n, "time") if n else " several times"),
              "Its unit says \"restart on failure\", so systemd brings it back each time. The crashes themselves have a cause in the program "
              "or what it needs (a database, a network address, memory).",
              [check("journalctl -u %s --since -24h --no-pager | grep -iE 'error|exception|killed|traceback' | tail -30" % q(u),
                     "The error lines just before each restart usually name the cause."),
               check("systemctl show %s -p NRestarts,Result --no-pager" % q(u), "How many restarts since it was last started by hand.")],
              [say("The fix is in the app or its settings; the lines above usually name it. Logs groups the same messages.")])


def host_not_running(s):
    u = svc(s.get("unit"))
    return _g("soon", "%s is meant to run but does not, so whatever needs it does not work right now." % (s.get("label") or u),
              "%s is set to start when the Pi starts (enabled), but it is not running now (%s)." % (u, s.get("active") or "inactive"),
              "Either it stopped on its own, someone stopped it by hand, or it failed to start after the last boot.",
              [check(_status_cmd([u]), "The \"Active:\" line says since when, and the last lines say why."),
               check("journalctl -u %s -n 30 --no-pager" % q(u))],
              [fix("sudo systemctl start %s" % q(u), "If it should run: start it."),
               fix("sudo systemctl disable %s" % q(u), "If you do not need it any more: stop it from starting at boot.")])


# ---- disks and the Pi -------------------------------------------------------------------------

def disk_unreadable(s):
    p = s.get("path") or "/mnt/backup"
    disk = s.get("disk") or "the disk"
    return _g("now" if "backup" in disk.lower() or "backup" in p else "soon",
              "While %s cannot be read, backups that write to it fail." % disk if "backup" in p.lower() or "Backup" in disk
              else "Programs that use %s cannot read or write their files." % p,
              "The board could not look into %s (%s)." % (p, disk),
              "For a USB stick this nearly always means it is unplugged, or it is plugged in but not mounted.",
              [check("findmnt %s" % q(p), "No output: nothing is mounted at %s." % p),
               check("lsblk -o NAME,SIZE,MOUNTPOINT", "Lists the disks the Pi sees. The stick is usually sda or sdb.")],
              [fix("sudo mount -a", "After you plug the stick in: attaches everything listed in fstab."),
               say("If the stick is not in fstab, add a line for it so it is mounted at every boot.")])


def disk_full(s):
    p = s.get("path") or "/"
    pct = s.get("percent")
    return _g("now" if (pct or 0) >= 95 else "soon",
              "When %s is full, apps can no longer save data and start failing." % (s.get("disk") or p),
              "%s is %s full%s." % (s.get("disk") or p, "%s %%" % pct if pct is not None else "almost", ", %s free" % s["free"] if s.get("free") else ""),
              "Databases, logs and backups grow over time. Old logs and downloaded package files are the safe things to remove first.",
              [check("df -h %s" % q(p), "Size, used and free space."),
               check("sudo du -xh --max-depth=2 %s 2>/dev/null | sort -h | tail -15" % q(p), "The 15 biggest folders, largest last."),
               check("journalctl --disk-usage", "How much the system journal takes.")],
              [fix("sudo journalctl --vacuum-size=200M", "Shrinks the system journal to 200 MB. Safe."),
               fix("sudo apt-get clean", "Removes downloaded package files. Safe."),
               say("Old backup copies or logs of an app are the next place to look. Delete by hand only what you are sure about.")])


def temperature(s):
    c = s.get("celsius")
    return _g("soon", "When the Pi gets too hot it slows down on purpose, so all apps get slower.",
              "The Pi's chip is at %s." % ("%s °C" % c if c is not None else "a high temperature"),
              "Up to about 70 °C is normal. From 80 °C the Pi lowers its own speed (throttling) to cool off.",
              [check("vcgencmd measure_temp", "The temperature now."),
               check("top -bn1 | head -15", "Which programs use the processor most (%CPU column).")],
              [say("Give the Pi air: a case with a fan or a heat sink, away from other heat. If one program uses the processor all the time, look at that app.")])


def memory(s):
    pct = s.get("percent")
    return _g("soon", "If memory runs out, the Pi stops a program by force, and the app behind it goes down.",
              "%s of the Pi's memory is in use." % ("%s %%" % pct if pct is not None else "Almost all"),
              "Programs need memory while they run. When it is nearly full, the next one that asks for more may be killed by the kernel.",
              [check("free -h", "The \"available\" column is what is still free."),
               check("ps -eo pid,user,rss,comm --sort=-rss | head -10", "The 10 programs using the most memory (RSS, in KB).")],
              [say("If one app keeps growing, restart it and look for the cause. A MemoryMax= line in its unit limits it.")])


def throttling(now: bool):
    def f(s):
        flags = ", ".join(s.get("flags") or [])
        return _g("now" if now else "soon",
                  "The Pi is slower than it should be right now, and if the cause is low power, the SD card is at risk." if now
                  else "It is not slow now, but something made it slow down earlier; usually a weak power supply.",
                  "The Pi reports throttling %s%s." % ("right now" if now else "at least once since it started", " (%s)" % flags if flags else ""),
                  "\"under-voltage\" means the power supply gave too little power; \"soft temperature limit\" or \"throttled\" means heat. "
                  "Both make the Pi lower its own speed to protect itself.",
                  [check("vcgencmd get_throttled", "0x0 means all is well; any other value means it happened."),
                   check("journalctl -k --no-pager | grep -iE 'voltage|throttl' | tail -20", "When it happened.")],
                  [say("Low voltage is the usual cause: use the official power supply and a short, thick cable. For heat, see the temperature item.")])
    return f


def kernel_power(s):
    n = s.get("n24")
    return _g("now", "Too little power can damage the SD card and makes the Pi slow itself down.",
              "The kernel logged \"under-voltage\"%s in the last 24 hours." % (" %s" % _n(n, "time") if n else ""),
              "The power supply did not deliver enough voltage at those moments. A weak power supply, a thin or long cable, "
              "or USB disks that draw much power are the usual causes.",
              [check("vcgencmd get_throttled", "0x0 means all is well now; any other value means it happened since boot."),
               check("journalctl -k --since -24h --no-pager | grep -i volt", "When it happened.")],
              [say("Use the official power supply and a short, thick cable. A USB disk that draws much power needs its own power.")])


def kernel_oom(s):
    return _g("now", "A program was stopped by force because memory ran out; if it was one of your apps, it was down at that moment.",
              "The kernel logged that it ran out of memory and killed a program%s." % (": \"%s\"" % s["message"][:120] if s.get("message") else ""),
              "When no memory is left, the kernel picks the biggest program and kills it to keep the Pi alive. systemd may have started it again.",
              [check("journalctl -k --since -24h --no-pager | grep -iE 'out of memory|oom'", "Names the program that was killed."),
               check("free -h", "How much memory is free now.")],
              [say("Look at the app that was killed: restart it, find what makes it grow, or limit it with MemoryMax= in its unit.")])


# ---- databases ------------------------------------------------------------------------------

def _db_line(s) -> str:
    return "%s %s %s %s" % (s.get("db") or "name", s.get("app") or "app", s.get("path") or "/path/to/file", s.get("folder") or "-")


def db_new(s):
    return _g("info", "Nothing is wrong. The board only wants to know which app %s belongs to and where its backups are." % s.get("db"),
              "The board found a database file it had not seen before: %s%s." % (s.get("path") or s.get("db"),
                                                                                 ", used by %s" % s["in_use_by"] if s.get("in_use_by") else ""),
              "The board finds SQLite files by itself. A new one usually means a new app or a new version of an app.",
              [check("ls -l %s" % q(s.get("path") or ""), "Owner, size and date of the file.")],
              [say("If it belongs to an app, name it in %s with a line like: %s" % (DB_CONF, _db_line(s))),
               fix("sudo nano %s" % DB_CONF, "Opens the board's database list. This changes only the board's own settings."),
               say("If it is a leftover, you may delete it by hand once you are sure; the board never deletes anything.")])


def db_missing(s):
    p = s.get("path") or ""
    return _g("now", "If %s still runs, it may have started with an empty database, and your data is not where it was." % (s.get("app") or "the app"),
              "The database file %s is listed but no longer there." % p,
              "Either the app moved or renamed its database (after an update), or the file was deleted.",
              [check("ls -l %s" % q(p.rsplit("/", 1)[0] or "/"), "What is in its folder now.")],
              [say("If the app moved it, change its line in %s. If it was lost, restore the newest copy from its backup folder." % DB_CONF)])


def db_cannot_read(s):
    p = s.get("path") or ""
    return _g("soon", "Usually a passing problem: the next reading within the hour mostly works. If it stays, the board cannot watch this database.",
              "The board could not open %s to read it%s." % (p, " (%s)" % s["error"][:120] if s.get("error") else ""),
              "Opening can fail while the app writes, when the file is locked, or when the board may not read the file or its folder.",
              [check("sudo ls -l %s*" % q(p), "The file and its WAL and -shm side files, with their owners.")],
              [say("If it shows once, wait for the next reading. If it stays for a day, check that root can read the files and the app is not stuck.")])


def db_integrity(s):
    p = s.get("path") or ""
    return _g("now", "Data in %s may be wrong or lost, and it can get worse while the app keeps writing." % (s.get("db") or p),
              "SQLite's own quick check found damage in %s." % p,
              "The file's inner structure is broken in places, usually after a power cut or a full disk while it was written.",
              [check("sudo sqlite3 -readonly %s 'PRAGMA integrity_check;'" % q(p), "\"ok\" means no damage; anything else lists it. Needs the sqlite3 package.")],
              [say("Stop the app, copy the damaged file aside, restore the newest good copy from %s, then start the app." % (s.get("folder") or "its backup folder"))],
              caution="Do not run the app on a damaged database longer than needed; copy the file aside before you change anything.")


def db_backup_folder(s):
    f = s.get("folder") or ""
    return _g("now", "The board cannot tell whether %s has backups at all." % s.get("db"),
              "The backup folder %s, set for %s, cannot be read." % (f, s.get("db")),
              "The folder is missing, on a stick that is not mounted, or the board may not read it.",
              [check("ls -ld %s" % q(f), "\"No such file or directory\" means the folder is not there.")],
              [say("Create it or fix its permissions, or correct the folder in its line in %s." % DB_CONF)])


def db_no_backup(s):
    f = s.get("folder")
    return _g("soon", "If the SD card fails, the data in %s is lost: there is no copy." % s.get("db"),
              "The board found no backup copy of %s%s." % (s.get("db"), " in %s" % f if f else " on the backup stick"),
              "The board looks for copies by the database's name on the backup stick, or in the folder set for it.",
              [check("ls -lt %s | head" % q(f)) if f else check("systemctl list-timers --all --no-pager | grep -i backup",
                                                                 "The backup jobs the Pi has. Is there one for %s?" % s.get("app"))],
              [say("Set up a backup for %s: a %s-backup.timer that copies the file to the backup stick (see the Handbook, Adding a new app)."
                   % (s.get("app"), s.get("app")))])


def db_backup_old(s):
    f = s.get("folder") or ""
    return _g("soon", "Your newest copy of %s is more than a day old: a failure today would lose that day of data." % s.get("db"),
              "The newest backup copy of %s in %s is more than a day old." % (s.get("db"), f or "its folder"),
              "Its backup job did not run, or ran and failed. A failed backup also shows as its own item.",
              [check("ls -lt %s | head" % q(f), "The copies, newest first, with their dates."),
               check("systemctl list-timers --all --no-pager | grep -iF %s" % q(s.get("app") or ""), "The app's timers and when they run next.")],
              [say("Run the app's backup job by hand and check its timer.")])


def db_changed_while_reading(s):
    return _g("info", "Nothing is wrong with %s. The board reads it again within the hour." % s.get("db"),
              "While the board was reading %s, %s wrote to it." % (s.get("db"), s.get("app") or "its app"),
              "The board reads databases strictly without changing them, so it threw that reading away rather than show a half-old, "
              "half-new picture. The size, tables and check shown are from the previous reading.",
              [], [say("Nothing. If the mark stays for a whole day, the app writes all the time; that is still fine.")])


def db_not_opened(s):
    return _g("info", "Nothing is wrong. The board only skipped looking inside %s." % s.get("db"),
              "The board did not open %s." % (s.get("path") or s.get("db")),
              "Opening this file would have made SQLite create side files next to it (WAL and -shm), and the board never writes on the Pi. "
              "Size and backups are still shown; tables and the quick check are not.",
              [], [say("Nothing to do.")])


def db_too_slow(s):
    return _g("info", "Nothing is wrong: the check was skipped, not failed.",
              "The quick check of %s did not finish within the board's time limit." % s.get("db"),
              "Big databases take longer to check than the board allows, so it stops rather than keep the file busy.",
              [check("sudo sqlite3 -readonly %s 'PRAGMA quick_check;'" % q(s.get("path") or ""), "Runs the same check without a time limit; \"ok\" means no damage.")] if s.get("path") else [],
              [say("Nothing, or run the check above once by hand at a quiet time.")])


def db_gone(s):
    return _g("info", "Nothing to do if you removed it on purpose.",
              "%s was not found since %s." % (s.get("db"), s.get("since") or "the last reading"),
              "The file was deleted or moved. The row stays on the page for 7 days so you notice, then it disappears.",
              [], [say("If it was not on purpose, see whether its app still works and restore it from its backup folder.")])


def db_leftover(s):
    p = s.get("path") or ""
    return _g("fine", "It only takes space. Nothing uses it.",
              "%s looks like a database of %s, an app that is no longer installed." % (p, s.get("belongs_to") or "an app"),
              "When an app is removed, its data files often stay behind.",
              [check("ls -l %s" % q(p), "Size and date of the file.")],
              [say("If you are sure you do not need it, delete it by hand. The board never deletes anything.")])


def db_column_changed(s):
    tables = ", ".join(s.get("tables") or [])
    return _g("info", "Nothing is wrong. It is a note that %s changed the shape of its data." % (s.get("app") or "the app"),
              "The structure of %s changed%s in the last 30 days." % (s.get("db"), " (tables: %s)" % tables if tables else ""),
              "Apps add or change columns when they get a new version. The changed columns are marked on the Structure tab for 30 days.",
              [], [say("Nothing to do unless you did not expect an update.")])


# ---- apps and their answers (D124) ----------------------------------------------------------

def _services(s) -> list[str]:
    return [svc(u) for u in (s.get("services") or [])]


def app_stopped(s):
    us = _services(s)
    app = s.get("app")
    return _g("now", "%s is not running (or only partly), so nobody can use it right now." % app,
              "Not all services of %s are running%s." % (app, ": %s" % ", ".join(us) if us else ""),
              "A service of the app stopped or failed and was not started again.",
              [check(_status_cmd(us), "The \"Active:\" line of each service says since when and why.")] +
              [check("journalctl -u %s -n 40 --no-pager" % q(u), "The last lines usually name the cause.") for u in us[:2]],
              [fix("sudo systemctl start %s" % " ".join(q(u) for u in us), "After fixing the cause.")] if us else [])


def answer_guide(who: str, port, path: str | None, status, ms, what: str = "app", units: list[str] | None = None) -> dict:
    """The answer of an app's health check or of the address behind a public entry decides the text (D124)."""
    path = path or "/"
    url = "http://127.0.0.1:%s%s" % (port, path)
    seen0 = "The board opened %s, the way a browser would" % url
    curl = check("curl -sS -o /dev/null -w '%%{http_code} %%{time_total}s\\n' %s" % q(url) if port else _status_cmd(units or []),
                 "Prints the answer code and how long it took.")
    try_paths = check("for p in /health /api/health /docs /api /status; do printf '%%s ' \"$p\"; curl -s -o /dev/null -w '%%{http_code}\\n' "
                      "\"http://127.0.0.1:%d$p\"; done" % int(port),
                      "Tries a few common addresses. A line that ends in 200 is an address %s answers." % who) if port else None
    conf = [say("Tell the board that address: add the line \"health %s /that/address\" to %s (with the address that gave 200). "
                "If none gave 200, add \"health %s off\" and the board stops checking it." % (who, APPS_CONF, who)),
            fix("sudo nano %s" % APPS_CONF, "Opens the board's apps settings. This changes only the board's own settings; the next reading uses it.")]
    logs = [check("journalctl -u %s --since -1h --no-pager | tail -30" % q(u), "Its last log lines: the error is usually there.") for u in (units or [])[:2]]
    if status is None:
        return _g("now", "%s is down or stuck: whoever opens it gets an error or waits forever." % who,
                  "%s, and got no answer at all%s." % (seen0, " within the time limit" if what == "app" else ""),
                  "Either nothing listens on port %s any more (the program stopped), or the program is so busy or stuck that it does not answer." % port,
                  [curl, check(_status_cmd(units), "Is it running?") if units else None] + logs,
                  [fix("sudo systemctl restart %s" % " ".join(q(u) for u in units), "If it is running but stuck: restart it.") if units else None])
    try:
        st = int(status)
    except (TypeError, ValueError):
        st = 0
    if st == 404:
        return _g("fine", "%s is running and answering. The board only asked it at an address that does not exist." % who,
                  "%s, and got 404 Not Found." % seen0,
                  "404 is what a web server answers for an address it has no page for. So %s is up; it simply has no page at %s. "
                  "An API often has none: its addresses start with /api/... You have not told the board which address to ask, "
                  "so it asked %s." % (who, path, "the front page" if path == "/" else path),
                  [try_paths], conf)
    if st in (401, 403):
        return _g("fine", "%s is running. It wants a login at that address, and the board does not log in." % who,
                  "%s, and got %d (%s)." % (seen0, st, "login needed" if st == 401 else "forbidden"),
                  "%d means the app is up but will not show that address without a login or permission. "
                  "The board never logs in to your apps." % st,
                  [try_paths], conf)
    if 300 <= st < 400:
        return _g("fine", "%s is running. It sends visitors on to another address, which is normal for a front page." % who,
                  "%s, and got %d (a redirect)." % (seen0, st),
                  "A %d tells the browser to go to another address, often a login page or /index.html. The board does not follow it." % st,
                  [check("curl -sSI %s | grep -i '^location'" % q(url), "Shows where it sends visitors.")] if port else [], conf)
    if st >= 500:
        return _g("soon", "%s is running but hit an error inside when the board asked; users may see errors too." % who,
                  "%s, and got %d (an error inside the app)." % (seen0, st),
                  "5xx codes mean the app received the request but failed while handling it: a bug, a missing database or a service "
                  "it depends on that is down.",
                  [curl] + logs, [say("The cause is in the app or what it needs; its log lines above usually name it.")])
    if st and 200 <= st < 300 and (ms or 0) > HEALTH_SLOW_MS:
        return _g("fine", "%s works, only slowly. Once is harmless; if it stays slow for days, look at it." % who,
                  "%s, and got an answer after %s ms." % (seen0, ms),
                  "Over a second for a simple page usually means the Pi or the app was busy at that moment.",
                  [curl, check("top -bn1 | head -15", "Is the Pi busy?")], [say("Nothing, unless it stays slow.")])
    return _g("soon" if st >= 400 else "fine", "%s answered with %s, which the board does not count as healthy." % (who, status),
              "%s, and got %s." % (seen0, status),
              "Codes from 200 to 299 mean all is well; 400 to 499 mean the request was refused; 500 and up mean an error inside the app.",
              [curl, try_paths], conf)


def app_health(s):
    return answer_guide(s.get("app") or "the app", s.get("port"), s.get("path"), s.get("status"), s.get("ms"), "app", _services(s))


def net_answer(s):
    who = s.get("app") or s.get("entry") or "the app"
    g = answer_guide(who, s.get("port"), s.get("path"), s.get("status"), s.get("ms"), "entry", [svc(s["unit"])] if s.get("unit") else [])
    g["seen"] = "Behind the public entry %s is port %s on this Pi. %s" % (s.get("entry"), s.get("port"), g["seen"])
    return g


def app_not_restarted(s):
    us = _services(s)
    app = s.get("app")
    return _g("soon", "You deployed new code, but %s still runs the old version until it restarts; your change is not live yet." % app,
              "New code of %s%s is on disk, but its service started before it arrived." % (app, " (%s)" % s["version"] if s.get("version") else ""),
              "A running program keeps the code it started with. It only picks up new code when it starts again.",
              [check(_status_cmd(us), "The \"Active: active (running) since\" time is older than the deploy.")],
              [fix("sudo systemctl restart %s" % " ".join(q(u) for u in us), "Restarts it with the new code; a few seconds of downtime.")] if us else [])


def app_restarts(s):
    us = _services(s)
    n = s.get("n")
    return _g("soon", "%s works between crashes, but each crash interrupts its users." % s.get("app"),
              "Services of %s crashed and were started again%s in 24 hours." % (s.get("app"), " %s" % _n(n, "time") if n else " several times"),
              "systemd brings it back each time; the crashes have a cause in the app or what it needs.",
              [check("journalctl -u %s --since -24h --no-pager | grep -iE 'error|exception|traceback' | tail -30" % q(us[0]),
                     "The error lines just before each restart.") if us else check("systemctl --failed")],
              [say("The cause is in the app; the Logs page groups its errors.")])


# ---- network ----------------------------------------------------------------------------------

def net_new_public(s):
    port = s.get("port")
    kind = s.get("kind_of_entry")
    fixes = [say("If you did this on purpose, nothing to do: the mark goes away after 7 days.")]
    if kind == "funnel" and port:
        fixes.append(fix("sudo tailscale funnel --https=%s off" % q(port), "If it was not on purpose: takes it off the internet (it stays on your tailnet)."))
    elif kind == "cloudflare":
        fixes.append(say("If it was not on purpose: remove the route in the Cloudflare dashboard and its line in /etc/smartdevops/network.conf."))
    return _g("soon", "Anyone on the internet can now open %s. Fine if you did it; if you did not, act now." % (s.get("app") or s.get("entry")),
              "A new public entry appeared: %s → %s." % (s.get("entry"), s.get("target") or s.get("app") or "?"),
              "Through a %s, this address is reachable from anywhere, not only from your own devices." % ("funnel" if kind == "funnel" else "tunnel"),
              [check("tailscale funnel status", "Everything Tailscale publishes, and where it goes.")], fixes)


def net_quick_tunnel(s):
    return _g("soon", "%s is on the internet without a login; anyone who learns the address can open it." % (s.get("app") or "An app"),
              "cloudflared runs a quick tunnel to port %s (%s) at a random trycloudflare.com address." % (s.get("port"), s.get("app") or "?"),
              "A quick tunnel is Cloudflare's test mode: no account, no login in front, and a new random address each time cloudflared restarts.",
              [check("systemctl status cloudflared --no-pager", "Since when it runs. Its log shows the address.")],
              [say("If you use it on purpose (a phone app, a webhook), mute this item on the Alerts page."),
               fix("sudo systemctl disable --now cloudflared", "If you do not need it: stops the tunnel now and at boot.")],
              caution="Stopping cloudflared breaks whatever uses the trycloudflare.com address today.")


def net_bypass(s):
    port, app = s.get("port"), s.get("app") or "the app"
    unit = s.get("unit")
    fixes = [say("In %s's own settings, make it listen on 127.0.0.1 instead of 0.0.0.0." % app)]
    if unit:
        fixes.append(fix("sudo systemctl restart %s" % q(unit), "Then restart it."))
    return _g("soon", "Devices on your home network reach %s directly, without the front door you put in front of it. Not the internet." % app,
              "%s accepts connections on port %s on every network of the Pi (shown as *:%s), including your home Wi-Fi." % (app, port, port),
              "You reach %s through a funnel or tunnel (its proxy). Because it also listens on 0.0.0.0, a phone, TV or guest on your "
              "LAN can open it at the Pi's address and skip that front door." % app,
              [check("sudo ss -tnp state established '( sport = :%s )'" % int(port or 0),
                     "Who is connected right now. Addresses like 192.168.x.x are devices on your LAN.")],
              fixes,
              caution="If a sensor or another device on your network talks to this port on purpose, closing it breaks that device. Then keep it and mute the item.")


def net_lan_own(s):
    port, app = s.get("port"), s.get("app") or "your service"
    return _g("fine", "Only devices on your home network can reach it, not the internet. Fine if that is what it is for.",
              "%s listens on port %s on every network of the Pi, so devices on your LAN can connect to it." % (app, port),
              "That is normal for something your home devices use (a sensor, a printer, a media server). If only programs on the Pi "
              "should use it, it is safer to listen on 127.0.0.1.",
              [check("sudo ss -tnp state established '( sport = :%s )'" % int(port or 0), "Who is connected right now; 192.168.x.x are home devices.")],
              [say("If nothing on your network needs it: in %s's settings, listen on 127.0.0.1 instead of 0.0.0.0, then restart it." % app)])


def net_entry_gone(s):
    return _g("info", "Nothing to do if you removed it on purpose.",
              "The entry %s is no longer there (since %s)." % (s.get("entry"), s.get("since") or "the last reading"),
              "The row stays for 7 days so you notice, then it disappears.",
              [], [say("If you did not remove it, whoever used that address cannot reach the app any more.")])


def net_tunnel_down(s):
    return _g("now", "Everything you publish through Cloudflare is unreachable right now.",
              "cloudflared runs, but it has no connection to Cloudflare.",
              "cloudflared is the program that keeps the tunnel to Cloudflare open. The internet connection, Cloudflare, or cloudflared itself has a problem.",
              [check("journalctl -u cloudflared -n 30 --no-pager", "Its last lines say why it cannot connect."),
               check("systemctl status cloudflared --no-pager")],
              [fix("sudo systemctl restart cloudflared", "Often enough after a network outage.")])


def net_outside_not_seen(s):
    return _g("fine", "Usually nothing: a job that runs less than once a day is the common reason.",
              "%s has not talked to %s (%s) for 24 hours." % (s.get("app"), s.get("name"), s.get("host")),
              "You told the board that %s uses %s. The board watches the Pi's connections, and has not seen one to it for a day." % (s.get("app"), s.get("name")),
              [check("getent hosts %s" % q(s.get("host") or ""), "Does the name still lead to an address? No output means it does not.")],
              [say("If %s no longer uses %s, remove its uses line from %s." % (s.get("app"), s.get("name"), APPS_CONF))])


def net_outside_error(s):
    return _g("soon", "The board cannot watch whether %s still reaches %s." % (s.get("app"), s.get("name")),
              "The board could not look up %s (%s)%s." % (s.get("name"), s.get("host"), ": %s" % s["error"] if s.get("error") else ""),
              "Usually the name in the uses line has a typo, or the service changed its address.",
              [check("getent hosts %s" % q(s.get("host") or ""), "No output means the name does not lead to an address.")],
              [say("Correct the uses line in %s." % APPS_CONF)])


# ---- logs (D126) ------------------------------------------------------------------------------

LOG_PATTERNS = [
    ("traceback", re.compile(r"Traceback \(most recent call last\)|^\w+(Error|Exception):", re.M),
     "A Python program hit an error it did not handle. The last line of the traceback names the error, the lines above say where in the code.",
     "Read the whole traceback in the log: the last line is the error, the line above it the place in the app's code."),
    ("connection refused", re.compile(r"connection refused|ECONNREFUSED|Errno 111", re.I),
     "The program tried to connect to another program (on this Pi or elsewhere) and nothing was listening there. Usually the other program is stopped, or the address or port in the settings is wrong.",
     "The lines around it usually name the address. Is that program running (Services page, or ss -tlnp)?"),
    ("timed out", re.compile(r"timed out|timeout|ETIMEDOUT", re.I),
     "The program waited for an answer (a website, a device, a database) and gave up. Often a passing network problem; many in a row mean the other side is down.",
     "Which address it waited for is usually in the same line or the one before."),
    ("permission denied", re.compile(r"permission denied|EACCES|Operation not permitted", re.I),
     "The program may not read or write a file or folder, usually after files were copied or created by another user.",
     "The line usually names the file. Compare its owner (ls -l) with the user the service runs as."),
    ("no space", re.compile(r"No space left on device|ENOSPC|disk full", re.I),
     "A disk is full, so the program could not write.",
     "Run df -h to see which disk is full."),
    ("address in use", re.compile(r"address already in use|EADDRINUSE|Errno 98", re.I),
     "The program wanted to listen on a port another program already uses, so it could not start its server.",
     "sudo ss -tlnp shows which program has that port."),
    ("name resolution", re.compile(r"Name or service not known|Temporary failure in name resolution|getaddrinfo|NXDOMAIN|could not resolve", re.I),
     "The program could not turn a name (like api.example.com) into an address: no internet at that moment, or a wrong name.",
     "If it happens only now and then, the internet connection dropped briefly."),
    ("certificate", re.compile(r"certificate|SSL|TLS handshake", re.I),
     "A secure (https) connection failed: a certificate expired, does not match the name, or the clock is wrong.",
     "The line usually names the address; timedatectl shows whether the Pi's clock is right."),
    ("database locked", re.compile(r"database is locked|SQLITE_BUSY", re.I),
     "Two programs (or two parts of one app) wanted to write to the same SQLite database at once; one had to give up.",
     "Now and then is harmless; often means two writers fight over one database."),
    ("out of memory", re.compile(r"out of memory|oom-kill|Killed process|MemoryError|Cannot allocate memory", re.I),
     "Memory ran out and a program was stopped or could not continue.",
     "free -h shows the memory now; the kernel log names what was killed."),
    ("under-voltage", re.compile(r"under-?voltage", re.I),
     "The power supply gave too little power at that moment; that can damage the SD card.",
     "Use the official power supply and a short, thick cable."),
    ("start too quickly", re.compile(r"Start request repeated too quickly", re.I),
     "systemd tried to start the service several times in a row, it failed each time, and systemd gave up.",
     "The lines before this one say why each start failed."),
    ("failed with result", re.compile(r"Failed with result|Main process exited, code=", re.I),
     "systemd's own note that the program ended with an error. The real cause is in the program's lines just before this one.",
     "Look at the lines before this one in the same service's log."),
    ("failed to start", re.compile(r"Failed to start", re.I),
     "systemd could not start a service; the cause is in that service's own lines.",
     "journalctl -u with that service's name shows why."),
]


def log_pattern(message: str):
    for name, rx, means, hint in LOG_PATTERNS:
        if rx.search(message or ""):
            return name, means, hint
    return None


def _journal_cmd(s) -> str:
    if s.get("user_unit"):
        return "journalctl _SYSTEMD_USER_UNIT=%s --since -24h --no-pager | tail -40" % q(s["user_unit"])
    if s.get("unit") == "kernel":
        return "journalctl -k --since -24h --no-pager | tail -40"
    return "journalctl -u %s --since -24h --no-pager | tail -40" % q(svc(s.get("unit")))


def logs_group(s):
    msg = s.get("message") or ""
    err = s.get("level") in ("err", "error")
    own = s.get("own", s.get("kind") == "own")
    n = s.get("n24") or 0
    who = s.get("user_unit") or s.get("unit") or "a service"
    p = log_pattern(msg)
    if err and own and (n >= 24 or s.get("new")):
        level = "soon"
        stext = "%s keeps reporting this error (%s in 24 h)%s; something it needs is not working." % (
            s.get("app") or who, _n(n, "time"), ", and it is new" if s.get("new") else "")
    elif err and own:
        level, stext = "fine", "A few error lines (%s in 24 h). Often a retry worked afterwards; look if it keeps coming." % _n(n, "time")
    elif err:
        level, stext = "fine", "A system service reported an error %s in 24 h. Usually harmless unless something you use stopped working." % _n(n, "time")
    else:
        level, stext = "info", "A warning, not an error: the program carried on. Worth a look only if it is very frequent or something does not work."
    if p and p[0] in ("no space", "out of memory", "under-voltage"):
        level = "now"
    seen = "%s wrote this %s line to the journal %s in the last 24 hours%s." % (
        who, "error" if err else "warning", _n(n, "time"), "; it is new: it was not there the day before" if s.get("new") else "")
    if p:
        means = "\"%s\": %s" % (p[0], p[1])
        note = p[2]
    else:
        means = ("The program reported that something went wrong. The message itself is the best clue; one line is often harmless "
                 "(a retry that worked), the same line every hour is worth a look.") if err else \
                "The program reported something unusual but carried on."
        note = "The lines around it often say more than the line itself."
    return _g(level, stext, seen, means,
              [check(_journal_cmd(s), note)],
              [say("The fix depends on the message; the lines around it usually say what the program tried to do.")])


def logs_app_errors(s):
    g = logs_group({**s, "level": "err", "own": True})
    g["seen"] = "%s wrote %s in the last 24 hours. The busiest: \"%s\". %s" % (
        s.get("app"), _n(s.get("n24") or 0, "error line"), (s.get("message") or "")[:120], "The Logs page groups them by message.")
    return g


def logs_line_limit(s):
    units = ", ".join(s.get("units") or [])
    return _g("info", "Nothing is broken; only the counts for %s are lower than the real numbers." % (units or "these services"),
              "%s wrote so many lines that the board stopped reading at its limit." % (units or "Some services"),
              "The board reads at most a fixed number of journal lines per reading. The counts shown are \"at least\"; older lines were not read.",
              [check("journalctl -u %s --since -1h --no-pager | wc -l" % q(svc((s.get("units") or ["x"])[0])), "How many lines it wrote in the last hour.")] if s.get("units") else [],
              [say("A service that writes that much usually repeats one error; fix that and the flood stops.")])


def helper_error(s):
    text = s.get("text") or "unknown error"
    conf = re.search(r"\b(apps|databases|network)\.conf\b.*\bline\b", text)
    if conf:
        return _g("soon", "One line of the board's own settings is ignored until you correct it; whatever it should set has no effect.",
                  "The board read its settings and found a line it does not understand: %s" % text,
                  "Each settings file under /etc/smartdevops is read line by line. A line with a typo or an unknown word is skipped; "
                  "the rest of the file still works.",
                  [check("ls /etc/smartdevops/", "The board's settings files; the message names the file and the line number.")],
                  [fix("sudo nano /etc/smartdevops/%s.conf" % conf.group(1),
                       "Correct the line the message names. This changes only the board's own settings; the next reading uses it.")])
    return _g("soon", "The page may show older data until the next reading works.",
              "The board could not take this reading%s: %s" % (" (%s)" % s["page"] if s.get("page") else "", s.get("text") or "unknown error"),
              "The board reads the Pi through small helpers that run about hourly. One of them, or a settings file it reads, reported an error.",
              [check("systemctl list-units --all --no-pager 'smartdevops*'", "The board's own helpers; a failed one is marked."),
               check("journalctl -u smartdevops.service -n 30 --no-pager", "The board's own log.")],
              [say("If the error names a line in a settings file under /etc/smartdevops, correct that line.")])


# ---- projects (PROJ-1, D137): read from GitHub; the commands run on the owner's PC and only read ------------------

def _pc(cmd: str, note: str) -> dict:
    return check(cmd, note, "pc")


def _repo(s) -> str:
    return str(s.get("repo") or "this project")


def proj_unmerged(s):
    repo, main = _repo(s), s.get("default") or "main"
    names = [str(b) for b in (s.get("branches") or [])]
    first = names[0] if names else "unit/<name>"
    return _g("soon", "Work built on a separate branch is not merged yet, so the main line of %s does not have it." % repo,
              "On GitHub, %s has %s ahead of %s: %s." % (repo, _n(len(names), "work branch"), main, ", ".join(names) or "none named"),
              "A work branch is where one piece of work is built. \"Ahead\" means it holds changes that %s does not have. "
              "Until you merge it, the work is not part of the project, and a new chat that starts from %s will not know about it." % (main, main),
              [_pc("git branch -r --no-merged %s" % q(main), "Run it in the project folder. It lists the branches on GitHub whose work is not in %s yet." % main),
               _pc("git log --oneline %s..origin/%s" % (q(main), q(first)), "Shows the commits that only this branch has.")],
              [say("Read the branch's last report, then merge it yourself when you are happy with it. The board never merges or changes anything.")])


def proj_handover_old(s):
    repo, days = _repo(s), s.get("days")
    return _g("soon", "Code was pushed after the last handover, so the handover may not describe %s as it is now." % repo,
              "The newest handover in %s is dated %s. The last push to GitHub was %s, %s later." % (
                  repo, s.get("handover") or "?", s.get("pushed") or "?", _n(days, "day") if days is not None else "some days"),
              "A handover is the note written at the end of a chat. Work was pushed after it, so a new chat that starts from the handover "
              "would miss what happened since.",
              [_pc("git log -5 --oneline", "Run it in the project folder. Commits newer than the handover date are work the handover does not mention.")],
              [say("At the end of your next chat in this project, ask Claude for a new handover.")])


def proj_no_handover(s):
    repo = _repo(s)
    return _g("soon", "A new chat has no note to start from, so it has to work out where %s stands by reading the code." % repo,
              "The board looked in docs/handover/ of %s on GitHub and found no files there (or no such folder)." % repo,
              "A handover is the note written at the end of a chat: where the project stands, what is open and what to do next. "
              "Without one, the \"Where to continue\" page has nothing to show for this project.",
              [_pc("git ls-files docs/handover", "Run it in the project folder. Empty output means no handover is committed in your copy either.")],
              [say("At the end of your next chat in this project, ask Claude for a handover and commit it in docs/handover/. "
                   "If this project does not use handovers, add its name to SDO_GITHUB_DENY in the Pi's settings to hide it.")])


def proj_quiet(s):
    repo, days = _repo(s), s.get("days")
    return _g("info", "Nothing was pushed for a long time. That is normal for a finished project.",
              "The last push to %s was on %s, %s ago." % (repo, s.get("pushed") or "?", _n(days, "day") if days is not None else "a long time"),
              "The board only sees what is pushed. Quiet for 30 days or more means nothing changed on GitHub; work that exists "
              "only on your PC is not visible here.",
              [_pc("git status --short", "Run it in the project folder. Any line it prints is work that was never committed.")],
              [say("Nothing to do. To hide a finished project, add its name to SDO_GITHUB_DENY in the Pi's settings.")])


def proj_current(s):
    repo = _repo(s)
    return _g("fine", "The handover matches the last push, so a new chat can start from it.",
              "The newest handover in %s is dated %s, the last push was %s, and no work branch is ahead of %s." % (
                  repo, s.get("handover") or "?", s.get("pushed") or "?", s.get("default") or "main"),
              "The note written at the end of the last chat is not older than the code on GitHub, so it should describe the project as it is.",
              [_pc("git status --short", "The board sees only what is pushed. Run it in the project folder to see work that exists only on your PC.")],
              [say("Nothing to do. Use \"Copy prompt\" to continue from scratch.")])


def _owner_token(s) -> tuple[str, str]:
    """(who, setting): `the token of DMCockpit` and its setting, or the PROJ-1 words when the subject names no owner."""
    owner, setting = s.get("owner"), s.get("setting") or "SDO_GITHUB_TOKEN"
    return ("the token of %s" % owner if owner else "the token"), setting


def proj_github_error(s):
    what = "the list of repositories" if not s.get("repo") else s["repo"]
    if s.get("owner") and not s.get("repo"):
        what = "the repositories of %s" % s["owner"]
    return _g("soon", "The project pages may be out of date until the next reading works.",
              "The board asked GitHub for %s and the answer was: %s." % (what, s.get("reason") or "an error"),
              "The board reads GitHub itself, every 15 minutes, and keeps what it read last time. A failed reading leaves the old data in place.",
              [say("The short reason above says what went wrong: no network means the Pi cannot reach the internet; a timeout means GitHub was too slow; "
                   "HTTP 404 for an owner means GitHub has no account or organization with that name (check SDO_GITHUB_OWNER).")],
              [say("Nothing to change if it was a one-off. The board tries again at the next reading; Refresh asks for one now.")])


def proj_rate_limit(s):
    who, setting = _owner_token(s)
    return _g("fine", "GitHub limits how often the board may ask. It waits and tries again by itself.",
              "GitHub said the board used up the requests it allows per hour for %s. It waits until %s. The other owners are still read." % (
                  who if s.get("owner") else "its token", s.get("reset") or "the reset time"),
              "GitHub allows only a few requests an hour without a token and many more with one. Nothing is lost: what the board read earlier stays on the page.",
              [say("The page shows the time of the next try.")],
              [say("If this happens often and no token is set, make a read-only token on GitHub and put it in %s in the Pi's settings." % setting)])


def proj_token_rejected(s):
    who, setting = _owner_token(s)
    return _g("soon", "Private projects of %s cannot be read until the token is replaced. Public ones still work." % (s.get("owner") or "this owner"),
              "GitHub answered HTTP 401 to %s in the Pi's settings (%s): it does not accept the token." % (who, setting),
              "HTTP 401 means GitHub does not know the token. It was typed wrongly, it expired or you revoked it. The other owners are still read.",
              [say("On GitHub, open Settings, Developer settings, Fine-grained tokens and look at the token's expiry date.")],
              [say("Make a new fine-grained token (Contents: read, Metadata: read; its resource owner must be %s and it may need an owner of an "
                   "organization to approve it), put it in %s in /etc/smartdevops/smartdevops.env on the Pi, and restart the board."
                   % (s.get("owner") or "the same owner as before", setting))])


GUIDES: dict[str, Callable[[dict], dict]] = {
    "unit-failed": unit_failed, "backup-failed": backup_failed, "backup-old": backup_old, "backup-not-run": backup_not_run,
    "disk-unreadable": disk_unreadable, "disk-full": disk_full, "temperature": temperature, "memory": memory,
    "throttling-now": throttling(True), "throttling-boot": throttling(False), "unit-restarts": unit_restarts,
    "host-not-running": host_not_running,
    "db-new": db_new, "db-missing": db_missing, "db-cannot-read": db_cannot_read, "db-integrity": db_integrity,
    "db-backup-folder": db_backup_folder, "db-no-backup": db_no_backup, "db-backup-old": db_backup_old,
    "db-changed-while-reading": db_changed_while_reading, "db-not-opened": db_not_opened, "db-too-slow": db_too_slow,
    "db-gone": db_gone, "db-leftover": db_leftover, "db-column-changed": db_column_changed,
    "app-stopped": app_stopped, "app-health": app_health, "app-not-restarted": app_not_restarted, "app-restarts": app_restarts,
    "net-new-public": net_new_public, "net-quick-tunnel": net_quick_tunnel, "net-bypass": net_bypass, "net-lan-own": net_lan_own,
    "net-answer": net_answer, "net-entry-gone": net_entry_gone,
    "net-tunnel-down": net_tunnel_down, "net-outside-not-seen": net_outside_not_seen, "net-outside-error": net_outside_error,
    "logs-app-errors": logs_app_errors, "logs-group": logs_group, "logs-line-limit": logs_line_limit,
    "kernel-power": kernel_power, "kernel-oom": kernel_oom, "helper-error": helper_error,
    "proj-unmerged": proj_unmerged, "proj-handover-old": proj_handover_old, "proj-no-handover": proj_no_handover,
    "proj-quiet": proj_quiet, "proj-current": proj_current, "proj-github-error": proj_github_error,
    "proj-rate-limit": proj_rate_limit, "proj-token-rejected": proj_token_rejected,
}


def words_in(g: dict) -> list[dict]:
    """The WORDS terms used in a guide's texts (not in commands), in order of first use (D122)."""
    texts = [g["serious"]["text"], g["seen"], g["means"], g.get("caution") or ""]
    texts += [c.get("note") or "" for c in g["check"] + g["fix"]]
    blob = "\n".join(texts)
    found = []
    for w, rx in _WORD_RE.items():
        m = rx.search(blob)
        if m:
            found.append((m.start(), w))
    return [{"term": w, "text": WORDS[w]} for _, w in sorted(found)]


def guide_for(kind: str, subject: dict | None, page: str = "") -> dict | None:
    f = GUIDES.get(kind or "")
    if f is None:
        return None
    g = f(subject or {})
    g["page"] = page
    g["words"] = words_in(g)
    return g


def guide(item: dict) -> dict | None:
    """Guidance for one "Needs a look" item, or None (the page then says "No guidance yet")."""
    return guide_for(item.get("kind") or "", item.get("subject"), PAGES.get(item.get("area"), ""))


def with_guides(items: list[dict]) -> list[dict]:
    for i in items:
        i["guide"] = guide(i)
    return items

"""The only way the app runs a program: an allow-list in code, an argument list, no shell.

Each entry fixes the executable and its leading arguments. Extra arguments are allowed only
where the entry names a pattern for them, and each one must match it in full.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from typing import Callable, Sequence

MAX_OUTPUT = 256 * 1024
SAFE_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"}


class CommandNotAllowed(Exception):
    pass


class CommandFailed(Exception):
    pass


@dataclass(frozen=True)
class Spec:
    argv: tuple[str, ...]                 # absolute executable path and fixed arguments
    extra: tuple[str, ...] = ()           # regex for each allowed extra argument, matched in full
    max_extra: int = 0
    timeout: float = 10.0
    max_output: int = 0                   # bytes of output kept; 0 means MAX_OUTPUT


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str = ""
    truncated: bool = False


# Each unit adds its own entries here. Nothing on this list changes the system.
# Escaped names such as systemd-fsck@dev-disk-by-uuid-....service carry a backslash; no shell is used.
# The first character is a letter or digit, so a name can never be read as an option.
UNIT_NAME = r"[A-Za-z0-9][A-Za-z0-9@_.:\\-]{0,199}\.service"
# Only these systemd properties are ever read. Never Environment, ExecStart or any other property:
# a unit file on the Pi may hold a token there (inception.md section 8).
BACKUP_PROPERTIES = "Result,ExecMainStatus,ExecMainExitTimestamp"
SERVICE_PROPERTIES = ("Id,Description,LoadState,ActiveState,SubState,ActiveEnterTimestamp,NRestarts,"
                      "MemoryCurrent,MemoryPeak,User,Restart,Result,ExecMainStatus,ExecMainExitTimestamp,"
                      "FragmentPath,UnitFileState,WorkingDirectory")
# S4: the Host page's packages (D43). Fixed list; dpkg-query prints only the name and version.
HOST_PACKAGES = ("tailscale", "cloudflared", "openssh-server", "samba", "nfs-kernel-server", "xrdp",
                 "postfix", "exim4-daemon-light", "exim4-daemon-heavy", "docker-ce", "docker.io")

ALLOWED: dict[str, Spec] = {
    # S1: failed units (names only)
    "failed-units": Spec(("/usr/bin/systemctl", "list-units", "--state=failed", "--plain", "--no-legend", "--no-pager")),
    # S1: every loaded service, to find *-backup.service units
    "service-units": Spec(("/usr/bin/systemctl", "list-units", "--type=service", "--all", "--plain", "--no-legend", "--no-pager")),
    # S1: result of a backup unit, fixed property list
    "backup-result": Spec(("/usr/bin/systemctl", "show", "--property=" + BACKUP_PROPERTIES), extra=(UNIT_NAME,), max_extra=1),
    # S1: throttling; works only if the service user may open the VideoCore device
    "throttled": Spec(("/usr/bin/vcgencmd", "get_throttled"), timeout=5.0),
    # S2: details of up to 100 units, fixed property list
    "service-show": Spec(("/usr/bin/systemctl", "show", "--property=" + SERVICE_PROPERTIES),
                         extra=(UNIT_NAME,), max_extra=100, timeout=20.0),
    # S2: timers with their next and last run
    "timers": Spec(("/usr/bin/systemctl", "list-timers", "--all", "--plain", "--no-legend", "--no-pager")),
    # S4: versions of the host services' packages (fixed package list, name and version only)
    "packages": Spec(("/usr/bin/dpkg-query", "-W", "-f=${Package}\t${Version}\n") + HOST_PACKAGES),
}

# The ports helper (root, S2) has its own list; the app never runs these.
HELPER_ALLOWED: dict[str, Spec] = {
    "sockets": Spec(("/usr/bin/ss", "-ltunpH")),
    "serve-status": Spec(("/usr/bin/tailscale", "serve", "status", "--json"), timeout=10.0),
    # S5 (D53): established TCP connections with their owning process (no extra arguments).
    "established": Spec(("/usr/bin/ss", "-tnpH", "state", "established"), timeout=10.0),
    # S5b (D55): the start command of cloudflared.service (only a quick tunnel's --url is kept) and its
    # journal since boot (only the last *.trycloudflare.com address is kept).
    "quick-tunnel-cmd": Spec(("/usr/bin/systemctl", "show", "-p", "ExecStart", "--value", "cloudflared.service")),
    "quick-tunnel-log": Spec(("/usr/bin/journalctl", "-u", "cloudflared.service", "-b", "-o", "cat", "--no-pager", "-n", "2000"), timeout=15.0),
    # S4 apps helper (D41): the loaded services, then one property only: the working folder.
    "helper-service-units": Spec(("/usr/bin/systemctl", "list-units", "--type=service", "--all", "--plain", "--no-legend", "--no-pager")),
    "workdirs": Spec(("/usr/bin/systemctl", "show", "--property=Id,WorkingDirectory"), extra=(UNIT_NAME,), max_extra=100, timeout=20.0),
}

# S6 logs helper (D61 to D63): the journal of the last 24 hours, newest first, only the named fields.
# `-o json` adds its own cursor and time fields; nothing else is returned.
# S6b (D71, D72): 20000 lines and 16 MiB per call; the user service of a line from a user manager.
# S6c (D74): USER_UNIT is the unit the user manager reports on in its own lines.
LOG_FIELDS = "PRIORITY,_SYSTEMD_UNIT,_SYSTEMD_USER_UNIT,USER_UNIT,SYSLOG_IDENTIFIER,MESSAGE,_TRANSPORT"
LOG_LINES = 20000
LOG_OUTPUT = 16 * 1024 * 1024
LOG_ARGS = ("--since=-24h", "-o", "json", "--output-fields=" + LOG_FIELDS, "--no-pager", "--reverse", "-n", str(LOG_LINES))
LOGS_ALLOWED: dict[str, Spec] = {
    # every unit, kernel included, at warning and above
    "logs-all": Spec(("/usr/bin/journalctl", "--priority=warning") + LOG_ARGS, timeout=60.0, max_output=LOG_OUTPUT),
    # one of your services at any priority (D63); the only extra argument is --unit=<name>.service
    "logs-unit": Spec(("/usr/bin/journalctl",) + LOG_ARGS, extra=("--unit=" + UNIT_NAME,), max_extra=1,
                      timeout=60.0, max_output=LOG_OUTPUT),
}


def _default_exec(argv: list[str], timeout: float) -> tuple[int, bytes, bytes]:
    p = subprocess.run(argv, shell=False, capture_output=True, timeout=timeout, env=SAFE_ENV, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout, p.stderr


@dataclass
class Runner:
    allowed: dict[str, Spec] = field(default_factory=lambda: ALLOWED)
    exec_fn: Callable[[list[str], float], tuple[int, bytes, bytes]] = _default_exec

    def argv_for(self, name: str, args: Sequence[str] = ()) -> list[str]:
        spec = self.allowed.get(name)
        if spec is None:
            raise CommandNotAllowed("not on the allow-list: %s" % name)
        args = list(args)
        if len(args) > spec.max_extra:
            raise CommandNotAllowed("%s takes at most %d extra arguments" % (name, spec.max_extra))
        for a in args:
            if not isinstance(a, str) or not any(re.fullmatch(p, a) for p in spec.extra):
                raise CommandNotAllowed("argument refused for %s" % name)
        if not spec.argv or not spec.argv[0].startswith("/"):
            raise CommandNotAllowed("allow-list entry %s needs an absolute path" % name)
        return list(spec.argv) + args

    def run(self, name: str, args: Sequence[str] = ()) -> Result:
        argv = self.argv_for(name, args)
        spec = self.allowed[name]
        try:
            rc, out, err = self.exec_fn(argv, spec.timeout)
        except subprocess.TimeoutExpired as exc:
            raise CommandFailed("%s timed out after %ss" % (name, spec.timeout)) from exc
        except OSError as exc:
            raise CommandFailed("%s could not start: %s" % (name, exc.strerror or exc)) from exc
        limit = spec.max_output or MAX_OUTPUT
        truncated = len(out) > limit
        return Result(
            returncode=rc,
            stdout=out[:limit].decode("utf-8", "replace"),
            stderr=err[:4096].decode("utf-8", "replace"),
            truncated=truncated,
        )

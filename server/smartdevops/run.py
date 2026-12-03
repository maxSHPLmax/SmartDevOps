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


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str = ""
    truncated: bool = False


# S0 allow-lists nothing that touches the system. Each later unit adds its own entries here.
ALLOWED: dict[str, Spec] = {}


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
        truncated = len(out) > MAX_OUTPUT
        return Result(
            returncode=rc,
            stdout=out[:MAX_OUTPUT].decode("utf-8", "replace"),
            stderr=err[:4096].decode("utf-8", "replace"),
            truncated=truncated,
        )

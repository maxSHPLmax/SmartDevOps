"""Root-only apps helper (S4, D41): version and last deploy of each service's working folder.

Runs as `smartdevops-apps.service` (root, oneshot), hourly and when the app asks for a refresh.
It lists the loaded services and asks systemd for one property only, `WorkingDirectory`. In each
folder it reads git metadata and nothing else:

* `.git/HEAD` (the branch or the commit), the branch ref (loose file or `packed-refs`),
* the tag names that point at that commit (`refs/tags/*`, `packed-refs`; an annotated loose tag
  object is read only for its `object` line),
* the last line of `.git/logs/HEAD`, of which only the old commit, the new commit and the time are kept:
  never the author, the e-mail or the message,
* else the first line of a `VERSION` file.

Every file is opened without following a symlink, must be a regular file, is read up to a small
limit, and every value is checked against a strict pattern before it is written out, so no other
text can leave a folder.

    python3 -m smartdevops.apps_helper            (writes $SDO_APPS_DIR/apps.json)
"""
from __future__ import annotations

import os
import re
import stat
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path

from .collect_host import parse_show
from .mask import mask_obj
from .ports_helper import write_atomic
from .run import HELPER_ALLOWED, UNIT_NAME, CommandFailed, CommandNotAllowed, Runner
from .store import iso, utcnow

SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
REF = re.compile(r"refs/(heads|tags)/[A-Za-z0-9][A-Za-z0-9._/+-]{0,199}")
VERSION_TEXT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+~:-]{0,63}")
MAX_SMALL = 4096
MAX_PACKED = 1024 * 1024
MAX_TAGS = 2000
BATCH = 100


def read_limited(path: Path, limit: int = MAX_SMALL, tail: bool = False) -> bytes | None:
    """Reads a regular file without following a symlink; None when it is missing or not a plain file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        if tail and st.st_size > limit:
            os.lseek(fd, st.st_size - limit, os.SEEK_SET)
        return os.read(fd, limit)
    except OSError:
        return None
    finally:
        os.close(fd)


def mtime(path: Path) -> str | None:
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return iso(datetime.fromtimestamp(st.st_mtime, timezone.utc))


def git_dir(folder: Path) -> Path | None:
    """`<folder>/.git` as a folder, or the folder a `.git` file points to (a worktree)."""
    g = folder / ".git"
    try:
        st = os.lstat(g)
    except OSError:
        return None
    if stat.S_ISDIR(st.st_mode):
        return g
    if stat.S_ISREG(st.st_mode):
        raw = read_limited(g, 1024) or b""
        m = re.match(rb"gitdir: ([^\r\n]{1,1000})", raw)
        if m:
            target = Path(m.group(1).decode("utf-8", "replace"))
            target = target if target.is_absolute() else folder / target
            try:
                if stat.S_ISDIR(os.lstat(target).st_mode):
                    return target
            except OSError:
                return None
    return None


def common_dir(gd: Path) -> Path:
    """A worktree keeps refs in the main repository, named in `commondir`."""
    raw = read_limited(gd / "commondir", 1024)
    if raw:
        text = raw.decode("utf-8", "replace").strip()
        p = Path(text) if Path(text).is_absolute() else gd / text
        try:
            if stat.S_ISDIR(os.lstat(p).st_mode):
                return p
        except OSError:
            pass
    return gd


def packed_refs(cd: Path) -> dict[str, str]:
    """ref name -> commit. For an annotated tag the peeled line (`^sha`) replaces the tag object."""
    raw = read_limited(cd / "packed-refs", MAX_PACKED) or b""
    refs: dict[str, str] = {}
    last = None
    for line in raw.decode("utf-8", "replace").splitlines():
        if line.startswith("^") and last and SHA.fullmatch(line[1:].strip()):
            refs[last] = line[1:].strip()
            continue
        parts = line.split(" ", 1)
        if len(parts) == 2 and SHA.fullmatch(parts[0]) and REF.fullmatch(parts[1].strip()):
            last = parts[1].strip()
            refs[last] = parts[0]
        else:
            last = None
    return refs


def loose_ref(cd: Path, ref: str) -> str | None:
    raw = read_limited(cd / ref, 256)
    text = raw.decode("ascii", "replace").strip() if raw else ""
    return text if SHA.fullmatch(text) else None


def peel(cd: Path, sha: str) -> str:
    """An annotated tag stored as a loose object points at its commit in its `object` line; only that line
    is kept. Packed objects are not unpacked: the tag is then compared as it is."""
    raw = read_limited(cd / "objects" / sha[:2] / sha[2:], 64 * 1024)
    if not raw:
        return sha
    try:
        data = zlib.decompressobj().decompress(raw, 256)
    except zlib.error:
        return sha
    m = re.match(rb"tag \d+\x00object ([0-9a-f]{40,64})\n", data)
    return m.group(1).decode() if m and SHA.fullmatch(m.group(1).decode()) else sha


def tags_at(cd: Path, commit: str, packed: dict[str, str]) -> list[str]:
    found = {r[len("refs/tags/"):] for r, s in packed.items() if r.startswith("refs/tags/") and s == commit}
    base = cd / "refs" / "tags"
    count = 0
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        for f in filenames:
            count += 1
            if count > MAX_TAGS:
                break
            p = Path(dirpath) / f
            name = p.relative_to(base).as_posix()
            if not REF.fullmatch("refs/tags/" + name):
                continue
            sha = loose_ref(cd, "refs/tags/" + name)
            if sha and (sha == commit or peel(cd, sha) == commit):
                found.add(name)
    return sorted(found, key=natural)


def natural(s: str) -> list:
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def last_reflog(gd: Path) -> dict | None:
    """The last line of logs/HEAD: `old new Name <mail> 1764750000 +0100<TAB>message`. Only old, new and the
    time are kept; the name, the e-mail and the message are dropped here."""
    raw = read_limited(gd / "logs" / "HEAD", MAX_SMALL, tail=True)
    if not raw:
        return None
    lines = [ln for ln in raw.decode("utf-8", "replace").splitlines() if ln.strip()]
    if not lines:
        return None
    head = lines[-1].split("\t", 1)[0].split()
    if len(head) < 4 or not SHA.fullmatch(head[0]) or not SHA.fullmatch(head[1]):
        return None
    try:
        at = datetime.fromtimestamp(int(head[-2]), timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None
    return {"old": head[0], "new": head[1], "at": iso(at)}


def git_info(folder: Path) -> dict | None:
    gd = git_dir(folder)
    if gd is None:
        return None
    cd = common_dir(gd)
    raw = read_limited(gd / "HEAD", 512)
    text = raw.decode("utf-8", "replace").strip() if raw else ""
    branch, commit = None, None
    if text.startswith("ref: "):
        ref = text[5:].strip()
        if REF.fullmatch(ref) and ref.startswith("refs/heads/"):
            branch = ref[len("refs/heads/"):]
            packed = packed_refs(cd)
            commit = loose_ref(cd, ref) or packed.get(ref)
        else:
            packed = {}
    elif SHA.fullmatch(text):
        commit = text
        packed = packed_refs(cd)
    else:
        return {"error": "HEAD not readable"}
    out = {"commit": commit, "branch": branch, "tags": [], "last": last_reflog(gd)}
    if commit:
        out["tags"] = tags_at(cd, commit, packed)[-5:]
    return out


def version_file(folder: Path) -> dict | None:
    p = folder / "VERSION"
    raw = read_limited(p, 256)
    if raw is None:
        return None
    first = (raw.decode("utf-8", "replace").splitlines() or [""])[0].strip()
    return {"text": first if VERSION_TEXT.fullmatch(first) else None, "mtime": mtime(p)}


def folder_info(workdir: str) -> dict:
    folder = Path(workdir)
    try:
        st = os.lstat(folder)
    except OSError:
        return {"error": "folder missing"}
    if not stat.S_ISDIR(st.st_mode):
        return {"error": "not a folder"}
    out = {"git": git_info(folder), "version_file": version_file(folder)}
    return out


def clean_workdir(value: str) -> str | None:
    """`WorkingDirectory=` may start with `-` (ignore if missing) or be `~`; only an absolute folder is read."""
    v = (value or "").lstrip("-!").strip()
    if not os.path.isabs(v) or v in ("/", os.sep) or "\n" in v or len(v) > 400:
        return None
    return os.path.normpath(v)


def list_services(runner: Runner) -> list[str]:
    res = runner.run("helper-service-units")
    names = []
    for line in res.stdout.splitlines():
        parts = line.lstrip("●* ").split(None, 4)
        if len(parts) >= 2 and parts[0].endswith(".service") and parts[1] == "loaded" and re.fullmatch(UNIT_NAME, parts[0]):
            names.append(parts[0])
    return sorted(set(names))


def workdirs(runner: Runner, units: list[str]) -> dict[str, str]:
    out = {}
    for i in range(0, len(units), BATCH):
        res = runner.run("workdirs", units[i:i + BATCH])
        block: list[str] = []
        for line in res.stdout.splitlines() + [""]:
            if line.strip():
                block.append(line)
                continue
            if block:
                p = parse_show("\n".join(block))
                wd = clean_workdir(p.get("WorkingDirectory", ""))
                if p.get("Id") and wd:
                    out[p["Id"]] = wd
                block = []
    return out


def collect(runner: Runner, folder_fn=folder_info) -> dict:
    result = {"written_at": iso(utcnow()), "units": None, "errors": []}
    try:
        wd = workdirs(runner, list_services(runner))
    except (CommandFailed, CommandNotAllowed) as exc:
        result["errors"].append(str(exc))
        return mask_obj(result)
    cache: dict[str, dict] = {}
    units = []
    for unit, folder in sorted(wd.items()):
        if folder not in cache:
            cache[folder] = folder_fn(folder)
        units.append({"unit": unit, "workdir": folder, **cache[folder]})
    result["units"] = units
    return mask_obj(result)


def main() -> int:
    out_dir = Path(os.environ.get("SDO_APPS_DIR", "/var/lib/smartdevops-apps"))
    data = collect(Runner(HELPER_ALLOWED))
    write_atomic(out_dir / "apps.json", data)
    units = data["units"] or []
    print("apps.json: %d services with a working folder, %d with git%s" % (
        len(units), sum(1 for u in units if u.get("git")),
        (", errors: " + "; ".join(data["errors"])) if data["errors"] else ""))
    return 0 if data["units"] is not None else 1


if __name__ == "__main__":
    sys.exit(main())

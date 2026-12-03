"""Root-only ports helper (S2, D24): which program and unit holds each listening socket.

Runs as `smartdevops-ports.service` (root, oneshot), hourly and when the app asks for a refresh.
It writes one JSON file that the app may read. It reads, per socket owner, only the process
name (`/proc/<pid>/comm`) and the owning unit (`/proc/<pid>/cgroup`): never the command line
or the environment of a process, which may hold secrets. Crontabs are counted, never read out.

    python3 -m smartdevops.ports_helper            (writes $SDO_PORTS_DIR/ports.json)
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from .mask import mask_obj
from .run import HELPER_ALLOWED, CommandFailed, CommandNotAllowed, Runner
from .store import iso, utcnow

USERS = re.compile(r'\("([^"]{1,64})",pid=(\d+),fd=\d+\)')
TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


def split_address(local: str) -> tuple[str, str, int]:
    """'[fd7a::1]%tailscale0:443' -> ('fd7a::1', 'tailscale0', 443)."""
    host, _, port = local.rpartition(":")
    iface = ""
    if "%" in host:
        host, iface = host.split("%", 1)
    host = host.strip("[]")
    return host, iface, int(port)


def scope(host: str, iface: str = "") -> str:
    """localhost | tailnet | all | lan"""
    if iface == "tailscale0":
        return "tailnet"
    if host in ("*", "0.0.0.0", "::", ""):
        return "all"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "lan"
    if ip.is_loopback:
        return "localhost"
    if (ip.version == 4 and ip in TAILNET_V4) or (ip.version == 6 and ip in TAILNET_V6):
        return "tailnet"
    return "lan"


def unit_of(pid: int, proc: Path) -> str | None:
    try:
        text = (proc / str(pid) / "cgroup").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        path = line.rsplit(":", 1)[-1]
        names = [p for p in path.split("/") if p.endswith(".service") or p.endswith(".scope")]
        if names:
            return names[-1]
    return None


def comm_of(pid: int, proc: Path) -> str | None:
    try:
        return (proc / str(pid) / "comm").read_text(encoding="utf-8", errors="replace").strip()[:64]
    except OSError:
        return None


def parse_sockets(out: str, proc: Path) -> list[dict]:
    rows = []
    seen = set()
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0] not in ("tcp", "udp"):
            continue
        try:
            host, iface, port = split_address(parts[4])
        except ValueError:
            continue
        owners = USERS.findall(line)
        pid = int(owners[0][1]) if owners else None
        key = (parts[0], host, iface, port)
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "proto": parts[0],
            "address": host,
            "iface": iface or None,
            "port": port,
            "scope": scope(host, iface),
            "process": (comm_of(pid, proc) or owners[0][0]) if pid else None,
            "unit": unit_of(pid, proc) if pid else None,
        })
    return sorted(rows, key=lambda r: (r["port"], r["proto"], r["address"]))


def parse_serve(text: str) -> list[dict]:
    """`tailscale serve status --json` -> [{https_port, path, target_port, target, funnel}]. Host names are dropped."""
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return []
    funnel = data.get("AllowFunnel") or {}
    out = []
    for hostport, web in (data.get("Web") or {}).items():
        try:
            https_port = int(hostport.rsplit(":", 1)[1])
        except (IndexError, ValueError):
            continue
        for path, handler in ((web or {}).get("Handlers") or {}).items():
            target = (handler or {}).get("Proxy") or ""
            m = re.search(r":(\d+)(/|$)", target)
            out.append({
                "https_port": https_port,
                "path": path,
                "target": target,
                "target_port": int(m.group(1)) if m else None,
                "funnel": bool(funnel.get(hostport)),
            })
    return sorted(out, key=lambda e: (e["https_port"], e["path"]))


def cron_counts(spool: Path) -> dict:
    counts = {}
    try:
        files = sorted(p for p in spool.iterdir() if p.is_file())
    except OSError:
        return counts
    for p in files:
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        counts[p.name] = sum(1 for ln in lines if ln.strip() and not ln.lstrip().startswith("#"))
    return counts


def collect(runner: Runner, proc: Path = Path("/proc"), spool: Path = Path("/var/spool/cron/crontabs")) -> dict:
    result = {"written_at": iso(utcnow()), "sockets": None, "serve": None, "cron": cron_counts(spool), "errors": []}
    for name in ("sockets", "serve-status"):
        try:
            res = runner.run(name)
        except (CommandFailed, CommandNotAllowed) as exc:
            result["errors"].append(str(exc))
            continue
        if res.returncode != 0:
            result["errors"].append("%s exited %d" % (name, res.returncode))
            continue
        if name == "sockets":
            result["sockets"] = parse_sockets(res.stdout, proc)
        else:
            result["serve"] = parse_serve(res.stdout)
    return mask_obj(result)


def write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".ports-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main() -> int:
    out_dir = Path(os.environ.get("SDO_PORTS_DIR", "/var/lib/smartdevops-ports"))
    data = collect(Runner(HELPER_ALLOWED))
    write_atomic(out_dir / "ports.json", data)
    print("ports.json: %d sockets, %d serve entries, %d crontabs%s" % (
        len(data["sockets"] or []), len(data["serve"] or []), len(data["cron"]),
        (", errors: " + "; ".join(data["errors"])) if data["errors"] else ""))
    return 0 if data["sockets"] is not None else 1


if __name__ == "__main__":
    sys.exit(main())

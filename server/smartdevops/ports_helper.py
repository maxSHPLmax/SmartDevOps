"""Root-only ports helper (S2, D24; extended in S5): which program and unit holds each socket.

Runs as `smartdevops-ports.service` (root, oneshot), hourly and when the app asks for a refresh.
It writes one JSON file that the app may read. It reads, per socket owner, only the process
name (`/proc/<pid>/comm`) and the owning unit (`/proc/<pid>/cgroup`): never the command line
or the environment of a process, which may hold secrets. Crontabs are counted, never read out.

S5 (D47, D48, D53) adds: established TCP connections, the Cloudflare routes the owner declares in
`/etc/smartdevops/network.conf` (root, 0600), and the addresses of the outside services declared with
`uses` lines in `/etc/smartdevops/apps.conf`. Those declared host names are the only names ever looked up.

S5b (D55) adds a Cloudflare quick tunnel found on its own: from the start command of `cloudflared.service`
only the `--url` value of a quick tunnel is kept (every other argument, such as a named tunnel's token, is
dropped in memory), and from its journal only the last `*.trycloudflare.com` address.

    python3 -m smartdevops.ports_helper            (writes $SDO_PORTS_DIR/ports.json)
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable

from .mask import mask_obj
from .run import HELPER_ALLOWED, CommandFailed, CommandNotAllowed, Runner
from .store import iso, utcnow

USERS = re.compile(r'\("([^"]{1,64})",pid=(\d+),fd=\d+\)')
TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
# D53: what counts as the LAN for a connection's far end. Everything else that is not loopback or tailnet is internet.
LAN_NETS = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fe80::/10", "fc00::/7"))
NETWORK_CONF = Path("/etc/smartdevops/network.conf")
APPS_CONF = Path("/etc/smartdevops/apps.conf")
MAX_LOOKUPS = 50
LOOKUP_SECONDS = 2.0
MAX_CONNECTIONS = 2000

HOST_RE = r"(?:\*\.)?[A-Za-z0-9](?:[A-Za-z0-9-]{0,62})(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}))*"
APP_RE = r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
# `route <hostname>[/path] <service>` (D48)
ROUTE_LINE = re.compile(r"route\s+(%s)(/[^\s]{0,200})?\s+(\S{1,300})" % HOST_RE)
# `uses <app> <name ...> <host>[:<port>]` (D47); the name may hold spaces, the host is the last word.
USES_LINE = re.compile(r"uses\s+(%s)\s+(.{1,64}?)\s+(%s|\[[0-9A-Fa-f:.]{2,45}\]|[0-9.]{7,15})(?::(\d{1,5}))?" % (APP_RE, HOST_RE))
SERVICE_RE = re.compile(r"([a-z][a-z0-9+._-]{0,19})://(\[[0-9A-Fa-f:.]+\]|[^/:\s@]+)(?::(\d{1,5}))?(/\S*)?")
DEFAULT_PORTS = {"http": 80, "https": 443, "ssh": 22, "rdp": 3389, "smb": 445, "ws": 80, "wss": 443}
LOCAL_NAMES = ("localhost", "127.0.0.1", "::1", "0.0.0.0", "::")
QUICK_ADDRESS = re.compile(r"https://[a-z0-9-]{1,63}(?:\.[a-z0-9-]{1,63})*\.trycloudflare\.com(?![a-z0-9-]|\.[a-z0-9])")
NAMED_TUNNEL_ARGS = ("run", "--token", "--config", "--cred-file", "--credentials-file")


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


def peer_scope(host: str) -> str:
    """Far end of a connection (D53): localhost | tailnet | lan | internet."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "internet"
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return "localhost"
    if (ip.version == 4 and ip in TAILNET_V4) or (ip.version == 6 and ip in TAILNET_V6):
        return "tailnet"
    if any(ip.version == n.version and ip in n for n in LAN_NETS):
        return "lan"
    return "internet"


def plain_ip(host: str) -> str:
    """`::ffff:127.0.0.1` -> `127.0.0.1`; other addresses unchanged."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    return str(ip.ipv4_mapped) if ip.version == 6 and ip.ipv4_mapped else str(ip)


def parse_connections(out: str, proc: Path) -> list[dict]:
    """`ss -tnpH state established`: Recv-Q Send-Q Local:Port Peer:Port [users:(...)] (no state column)."""
    rows = []
    cache: dict[int, tuple] = {}
    for line in out.splitlines():
        parts = [p for p in line.split() if not p.startswith("users:")]
        addrs = [p for p in parts if ":" in p]
        if len(addrs) < 2:
            continue
        try:
            lhost, _li, lport = split_address(addrs[0])
            phost, _pi, pport = split_address(addrs[1])
        except ValueError:
            continue
        owners = USERS.findall(line)
        pid = int(owners[0][1]) if owners else None
        if pid is not None and pid not in cache:
            cache[pid] = (unit_of(pid, proc), comm_of(pid, proc) or owners[0][0])
        unit, process = cache.get(pid, (None, None))
        rows.append({"local": plain_ip(lhost), "lport": lport, "peer": plain_ip(phost), "pport": pport,
                     "scope": peer_scope(phost), "unit": unit, "process": process})
        if len(rows) >= MAX_CONNECTIONS:
            break
    return rows


def _conf_lines(text: str):
    for n, raw in enumerate((text or "").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if line:
            yield n, line


def parse_service(service: str) -> dict:
    """A route's service as the Cloudflare dashboard shows it -> {"scheme", "host", "port"} (host None if none)."""
    m = SERVICE_RE.fullmatch(service)
    if not m:
        return {"scheme": service.split(":", 1)[0][:20], "host": None, "port": None}
    scheme = m.group(1).lower()
    port = int(m.group(3)) if m.group(3) else DEFAULT_PORTS.get(scheme)
    return {"scheme": scheme, "host": m.group(2).strip("[]").lower(), "port": port if port and 0 < port < 65536 else None}


def parse_routes(text: str) -> tuple[list[dict], list[str]]:
    """network.conf (D48): `route <hostname>[/path] <service>`, `#` starts a comment."""
    routes, errors = [], []
    for n, line in _conf_lines(text):
        m = ROUTE_LINE.fullmatch(line)
        if not m:
            errors.append("network.conf line %d not understood" % n)
            continue
        svc = parse_service(m.group(3))
        routes.append({"hostname": m.group(1).lower(), "path": m.group(2) or "", "service": m.group(3), **svc, "line": n})
    return routes, errors


def parse_uses(text: str) -> list[dict]:
    """`uses` lines of apps.conf (D47). Other lines belong to the apps collector, which reports bad ones."""
    out = []
    for n, line in _conf_lines(text):
        if not line.startswith("uses"):
            continue
        m = USES_LINE.fullmatch(line)
        if not m:
            continue
        port = int(m.group(4)) if m.group(4) else None
        if port is not None and not 0 < port < 65536:
            continue
        out.append({"app": m.group(1), "name": m.group(2).strip(), "host": m.group(3).strip("[]").lower(),
                    "port": port, "line": n})
    return out


def _exec_argvs(text: str) -> list[list[str]]:
    """`systemctl show -p ExecStart --value` -> the argument list of each start command.
    Lines look like `{ path=... ; argv[]=/usr/bin/cloudflared tunnel --url ... ; ignore_errors=no ; ... }`;
    a plain command line is accepted too."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if "argv[]=" in line:
            line = line.split("argv[]=", 1)[1].split(" ; ", 1)[0]
        out.append(line.strip("{} ").split())
    return out


def parse_quick_tunnel(text: str) -> dict | None:
    """A quick tunnel's local target from the start command of cloudflared.service (D55), or None.
    Only the --url value is kept, and only when it points to this Pi; every other argument is dropped."""
    for argv in _exec_argvs(text):
        if not argv or os.path.basename(argv[0]) != "cloudflared" or "tunnel" not in argv:
            continue
        if any(a in NAMED_TUNNEL_ARGS or a.split("=", 1)[0] in NAMED_TUNNEL_ARGS for a in argv[1:]):
            continue
        url = None
        for i, a in enumerate(argv):
            if a == "--url" and i + 1 < len(argv):
                url = argv[i + 1]
            elif a.startswith("--url="):
                url = a[len("--url="):]
        if not url:
            continue
        svc = parse_service(url)
        if svc["host"] not in LOCAL_NAMES or not svc["port"]:
            continue
        return {"scheme": svc["scheme"], "port": svc["port"], "service": "%s://%s:%d" % (svc["scheme"], svc["host"], svc["port"])}
    return None


def quick_address(text: str) -> str | None:
    """The last *.trycloudflare.com address in the journal text; nothing else of the journal is kept."""
    found = QUICK_ADDRESS.findall((text or "").lower())
    found = [a for a in found if len(a) <= 261]
    return found[-1] if found else None


def read_quick_tunnel(runner: Runner) -> dict | None:
    """None when cloudflared.service runs no quick tunnel; {"ok": False, ...} when its command could not be read."""
    try:
        res = runner.run("quick-tunnel-cmd")
    except (CommandFailed, CommandNotAllowed) as exc:
        return {"ok": False, "error": str(exc)}
    if res.returncode != 0:
        return {"ok": False, "error": "quick-tunnel-cmd exited %d" % res.returncode}
    qt = parse_quick_tunnel(res.stdout)
    if qt is None:
        return None
    qt.update(ok=True, address=None, address_ok=True)
    try:
        log_res = runner.run("quick-tunnel-log")
        if log_res.returncode != 0:
            qt["address_ok"] = False
        else:
            qt["address"] = quick_address(log_res.stdout)
    except (CommandFailed, CommandNotAllowed):
        qt["address_ok"] = False
    return qt


def is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def system_lookup(host: str) -> list[str]:
    return sorted({plain_ip(ai[4][0]) for ai in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})


def lookup(host: str, resolve: Callable[[str], list[str]], seconds: float = LOOKUP_SECONDS) -> list[str]:
    """One name lookup within `seconds`; raises OSError on failure or time-out."""
    box: dict = {}

    def work():
        try:
            box["ok"] = resolve(host)
        except Exception as exc:        # noqa: BLE001 (any resolver error is just "not found")
            box["err"] = exc

    t = threading.Thread(target=work, name="lookup", daemon=True)
    t.start()
    t.join(seconds)
    if "ok" in box:
        return list(box["ok"])
    raise OSError("timed out" if t.is_alive() else str(box.get("err") or "not found"))


def resolve_uses(uses: list[dict], resolve: Callable[[str], list[str]]) -> tuple[list[dict], list[str]]:
    """Addresses of each declared outside service: an IP as it is, a name looked up once (at most MAX_LOOKUPS)."""
    errors = []
    done: dict[str, list[str] | str] = {}
    for u in uses:
        host = u["host"]
        if is_ip(host):
            u["addresses"] = [plain_ip(host)]
            continue
        if host not in done:
            if len(done) >= MAX_LOOKUPS:
                done[host] = "too many names (limit %d)" % MAX_LOOKUPS
            else:
                try:
                    done[host] = lookup(host, resolve)
                except OSError as exc:
                    done[host] = "lookup failed: %s" % (exc.strerror or exc)
        res = done[host]
        if isinstance(res, str):
            u["addresses"] = []
            u["error"] = res
            if res not in errors:
                errors.append("%s: %s" % (host, res))
        else:
            u["addresses"] = res
    return uses, errors


def read_conf(path: Path) -> tuple[str | None, str | None]:
    """(text, error); a missing file is (None, None)."""
    try:
        return path.read_text(encoding="utf-8"), None
    except FileNotFoundError:
        return None, None
    except OSError as exc:
        return None, "%s not readable: %s" % (path.name, exc.strerror or exc)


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


def collect(runner: Runner, proc: Path = Path("/proc"), spool: Path = Path("/var/spool/cron/crontabs"),
            network_conf: Path = NETWORK_CONF, apps_conf: Path = APPS_CONF,
            resolve: Callable[[str], list[str]] = system_lookup) -> dict:
    result = {"written_at": iso(utcnow()), "sockets": None, "serve": None, "connections": None,
              "routes": {"declared": False, "items": [], "errors": [], "ok": True},
              "uses": {"items": [], "errors": [], "ok": True}, "quick_tunnel": None,
              "cron": cron_counts(spool), "errors": []}
    text, err = read_conf(network_conf)
    if err:
        result["routes"].update(ok=False, errors=[err])
    elif text is not None:
        items, errors = parse_routes(text)
        result["routes"].update(declared=True, items=items, errors=errors)
    text, err = read_conf(apps_conf)
    if err:
        result["uses"].update(ok=False, errors=[err])
    elif text is not None:
        items, errors = resolve_uses(parse_uses(text), resolve)
        result["uses"].update(items=items, errors=errors)
    for name in ("sockets", "serve-status", "established"):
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
        elif name == "established":
            result["connections"] = parse_connections(res.stdout, proc)
        else:
            result["serve"] = parse_serve(res.stdout)
    result["quick_tunnel"] = read_quick_tunnel(runner)
    if result["quick_tunnel"] and not result["quick_tunnel"]["ok"]:
        result["errors"].append(result["quick_tunnel"]["error"])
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
    data = collect(Runner(HELPER_ALLOWED),
                   network_conf=Path(os.environ.get("SDO_NETWORK_CONF", "") or NETWORK_CONF),
                   apps_conf=Path(os.environ.get("SDO_APPS_CONF", "") or APPS_CONF))
    write_atomic(out_dir / "ports.json", data)
    qt = data.get("quick_tunnel")
    # The quick tunnel's address is never logged, only the port behind it.
    print("ports.json: %d sockets, %d serve entries, %d connections, %d routes, %s, %d outside services, %d crontabs%s" % (
        len(data["sockets"] or []), len(data["serve"] or []), len(data["connections"] or []),
        len(data["routes"]["items"]), "quick tunnel to port %s" % qt["port"] if qt and qt.get("ok") else "no quick tunnel",
        len(data["uses"]["items"]), len(data["cron"]),
        (", errors: " + "; ".join(data["errors"])) if data["errors"] else ""))
    return 0 if data["sockets"] is not None else 1


if __name__ == "__main__":
    sys.exit(main())

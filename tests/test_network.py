"""S5: Network (D46 to D53): ports helper extensions, entry points, answers, new and gone, connections,
outside services, overview, Apps and Host additions, /api/network. Synthetic data only; no test touches
the real system or the network."""
import support  # noqa: F401
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from smartdevops import collect_apps as ca
from smartdevops import collect_network as cn
from smartdevops import config, mask, ports_helper as ph, run
from smartdevops.store import Store, iso

NOW = datetime(2026, 12, 3, 12, 0, 0, tzinfo=timezone.utc)

LISTEN = (
    'tcp LISTEN 0 4096 127.0.0.1:7101 0.0.0.0:* users:(("app-one",pid=1201,fd=7))\n'
    'tcp LISTEN 0 4096 127.0.0.1:7301 0.0.0.0:* users:(("app-three",pid=1401,fd=7))\n'
    'tcp LISTEN 0 4096 0.0.0.0:7201 0.0.0.0:* users:(("app-two",pid=1501,fd=7))\n'
    'tcp LISTEN 0 4096 [::]:7201 [::]:* users:(("app-two",pid=1501,fd=8))\n'
    'tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1601,fd=3))\n'
    'tcp LISTEN 0 128 [::]:22 [::]:* users:(("sshd",pid=1601,fd=4))\n'
    'tcp LISTEN 0 128 0.0.0.0:7401 0.0.0.0:* users:(("app-four",pid=1701,fd=3))\n'
    'tcp LISTEN 0 128 127.0.0.1:7999 0.0.0.0:* users:(("misc",pid=1801,fd=3))\n'
)

# `ss -tnpH state established` prints no state column: Recv-Q Send-Q Local Peer Process
ESTAB = (
    # funnel: tailscaled -> app-one on loopback (both ends)
    '0 0 127.0.0.1:7101 127.0.0.1:50001 users:(("app-one",pid=1201,fd=9))\n'
    '0 0 127.0.0.1:50001 127.0.0.1:7101 users:(("tailscaled",pid=1101,fd=20))\n'
    # tunnel: cloudflared -> app-three
    '0 0 [::ffff:127.0.0.1]:7301 [::ffff:127.0.0.1]:50002 users:(("app-three",pid=1401,fd=9))\n'
    '0 0 127.0.0.1:50002 127.0.0.1:7301 users:(("cloudflared",pid=1901,fd=5))\n'
    # app-one out to the internet (twice to one peer, once to another) and to the LAN
    '0 0 192.168.1.5:40001 203.0.113.24:443 users:(("app-one",pid=1201,fd=10))\n'
    '0 0 192.168.1.5:40002 203.0.113.24:443 users:(("app-one",pid=1201,fd=11))\n'
    '0 0 192.168.1.5:40003 198.51.100.7:443 users:(("app-one",pid=1201,fd=12))\n'
    '0 0 192.168.1.5:40004 192.168.1.20:1883 users:(("app-one",pid=1201,fd=13))\n'
    # ssh from the tailnet and from the LAN
    '0 0 100.64.0.7:22 100.64.0.9:51000 users:(("sshd",pid=1601,fd=6))\n'
    '0 0 192.168.1.5:22 192.168.1.10:51001 users:(("sshd",pid=1601,fd=7))\n'
    # tailscaled and cloudflared to the internet
    '0 0 192.168.1.5:41641 198.51.100.50:41641 users:(("tailscaled",pid=1101,fd=21))\n'
    '0 0 192.168.1.5:40100 198.51.100.60:7844 users:(("cloudflared",pid=1901,fd=6))\n'
    # no known owner
    '0 0 192.168.1.5:40200 198.51.100.70:443\n'
)

SERVE = json.dumps({
    "Web": {
        "pi-test.example.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:7101"}}},
        "pi-test.example.ts.net:8445": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:7201"}}},
    },
    "AllowFunnel": {"pi-test.example.ts.net:443": True},
})

NETWORK_CONF = (
    "# Cloudflare routes (synthetic)\n"
    "route grades.example.org http://localhost:7301\n"
    "route hooks.example.org/api http://127.0.0.1:7999\n"
    "route nas.example.org ssh://192.168.1.30:22\n"
    "route old.example.org http_status:404\n"
    "route this is not a route\n"
)

APPS_CONF = (
    "health app-one /status\n"
    "uses app-one Payment API api.pay.example.com:443\n"
    "uses app-one Mail relay smtp.example.net:587\n"
    "uses app-one Broker 192.168.1.20:1883\n"
    "uses app-two Weather feed weather.example.org\n"
)

UNITS = {1201: "app-one.service", 1401: "app-three.service", 1501: "app-two.service", 1601: "ssh.service",
         1701: "app-four.service", 1801: "misc.service", 1101: "tailscaled.service", 1901: "cloudflared.service"}


def make_proc(root: Path) -> Path:
    proc = root / "proc"
    for pid, unit in UNITS.items():
        d = proc / str(pid)
        d.mkdir(parents=True)
        (d / "cgroup").write_text("0::/system.slice/%s\n" % unit, encoding="utf-8")
        (d / "comm").write_text(unit.split(".")[0] + "\n", encoding="utf-8")
    return proc


def fake_exec(argv, timeout):
    if argv[:2] == ["/usr/bin/ss", "-ltunpH"]:
        return 0, LISTEN.encode(), b""
    if argv[:2] == ["/usr/bin/ss", "-tnpH"]:
        return 0, ESTAB.encode(), b""
    if argv[0] == "/usr/bin/tailscale":
        return 0, SERVE.encode(), b""
    if argv[:2] == ["/usr/bin/systemctl", "show"]:
        return 0, b"{ path=/usr/bin/cloudflared ; argv[]=/usr/bin/cloudflared tunnel run ; ignore_errors=no }\n", b""
    raise AssertionError(argv)


RESOLVED = {"api.pay.example.com": ["203.0.113.24"], "smtp.example.net": ["198.51.100.99"]}


def resolver(host):
    if host in RESOLVED:
        return RESOLVED[host]
    raise OSError("not found")


def helper_data(tmp: Path, network_conf=NETWORK_CONF, apps_conf=APPS_CONF, exec_fn=fake_exec, resolve=resolver):
    nc, ac = tmp / "network.conf", tmp / "apps.conf"
    for path, text in ((nc, network_conf), (ac, apps_conf)):
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(text, encoding="utf-8")
    proc = tmp / "proc" if (tmp / "proc").exists() else make_proc(tmp)
    spool = tmp / "spool"
    spool.mkdir(exist_ok=True)
    return ph.collect(run.Runner(run.HELPER_ALLOWED, exec_fn), proc=proc, spool=spool,
                      network_conf=nc, apps_conf=ac, resolve=resolve)


def svc(unit, port, scope="localhost"):
    return {"unit": unit, "active": "active", "listens": [{"proto": "tcp", "address": "127.0.0.1", "port": port, "scope": scope}]}


APPS_SNAPSHOT = {"apps": [
    {"name": "app-one", "services": [svc("app-one.service", 7101)], "timers": [{"timer": "app-one-sync.timer"}],
     "health": {"path": "/status", "status": 200, "ms": 18, "level": "ok", "at": iso(NOW)}},
    {"name": "app-two", "services": [svc("app-two.service", 7201, "all")], "timers": [], "health": None},
    {"name": "app-three", "services": [svc("app-three.service", 7301)], "timers": [],
     "health": {"path": "/api/health", "status": 200, "ms": 1400, "level": "warn", "at": iso(NOW)}},
    {"name": "app-four", "services": [svc("app-four.service", 7401, "all")], "timers": [], "health": None},
], "deploys": []}
for _a in APPS_SNAPSHOT["apps"]:
    _a.update(reached=[], version={"text": None}, databases=[], health_off=False, workdir=None)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_allow_list_entry_has_no_extra_arguments(self):
        spec = run.HELPER_ALLOWED["established"]
        self.assertEqual(spec.argv, ("/usr/bin/ss", "-tnpH", "state", "established"))
        self.assertEqual(spec.max_extra, 0)
        self.assertNotIn("established", run.ALLOWED)
        with self.assertRaises(run.CommandNotAllowed):
            run.Runner(run.HELPER_ALLOWED, fake_exec).run("established", ["dst", "1.2.3.4"])

    def test_connections_with_unit_scope_and_mapped_addresses(self):
        data = helper_data(self.tmp.path)
        conns = data["connections"]
        self.assertEqual(len(conns), 13)
        mapped = next(c for c in conns if c["lport"] == 7301)
        self.assertEqual((mapped["local"], mapped["peer"], mapped["scope"], mapped["unit"]),
                         ("127.0.0.1", "127.0.0.1", "localhost", "app-three.service"))
        scopes = {(c["peer"], c["pport"]): c["scope"] for c in conns}
        self.assertEqual(scopes[("203.0.113.24", 443)], "internet")
        self.assertEqual(scopes[("192.168.1.20", 1883)], "lan")
        self.assertEqual(scopes[("100.64.0.9", 51000)], "tailnet")
        orphan = next(c for c in conns if c["peer"] == "198.51.100.70")
        self.assertIsNone(orphan["unit"])

    def test_peer_scopes(self):
        cases = {"127.0.0.1": "localhost", "::1": "localhost", "::ffff:127.0.0.1": "localhost", "100.100.1.1": "tailnet",
                 "fd7a:115c:a1e0::1": "tailnet", "10.1.2.3": "lan", "172.20.0.1": "lan", "192.168.0.9": "lan",
                 "169.254.1.1": "lan", "fe80::1": "lan", "fd00::1": "lan", "203.0.113.5": "internet",
                 "2001:db8::1": "internet", "not-an-ip": "internet"}
        for addr, want in cases.items():
            self.assertEqual(ph.peer_scope(addr), want, addr)

    def test_routes_parsed_and_bad_line_reported(self):
        data = helper_data(self.tmp.path)
        r = data["routes"]
        self.assertTrue(r["declared"])
        self.assertEqual(r["errors"], ["network.conf line 6 not understood"])
        by = {x["hostname"] + x["path"]: x for x in r["items"]}
        self.assertEqual((by["grades.example.org"]["host"], by["grades.example.org"]["port"]), ("localhost", 7301))
        self.assertEqual(by["hooks.example.org/api"]["port"], 7999)
        self.assertEqual((by["nas.example.org"]["scheme"], by["nas.example.org"]["port"]), ("ssh", 22))
        self.assertIsNone(by["old.example.org"]["host"])

    def test_missing_conf_files(self):
        data = helper_data(self.tmp.path, network_conf=None, apps_conf=None)
        self.assertFalse(data["routes"]["declared"])
        self.assertTrue(data["routes"]["ok"])
        self.assertEqual(data["uses"]["items"], [])
        self.assertIsNotNone(data["connections"])

    def test_uses_resolved_once_ip_not_looked_up_failure_listed(self):
        asked = []

        def counting(host):
            asked.append(host)
            return resolver(host)

        data = helper_data(self.tmp.path, apps_conf=APPS_CONF + "uses app-two Payment again api.pay.example.com\n", resolve=counting)
        items = {(u["app"], u["name"]): u for u in data["uses"]["items"]}
        self.assertEqual(items[("app-one", "Payment API")]["addresses"], ["203.0.113.24"])
        self.assertEqual(items[("app-one", "Payment API")]["port"], 443)
        self.assertEqual(items[("app-one", "Broker")]["addresses"], ["192.168.1.20"])
        self.assertIn("lookup failed", items[("app-two", "Weather feed")]["error"])
        self.assertEqual(sorted(asked), ["api.pay.example.com", "smtp.example.net", "weather.example.org"])  # each name once, never the IP
        self.assertEqual(len(data["uses"]["errors"]), 1)

    def test_lookup_time_limit(self):
        import threading
        stop = threading.Event()
        with self.assertRaises(OSError):
            ph.lookup("slow.example.org", lambda h: stop.wait(5) or [], seconds=0.05)
        stop.set()

    def test_lookup_limit(self):
        uses = [{"host": "h%d.example.org" % i} for i in range(ph.MAX_LOOKUPS + 3)]
        out, errors = ph.resolve_uses(uses, lambda h: ["192.0.2.1"])
        self.assertEqual(sum(1 for u in out if u["addresses"]), ph.MAX_LOOKUPS)
        self.assertTrue(all("too many names" in e for e in errors))

    def test_failed_established_does_not_stop_the_rest(self):
        def broken(argv, timeout):
            if argv[:2] == ["/usr/bin/ss", "-tnpH"]:
                return 1, b"", b"error"
            return fake_exec(argv, timeout)
        data = helper_data(self.tmp.path, exec_fn=broken)
        self.assertIsNone(data["connections"])
        self.assertIsNotNone(data["sockets"])
        self.assertEqual(data["errors"], ["established exited 1"])

    def test_host_names_of_the_pi_dropped(self):
        self.assertNotIn("example.ts.net", json.dumps(helper_data(self.tmp.path)))


class CollectorBase(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()
        self.put("apps", APPS_SNAPSHOT)
        self.ports = self.tmp.path / "ports.json"
        self.clock = Clock(NOW)
        self.gets = []
        self.write_ports(helper_data(self.tmp.path))
        self.col = cn.NetworkCollector(self.store, own_units=("app-one", "app-two", "app-three", "app-four"),
                                       ports_file=self.ports, http_get=self.get, now=self.clock, monotonic=lambda: 0.0)

    def tearDown(self):
        self.tmp.cleanup()

    def get(self, port, path, timeout):
        self.gets.append((port, path))
        return 200

    def put(self, kind, snap):
        conn = self.store.open()
        conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, ?, ?)", (iso(NOW), kind, json.dumps(snap)))
        conn.commit()
        conn.close()

    def write_ports(self, data):
        data = dict(data)
        data["written_at"] = iso(NOW)
        self.ports.write_text(json.dumps(data), encoding="utf-8")

    def view(self):
        return cn.network_view(self.store, now=self.clock.t)

    def entries(self):
        return {e["id"]: e for e in self.view()["snapshot"]["entries"]}


class EntryPointTests(CollectorBase):
    def test_entry_kinds_and_localhost_left_out(self):
        self.col.run_once()
        e = self.entries()
        self.assertEqual((e["serve:443/"]["kind"], e["serve:443/"]["reach"], e["serve:443/"]["app"]), ("funnel", "public", "app-one"))
        self.assertEqual((e["serve:8445/"]["kind"], e["serve:8445/"]["reach"]), ("tailnet", "tailnet"))
        g = e["route:grades.example.org"]
        self.assertEqual((g["kind"], g["reach"], g["app"], g["declared"]), ("cloudflare", "public", "app-three", True))
        self.assertTrue(e["route:hooks.example.org/api"]["local"])
        self.assertEqual(e["lan:tcp:22"]["entry"], "*:22 tcp")         # 0.0.0.0 and [::] are one row
        self.assertFalse(any(k.startswith("lan:") and k.endswith(":7101") for k in e))   # localhost is no entry point
        self.assertFalse(any(k.endswith(":7999") for k in e if k.startswith("lan:")))

    def test_lan_levels(self):
        self.col.run_once()
        e = self.entries()
        self.assertEqual(e["lan:tcp:7201"]["level"], "bad")         # target of a serve entry, also on the LAN
        self.assertEqual(e["lan:tcp:7401"]["level"], "warn")        # your service on the LAN
        self.assertNotIn("level", e["lan:tcp:22"])                  # host service: listed, no warning
        self.assertTrue(e["lan:tcp:22"]["host_service"])

    def test_target_not_on_this_pi(self):
        self.col.run_once()
        e = self.entries()
        for k in ("route:nas.example.org", "route:old.example.org"):
            self.assertEqual(e[k]["answer"], {"level": None, "note": "target not on this Pi"})
            self.assertIsNone(e[k]["app"])

    def test_answers_reuse_health_else_one_get_root(self):
        self.col.run_once()
        e = self.entries()
        self.assertEqual(e["serve:443/"]["answer"]["status"], 200)
        self.assertIn("health check of app-one", e["serve:443/"]["answer"]["from"])
        self.assertEqual(e["route:grades.example.org"]["answer"]["level"], "warn")      # app-three's slow health
        self.assertEqual(sorted(self.gets), [(7201, "/"), (7999, "/")])                 # one GET / per port, never the entry's path
        self.assertNotIn("/api", [p for _, p in self.gets])
        self.assertIsNone(e["lan:tcp:22"]["answer"])

    def test_malformed_route_reported(self):
        self.col.run_once()
        self.assertEqual(self.view()["snapshot"]["routes"]["errors"], ["network.conf line 6 not understood"])


class NewAndGoneTests(CollectorBase):
    def test_baseline_marks_nothing_new(self):
        self.col.run_once()
        v = self.view()
        self.assertEqual(v["counts"]["public_new"], 0)
        self.assertTrue(all(e["first_seen"] is None for e in v["snapshot"]["entries"]))
        self.assertEqual(cn.attention(v), [i for i in cn.attention(v) if "New public" not in i["title"]])

    def later(self, hours):
        self.clock.t = NOW + timedelta(hours=hours)

    def test_new_funnel_entry_then_gone(self):
        self.col.run_once()
        self.later(1)
        serve = json.loads(SERVE)
        serve["Web"]["pi-test.example.ts.net:8443"] = {"Handlers": {"/hooks": {"Proxy": "http://127.0.0.1:7401"}}}
        serve["AllowFunnel"]["pi-test.example.ts.net:8443"] = True

        def exec_new(argv, timeout):
            return (0, json.dumps(serve).encode(), b"") if argv[0] == "/usr/bin/tailscale" else fake_exec(argv, timeout)
        self.write_ports(helper_data(self.tmp.path, exec_fn=exec_new))
        self.col.run_once()
        v = self.view()
        new = self.entries()["serve:8443/hooks"]
        self.assertTrue(new["new"])
        self.assertEqual(v["counts"]["public_new"], 1)
        titles = [i["title"] for i in cn.attention(v)]
        self.assertIn("New public entry: :8443 /hooks", titles)
        self.assertFalse(self.entries()["serve:443/"]["new"])
        # removed again: gone for 7 days, then dropped
        self.later(2)
        self.write_ports(helper_data(self.tmp.path))
        self.col.run_once()
        gone = self.entries()["serve:8443/hooks"]
        self.assertTrue(gone["gone"])
        self.assertFalse(gone["new"])
        self.later(2 + 24 * 8)
        self.col.run_once()
        self.assertNotIn("serve:8443/hooks", self.entries())

    def test_failed_serve_read_keeps_entries(self):
        self.col.run_once()
        self.later(1)

        def no_tailscale(argv, timeout):
            return (1, b"", b"down") if argv[0] == "/usr/bin/tailscale" else fake_exec(argv, timeout)
        self.write_ports(helper_data(self.tmp.path, exec_fn=no_tailscale))
        self.col.run_once()
        e = self.entries()
        self.assertFalse(e["serve:443/"].get("gone"))
        self.later(2)
        self.write_ports(helper_data(self.tmp.path))
        self.col.run_once()
        self.assertEqual(self.view()["counts"]["public_new"], 0)     # coming back is not new

    def test_missing_ports_file_keeps_entries(self):
        self.col.run_once()
        self.ports.unlink()
        self.later(1)
        self.col.run_once()
        v = self.view()
        self.assertFalse(v["snapshot"]["helper"]["ok"])
        self.assertEqual(v["counts"]["public"], 5)      # 1 funnel and 4 declared routes, carried
        self.assertEqual(v["counts"]["gone"], 0)

    def test_old_snapshot_without_marks_is_a_baseline(self):
        self.put("network", {"entries": [], "connections": [], "outside": []})
        self.col.run_once()
        self.assertEqual(self.view()["counts"]["public_new"], 0)


class ConnectionTests(CollectorBase):
    def rows(self):
        self.col.run_once()
        return {r["unit"]: r for r in self.view()["snapshot"]["connections"]}

    def test_in_out_scopes_and_via(self):
        r = self.rows()
        one = r["app-one.service"]
        self.assertEqual((one["in"], one["out"]), (1, 4))
        self.assertEqual(one["via"], {"funnel": 1})
        self.assertEqual(one["scopes"], {"localhost": 0, "tailnet": 0, "lan": 1, "internet": 4})
        self.assertEqual([(p["peer"], p["count"]) for p in one["peers"]], [("203.0.113.24:443", 2), ("198.51.100.7:443", 1)])
        three = r["app-three.service"]
        self.assertEqual((three["in"], three["via"], three["scopes"]["internet"]), (1, {"tunnel": 1}, 1))
        ssh = r["ssh.service"]
        self.assertEqual((ssh["in"], ssh["scopes"]["tailnet"], ssh["scopes"]["lan"]), (2, 1, 1))
        self.assertTrue(r["cloudflared.service"]["host_service"])
        self.assertEqual(r["cloudflared.service"]["peers"], [])         # host services: counts only
        self.assertEqual(r["cloudflared.service"]["peer_count"], 1)
        self.assertEqual(r["other"]["total"], 1)

    def test_samples_hold_counts_not_addresses(self):
        self.col.run_once()
        conn = self.store.open()
        rows = conn.execute("SELECT metric, value FROM sample").fetchall()
        conn.close()
        metrics = dict((m, v) for m, v in rows)
        self.assertEqual(metrics["conn:app-one.service"], 5.0)
        self.assertNotIn("conn:other", metrics)
        text = json.dumps([tuple(r) for r in rows])
        for addr in ("203.0.113.24", "198.51.100", "192.168.1"):
            self.assertNotIn(addr, text)

    def test_only_the_latest_snapshot_is_kept(self):
        self.col.run_once()
        self.col.run_once()
        conn = self.store.open()
        n = conn.execute("SELECT COUNT(*) FROM snapshot WHERE kind = 'network'").fetchone()[0]
        conn.close()
        self.assertEqual(n, 1)


class OutsideTests(CollectorBase):
    def test_connected_seen_not_seen(self):
        self.col.run_once()
        o = {x["name"]: x for x in self.view()["snapshot"]["outside"]}
        self.assertEqual((o["Payment API"]["state"], o["Payment API"]["connections"]), ("connected", 2))
        self.assertEqual(o["Broker"]["state"], "connected")
        self.assertEqual(o["Mail relay"]["state"], "not seen yet")                # declared just now: no warning yet
        self.assertIn("lookup failed", o["Weather feed"]["error"])
        # a day later without a connection to the mail relay or the payment API
        self.clock.t = NOW + timedelta(hours=25)
        quiet = ESTAB.replace("203.0.113.24", "203.0.113.99")

        def exec_q(argv, timeout):
            return (0, quiet.encode(), b"") if argv[:2] == ["/usr/bin/ss", "-tnpH"] else fake_exec(argv, timeout)
        self.write_ports(helper_data(self.tmp.path, exec_fn=exec_q))
        self.col.run_once()
        v = self.view()
        o = {x["name"]: x for x in v["snapshot"]["outside"]}
        self.assertEqual(o["Mail relay"]["level"], "warn")
        self.assertEqual(o["Payment API"]["state"], "not seen")
        self.assertEqual(o["Payment API"]["last_seen"], iso(NOW))
        self.assertEqual(o["Broker"]["reads_24h"], [1, 1])
        self.assertIn("app-one: Mail relay not seen in 24 h", [i["title"] for i in cn.attention(v)])
        self.assertEqual(v["counts"]["outside_warn"], 3)

    def test_undeclared_internet_peers(self):
        self.col.run_once()
        self.assertEqual(self.view()["snapshot"]["undeclared_peers"], 1)      # 198.51.100.7 is not declared

    def test_snapshot_masked(self):
        self.write_ports(helper_data(self.tmp.path, network_conf="route a.example.org http://user:hunter2@localhost:7301\n"))
        self.col.run_once()
        self.assertEqual(mask.find_unmasked(json.dumps(self.view())), [])
        self.assertNotIn("hunter2", json.dumps(self.view()))


class AppsAndHostTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_conf_uses_lines_accepted(self):
        conf, errors = ca.parse_conf(APPS_CONF + "uses bad\n")
        self.assertEqual(errors, ["apps.conf line 6 not understood"])
        self.assertEqual(conf["uses"][0], {"app": "app-one", "name": "Payment API", "host": "api.pay.example.com", "port": 443})
        self.assertIsNone(conf["uses"][3]["port"])

    def test_cloudflare_tag_on_reached_and_host_row(self):
        store = Store(self.tmp.path / "s.sqlite3")
        store.setup()
        services = {"units": [{"unit": "app-three.service", "name": "app-three", "active": "active", "since": iso(NOW),
                               "restarts": 0, "listens": [{"proto": "tcp", "address": "127.0.0.1", "port": 7301, "scope": "localhost"}]}],
                    "timers": []}
        conn = store.open()
        conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'services', ?)", (iso(NOW), json.dumps(services)))
        conn.commit()
        conn.close()
        ports = self.tmp.path / "ports.json"
        ports.write_text(json.dumps({**helper_data(self.tmp.path), "written_at": iso(NOW)}), encoding="utf-8")

        def host_exec(argv, timeout):
            if argv[1] == "show":
                return 0, b"Id=cloudflared.service\nLoadState=loaded\nActiveState=active\nSubState=running\n", b""
            return 0, b"cloudflared\t2026.11.0\n", b""
        col = ca.AppsCollector(store, run.Runner(run.ALLOWED, host_exec), own_units=("app-three",),
                               apps_file=self.tmp.path / "none.json", conf_file=self.tmp.path / "none.conf",
                               ports_file=ports, http_get=lambda p, path, t: 200, now=lambda: NOW)
        col.run_once()
        v = ca.apps_view(store, now=NOW)
        app = v["snapshot"]["apps"][0]
        cf = [p for p in app["reached"] if p.get("via") == "cloudflare"]
        self.assertEqual(cf[0]["address"], "grades.example.org")
        self.assertTrue(app["public"])
        host = {x["unit"]: x for x in v["snapshot"]["host"]}["cloudflared.service"]
        self.assertEqual(host["note"], "4 routes declared · tunnel state unknown")
        self.assertEqual(host["used_by"], ["app-three"])


class ApiTests(unittest.TestCase):
    def setUp(self):
        from smartdevops.__main__ import build_app
        self.tmp = support.TempDir()
        ports = self.tmp.path / "ports.json"
        ports.write_text(json.dumps({**helper_data(self.tmp.path), "written_at": iso(datetime.now(timezone.utc))}), encoding="utf-8")
        cfg = config.load({"SDO_DATA_DIR": str(self.tmp.path), "SDO_WEB_DIR": str(support.ROOT / "web"),
                           "SDO_PORTS_FILE": str(ports), "SDO_DBS_FILE": str(self.tmp.path / "none-dbs.json"),
                           "SDO_OWN_UNITS": "app-one,app-two"})
        store = Store(cfg.db_path)
        store.setup()
        conn = store.open()
        conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'apps', ?)", (iso(NOW), json.dumps(APPS_SNAPSHOT)))
        conn.commit()
        conn.close()
        from smartdevops.collect_services import ServicesCollector
        quiet = run.Runner(run.ALLOWED, lambda argv, timeout: (0, b"", b""))
        svc = ServicesCollector(store, quiet, ports_file=self.tmp.path / "none.json", ports_request=cfg.ports_request)
        net = cn.NetworkCollector(store, own_units=cfg.own_units, ports_file=ports, http_get=lambda p, path, t: 200)
        self.app = build_app(cfg, services=svc, apps=support.quiet_apps(store, self.tmp.path), network=net)
        net.run_once()
        self.app.auth.set_password("correct horse battery", iterations=1000)
        self.live = support.LiveServer(self.app)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def test_needs_sign_in_then_network_and_exposure_tile(self):
        r, _ = self.live.request("GET", "/api/network")
        self.assertEqual(r.status, 401)
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        cookie = r.getheader("Set-Cookie").split(";", 1)[0]
        r, raw = self.live.request("GET", "/api/network", cookie=cookie)
        self.assertEqual(r.status, 200)
        d = json.loads(raw)
        self.assertEqual(d["counts"]["public"], 5)          # 1 funnel + 4 declared routes
        self.assertEqual(mask.find_unmasked(raw.decode()), [])
        r, raw = self.live.request("GET", "/api/overview", cookie=cookie)
        o = json.loads(raw)
        self.assertEqual(o["network"]["counts"]["public"], 5)
        self.assertLessEqual(len(o["network"]["top"]), 4)
        self.assertTrue(any(i["area"] == "Network" and "bypasses" in i["title"] for i in o["attention"]))


class DeployTests(unittest.TestCase):
    def test_network_conf_example_is_synthetic_and_parses(self):
        text = (support.ROOT / "deploy" / "network.conf.example").read_text(encoding="utf-8")
        routes, errors = ph.parse_routes("\n".join(ln.lstrip("# ") if ln.startswith("# route") else ln for ln in text.splitlines()))
        self.assertEqual(errors, [])
        self.assertTrue(routes)
        self.assertTrue(all(r["hostname"].endswith(".example.org") or r["hostname"].endswith(".example.com") for r in routes))

    def test_install_never_creates_network_conf(self):
        text = (support.ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
        self.assertIn("network.conf.example", text)
        self.assertNotRegex(text, r'install[^\n]*network\.conf\.example"\s+"\$ETC/network\.conf"')


if __name__ == "__main__":
    unittest.main()

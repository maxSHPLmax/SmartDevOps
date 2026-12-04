"""S5c (D59): Cloudflare tunnel state from cloudflared's own /ready. Synthetic data only."""
import support  # noqa: F401
import json
import socket
import unittest

from smartdevops import collect_apps as ca
from smartdevops import collect_network as cn
from smartdevops import run
from smartdevops.store import Store, iso

from test_network import NOW, CollectorBase, helper_data

CONNECTOR = "00000000-1111-2222-3333-444444444444"
CF = {"proto": "tcp", "address": "127.0.0.1", "port": 20241, "unit": "cloudflared.service", "process": "cloudflared", "scope": "localhost"}
CF_UDP = {"proto": "udp", "address": "*", "port": 37000, "unit": "cloudflared.service", "process": "cloudflared", "scope": "all"}
APP = {"proto": "tcp", "address": "127.0.0.1", "port": 7301, "unit": "app-three.service", "process": "app-three", "scope": "localhost"}


def answer(status, body):
    calls = []

    def get(host, port, timeout):
        calls.append((host, port))
        if isinstance(body, Exception):
            raise body
        return status, body if isinstance(body, bytes) else json.dumps(body).encode()
    get.calls = calls
    return get


def ready(n, status=200):
    return {"status": status, "readyConnections": n, "connectorId": CONNECTOR}


class StateTests(unittest.TestCase):
    def state(self, sockets, get):
        return cn.tunnel_state(sockets, get=get, now=lambda: NOW)

    def test_up(self):
        for n in (1, 4):
            g = answer(200, ready(n))
            t = self.state([APP, CF_UDP, CF], g)
            self.assertEqual((t["state"], t["connections"], t["port"]), ("up", n, 20241))
            self.assertEqual(g.calls, [("127.0.0.1", 20241)])
            self.assertNotIn(CONNECTOR, json.dumps(t))

    def test_down(self):
        cases = [(503, ready(0, 503)), (200, ready(0)), (200, b"not json"), (200, {"status": 200}),
                 (200, {"status": 200, "readyConnections": True}), (None, socket.timeout("timed out")),
                 (None, ConnectionRefusedError())]
        for status, body in cases:
            t = self.state([CF, CF_UDP], answer(status, body))
            self.assertEqual(t["state"], "down", body)
            self.assertNotIn(CONNECTOR, json.dumps(t))

    def test_unknown(self):
        g = answer(200, ready(1))
        self.assertEqual(self.state([APP], g)["note"], "cloudflared not running")
        self.assertEqual(self.state([APP, CF_UDP], g)["note"], "no metrics port")
        everywhere = {**CF, "address": "0.0.0.0", "scope": "all"}
        self.assertEqual(self.state([everywhere], g)["state"], "unknown")       # loopback only
        self.assertEqual(self.state(None, g)["state"], "unknown")
        self.assertEqual(g.calls, [])

    def test_metrics_port_lowest_loopback(self):
        socks = [{**CF, "port": 20243}, {**CF, "address": "::1", "port": 20242}, {**CF, "address": "0.0.0.0", "port": 20240},
                 {"proto": "tcp", "address": "127.0.0.1", "port": 20239, "unit": None, "process": "other"}]
        self.assertEqual(cn.metrics_socket(socks), ("::1", 20242))
        self.assertEqual(cn.metrics_socket([{**CF, "unit": None}]), ("127.0.0.1", 20241))     # by process name

    def test_text(self):
        self.assertEqual(ca.tunnel_text({"state": "up", "connections": 1}), "tunnel up · 1 connection to Cloudflare")
        self.assertEqual(ca.tunnel_text({"state": "up", "connections": 4}), "tunnel up · 4 connections to Cloudflare")
        self.assertEqual(ca.tunnel_text({"state": "down"}), "tunnel down")
        self.assertEqual(ca.tunnel_text(None), "tunnel state unknown")


class RealGetTests(unittest.TestCase):
    def test_ready_get_on_a_local_server(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        seen = []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                body = json.dumps(ready(2)).encode() + b" " * 10000
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            status, body = cn.ready_get("127.0.0.1", srv.server_address[1], 3.0)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual((status, seen), (200, ["/ready"]))
        self.assertLessEqual(len(body), 4096)
        self.assertEqual(json.loads(body)["readyConnections"], 2)


class CollectorTests(CollectorBase):
    def run_with(self, get, extra=(CF,)):
        data = helper_data(self.tmp.path)
        data["sockets"] = data["sockets"] + [dict(s) for s in extra]
        self.write_ports(data)
        self.col.ready_get = get
        self.col.run_once()
        return self.view()

    def test_up_in_snapshot_no_attention(self):
        v = self.run_with(answer(200, ready(1)))
        self.assertEqual(v["snapshot"]["tunnel"]["state"], "up")
        self.assertFalse(any(i["title"] == "Cloudflare tunnel down" for i in cn.attention(v)))
        self.assertNotIn(CONNECTOR, json.dumps(v))

    def test_down_is_a_problem(self):
        v = self.run_with(answer(503, ready(0, 503)))
        items = [i for i in cn.attention(v) if i["title"] == "Cloudflare tunnel down"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["level"], "bad")

    def test_unknown_is_no_item(self):
        v = self.run_with(answer(200, ready(1)), extra=())
        self.assertEqual(v["snapshot"]["tunnel"]["state"], "unknown")
        self.assertFalse(any("tunnel down" in i["title"] for i in cn.attention(v)))


def put_network(store, tunnel):
    conn = store.open()
    conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'network', ?)",
                 (iso(NOW), json.dumps({"entries": [], "connections": [], "outside": [], "tunnel": tunnel})))
    conn.commit()
    conn.close()


class HostRowTests(unittest.TestCase):
    def note(self, tunnel, later=None):
        tmp = support.TempDir()
        try:
            store = Store(tmp.path / "s.sqlite3")
            store.setup()
            if tunnel is not None:
                put_network(store, tunnel)
            ports = tmp.path / "ports.json"
            ports.write_text(json.dumps({**helper_data(tmp.path, network_conf=None), "written_at": iso(NOW)}), encoding="utf-8")

            def host_exec(argv, timeout):
                if argv[1] == "show":
                    return 0, b"Id=cloudflared.service\nLoadState=loaded\nActiveState=active\nSubState=running\n", b""
                return 0, b"cloudflared\t2026.11.0\n", b""
            ca.AppsCollector(store, run.Runner(run.ALLOWED, host_exec), own_units=("app-three",),
                             apps_file=tmp.path / "none.json", conf_file=tmp.path / "none.conf",
                             ports_file=ports, http_get=lambda p, path, t: 200, now=lambda: NOW).run_once()
            if later is not None:
                put_network(store, later)            # a network reading taken after the apps reading
            host = {x["unit"]: x for x in ca.apps_view(store, now=NOW)["snapshot"]["host"]}
            return host["cloudflared.service"]["note"]
        finally:
            tmp.cleanup()

    def test_host_row_note(self):
        base = "no routes declared (network.conf) · "
        self.assertEqual(self.note({"state": "up", "connections": 1}), base + "tunnel up · 1 connection to Cloudflare")
        self.assertEqual(self.note({"state": "down", "connections": 0}), base + "tunnel down")
        self.assertEqual(self.note({"state": "unknown"}), base + "tunnel state unknown")
        self.assertEqual(self.note(None), base + "tunnel state unknown")
        self.assertNotIn("connections ", self.note({"state": "up", "connections": 1}).replace("connection to", ""))

    def test_host_row_follows_a_later_network_reading(self):
        base = "no routes declared (network.conf) · "
        self.assertEqual(self.note(None, later={"state": "up", "connections": 1}), base + "tunnel up · 1 connection to Cloudflare")
        self.assertEqual(self.note({"state": "up", "connections": 1}, later={"state": "down"}), base + "tunnel down")

    def test_old_snapshot_note_is_replaced(self):
        tmp = support.TempDir()
        try:
            store = Store(tmp.path / "s.sqlite3")
            store.setup()
            row = {"unit": "cloudflared.service", "active": "active", "note": "quick tunnel to port 5000 · no routes declared (network.conf) · tunnel state unknown"}
            conn = store.open()
            conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'apps', ?)",
                         (iso(NOW), json.dumps({"apps": [], "deploys": [], "host": [row]})))
            conn.commit()
            conn.close()
            put_network(store, {"state": "up", "connections": 2})
            note = ca.apps_view(store, now=NOW)["snapshot"]["host"][0]["note"]
            self.assertEqual(note, "quick tunnel to port 5000 · no routes declared (network.conf) · tunnel up · 2 connections to Cloudflare")
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()

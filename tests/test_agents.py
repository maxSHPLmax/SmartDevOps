"""AG-2 (D86 to D96): the read-only MCP endpoint, agent tokens, request checks and the call log. Synthetic data only."""
import support  # noqa: F401
import io
import json
import sqlite3
import unittest
from contextlib import redirect_stdout
from datetime import timedelta

from smartdevops import agents, config, mask, mcp, run
from smartdevops.store import Store, iso

import test_handbook as th

SECRET = "zz9-not-a-real-secret-value-77"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Live(unittest.TestCase):
    """The real server with synthetic snapshots (as in the handbook tests) and one agent token."""

    def setUp(self):
        from smartdevops.__main__ import build_app
        from smartdevops.collect_services import ServicesCollector
        self.base = th.Base()
        self.base.tmp = support.TempDir()
        tmp = self.base.tmp.path
        cfg = config.load({"SDO_DATA_DIR": str(tmp), "SDO_WEB_DIR": str(support.ROOT / "web"),
                           "SDO_PORTS_FILE": str(tmp / "ports.json"), "SDO_DBS_FILE": str(tmp / "none-dbs.json"),
                           "SDO_LOGS_FILE": str(tmp / "logs.json"), "SDO_HANDBOOK_FILE": str(tmp / "none.md")})
        self.store = self.base.store = Store(cfg.db_path)
        self.store.setup()
        self.base.fill()
        quiet = run.Runner(run.ALLOWED, lambda argv, timeout: (0, b"", b""))
        svc = ServicesCollector(self.store, quiet, ports_file=tmp / "none.json", ports_request=cfg.ports_request)
        self.app = build_app(cfg, services=svc, apps=support.quiet_apps(self.store, tmp))
        self.clock = Clock()
        self.app.mcp.guard = agents.Guard(clock=self.clock)
        self.app.mcp.now = lambda: th.NOW
        self.app.auth.set_password("correct horse battery", iterations=1000)
        self.token = agents.add_token(self.store, "laptop-claude")
        self.live = support.LiveServer(self.app)

    def tearDown(self):
        self.live.stop()
        self.base.tmp.cleanup()

    def rpc(self, method, params=None, id_=1, token=None, headers=None, raw=None):
        h = {"Content-Type": "application/json", "Authorization": "Bearer " + (self.token if token is None else token)}
        h.update(headers or {})
        msg = {"jsonrpc": "2.0", "method": method}
        if id_ is not None:
            msg["id"] = id_
        if params is not None:
            msg["params"] = params
        import http.client
        conn = http.client.HTTPConnection("127.0.0.1", self.live.port, timeout=10)
        conn.request("POST", "/mcp", body=raw if raw is not None else json.dumps(msg).encode(), headers=h)
        r = conn.getresponse()
        body = r.read()
        conn.close()
        return r, (json.loads(body) if body else None)

    def call(self, tool, args=None):
        r, d = self.rpc("tools/call", {"name": tool, "arguments": args or {}})
        self.assertEqual(r.status, 200)
        return d["result"]

    def log(self):
        conn = self.store.open()
        rows = [tuple(r) for r in conn.execute("SELECT token_name, method, tool, args, result FROM agent_call ORDER BY id").fetchall()]
        conn.close()
        return rows


class ProtocolTests(Live):
    def test_initialize_and_lifecycle(self):
        r, d = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(d["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(d["result"]["capabilities"], {"tools": {"listChanged": False}})
        self.assertEqual(d["result"]["serverInfo"]["name"], "smartdevops")
        r, d = self.rpc("initialize", {"protocolVersion": "2024-01-01"})
        self.assertEqual(d["result"]["protocolVersion"], mcp.SUPPORTED[0])
        r, d = self.rpc("notifications/initialized", id_=None, headers={"MCP-Protocol-Version": "2025-06-18"})
        self.assertEqual((r.status, d), (202, None))
        r, d = self.rpc("ping")
        self.assertEqual(d["result"], {})

    def test_tools_list(self):
        r, d = self.rpc("tools/list")
        tools = {t["name"]: t for t in d["result"]["tools"]}
        self.assertEqual(set(tools), {"handbook", "free_ports", "check_port", "apps", "needs_a_look"})
        for t in tools.values():
            self.assertEqual(t["inputSchema"]["type"], "object")
            self.assertTrue(t["description"])
        self.assertEqual(tools["check_port"]["inputSchema"]["required"], ["port"])

    def test_errors(self):
        r, d = self.rpc("resources/list")
        self.assertEqual(d["error"]["code"], -32601)
        r, d = self.rpc("x", raw=b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]')
        self.assertEqual((r.status, d["error"]["code"]), (400, -32600))
        r, d = self.rpc("x", raw=b"{not json")
        self.assertEqual((r.status, d["error"]["code"]), (400, -32700))
        r, d = self.rpc("tools/call", {"name": "restart_service"})
        self.assertEqual(d["error"]["code"], -32602)
        r, raw = self.live.request("GET", "/mcp")
        self.assertEqual(r.status, 405)

    def test_unsupported_version_lists_supported(self):
        r, d = self.rpc("tools/list", headers={"MCP-Protocol-Version": "2026-07-28"})
        self.assertEqual(r.status, 400)
        self.assertEqual(d["error"]["code"], -32022)
        self.assertEqual(d["error"]["data"]["supported"], list(mcp.SUPPORTED))
        for v in mcp.SUPPORTED:
            r, d = self.rpc("ping", headers={"MCP-Protocol-Version": v})
            self.assertEqual(r.status, 200, v)


class ToolTests(Live):
    def text(self, result):
        self.assertEqual(result["content"][0]["type"], "text")
        return result["content"][0]["text"]

    def test_handbook_whole_and_section(self):
        t = self.text(self.call("handbook"))
        self.assertTrue(t.startswith("As of "))
        self.assertIn("## 9. About this handbook", t)
        t = self.text(self.call("handbook", {"section": "ports"}))
        self.assertIn("Ports in use and free", t)
        self.assertNotIn("## 2. Apps", t)
        res = self.call("handbook", {"section": "secrets"})
        self.assertTrue(res["isError"])

    def test_free_ports(self):
        t = self.text(self.call("free_ports"))
        self.assertTrue(t.startswith("As of "))
        d = json.loads(t.split("\n", 1)[1])
        self.assertEqual(d["local"]["ports"][0], 7601)
        self.assertEqual(d["tailnet"]["ports"][0], 8444)
        self.assertNotIn(443, d["funnel"]["free"])

    def test_check_port(self):
        busy = json.loads(self.text(self.call("check_port", {"port": 7101})).split("\n", 1)[1])
        self.assertTrue(busy["in_use"])
        self.assertEqual(busy["listeners"][0]["service"], "app-one")
        free = json.loads(self.text(self.call("check_port", {"port": 7999})).split("\n", 1)[1])
        self.assertFalse(free["in_use"])
        for bad in (0, 70000, "80", True):
            self.assertTrue(self.call("check_port", {"port": bad})["isError"], bad)

    def test_apps_and_needs_a_look(self):
        apps = json.loads(self.text(self.call("apps")).split("\n", 1)[1])
        self.assertEqual([a["name"] for a in apps], ["app-one", "app-two", "app-three", "app-four"])
        self.assertEqual(apps[0]["runs_as"], ["app-one"])
        items = json.loads(self.text(self.call("needs_a_look")).split("\n", 1)[1])
        self.assertTrue(any(i["title"] == "app-four: 3 errors in 24 h" for i in items))
        self.assertEqual(set(items[0]), {"level", "area", "title", "why", "kind", "what_to_do"})      # GUIDE-1
        logs = [i for i in items if i["kind"] == "logs-app-errors"][0]
        self.assertTrue(logs["what_to_do"]["seen"].startswith("app-four wrote"))          # GUIDE-1b: what the board saw
        self.assertIn(logs["what_to_do"]["serious"]["level"], ("now", "soon", "fine", "info"))

    def test_answers_are_masked(self):
        conn = self.store.open()
        row = conn.execute("SELECT id, json FROM snapshot WHERE kind = 'apps' ORDER BY id DESC LIMIT 1").fetchone()
        snap = json.loads(row[1])
        snap["apps"][0]["version"]["text"] = "token=" + SECRET
        conn.execute("UPDATE snapshot SET json = ? WHERE id = ?", (json.dumps(snap), row[0]))
        conn.commit()
        conn.close()
        for tool in ("apps", "handbook"):
            text = self.call(tool)["content"][0]["text"]
            self.assertNotIn(SECRET, text, tool)
            self.assertEqual(mask.find_unmasked(text), [], tool)


class AuthTests(Live):
    def test_tokens_and_cookie_kept_apart(self):
        r, d = self.rpc("ping", token="")
        self.assertEqual(r.status, 401)
        self.assertEqual(r.getheader("WWW-Authenticate"), 'Bearer realm="smartdevops"')
        r, d = self.rpc("ping", token="wrong-token")
        self.assertEqual(r.status, 401)
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        cookie = r.getheader("Set-Cookie").split(";", 1)[0]
        r, d = self.rpc("ping", token="", headers={"Cookie": cookie})
        self.assertEqual(r.status, 401)                       # the cookie never opens /mcp
        r, _ = self.live.request("GET", "/api/overview", headers={"Authorization": "Bearer " + self.token})
        self.assertEqual(r.status, 401)                       # a token never opens the board
        self.assertIn(("unknown", None, None, None, "refused: bad token"), self.log())

    def test_origin(self):
        r, d = self.rpc("ping", headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status, 403)
        r, d = self.rpc("ping", headers={"Origin": "https://127.0.0.1:%d" % self.live.port})
        self.assertEqual(r.status, 200)

    def test_rate_limit(self):
        for _ in range(60):
            r, _ = self.rpc("ping")
            self.assertEqual(r.status, 200)
        r, d = self.rpc("ping")
        self.assertEqual(r.status, 429)
        self.assertTrue(int(r.getheader("Retry-After")) > 0)
        self.clock.t += 61
        r, _ = self.rpc("ping")
        self.assertEqual(r.status, 200)

    def test_lock_after_five_bad_tokens(self):
        for _ in range(5):
            self.rpc("ping", token="nope")
        r, _ = self.rpc("ping")
        self.assertEqual(r.status, 429)                       # even a good token is locked out
        self.clock.t += 301
        r, _ = self.rpc("ping")
        self.assertEqual(r.status, 200)


class LogTests(Live):
    def test_argument_names_only_and_last_used(self):
        self.call("check_port", {"port": 7101})
        rows = self.log()
        self.assertEqual(rows[-1], ("laptop-claude", "tools/call", "check_port", "port", "ok"))
        self.assertNotIn("7101", json.dumps(rows))
        self.assertIsNotNone(agents.list_tokens(self.store)[0]["last_used_at"])
        self.assertEqual(agents.list_tokens(self.store, now=th.NOW)[0]["calls_24h"], 1)

    def test_old_rows_removed(self):
        old = th.NOW - timedelta(days=30)
        agents.log_call(self.store, "x", "ping", None, None, "ok", now=old)
        agents.log_call(self.store, "x", "ping", None, None, "ok", now=th.NOW)
        conn = self.store.open()
        ats = [r[0] for r in conn.execute("SELECT at FROM agent_call")]
        conn.close()
        self.assertNotIn(iso(old), ats)

    def test_api_agents_needs_sign_in(self):
        r, _ = self.live.request("GET", "/api/agents")
        self.assertEqual(r.status, 401)
        r, _ = self.live.request("POST", "/api/signin", {"password": "correct horse battery"})
        cookie = r.getheader("Set-Cookie").split(";", 1)[0]
        self.call("apps")
        r, raw = self.live.request("GET", "/api/agents", cookie=cookie)
        d = json.loads(raw)
        self.assertTrue(d["endpoint"].endswith("/mcp"))
        self.assertEqual(len(d["tools"]), 5)
        self.assertEqual([t["name"] for t in d["tokens"]], ["laptop-claude"])
        self.assertNotIn(self.token, raw.decode())
        self.assertEqual(d["calls"][0]["tool"], "apps")
        self.assertEqual(d["calls"][0]["agent"], "laptop-claude")          # a name, not masked


class TokenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.store = Store(self.tmp.path / "s.sqlite3")
        self.store.setup()

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_hash_only_duplicates_and_remove(self):
        token = agents.add_token(self.store, "desk.claude_1")
        self.assertGreaterEqual(len(token), 40)
        conn = self.store.open()
        stored = conn.execute("SELECT token_hash FROM agent_token").fetchone()[0]
        conn.close()
        self.assertNotEqual(stored, token)
        self.assertEqual(stored, agents.token_hash(token))
        self.assertEqual(agents.find_token(self.store, token), "desk.claude_1")
        self.assertIsNone(agents.find_token(self.store, token + "x"))
        for bad in ("", "a b", "x" * 41, "name;drop"):
            with self.assertRaises(agents.TokenError, msg=bad):
                agents.add_token(self.store, bad)
        with self.assertRaises(agents.TokenError):
            agents.add_token(self.store, "desk.claude_1")
        self.assertTrue(agents.remove_token(self.store, "desk.claude_1"))
        self.assertFalse(agents.remove_token(self.store, "desk.claude_1"))
        self.assertIsNone(agents.find_token(self.store, token))

    def test_command(self):
        from smartdevops.__main__ import agent_token
        cfg = config.load({"SDO_DATA_DIR": str(self.tmp.path)})
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(agent_token(cfg, ["add", "pc"]), 0)
        token = [ln.strip() for ln in out.getvalue().splitlines() if len(ln.strip()) >= 40 and " " not in ln.strip()][0]
        self.assertIn("--scope user", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(agent_token(cfg, ["list"]), 0)
        self.assertIn("pc", out.getvalue())
        self.assertNotIn(token, out.getvalue())
        self.assertEqual(agent_token(cfg, ["bogus"]), 2)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(agent_token(cfg, ["remove", "pc"]), 0)

    def test_migration_on_an_older_store(self):
        path = self.tmp.path / "old.sqlite3"
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        conn.commit()
        conn.close()
        applied = Store(path).setup()
        self.assertIn(4, applied)
        conn = sqlite3.connect(path)
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        conn.close()
        self.assertTrue({"agent_token", "agent_call"} <= names)


class DeployTests(unittest.TestCase):
    def test_wrapper_written_like_set_password(self):
        text = (support.ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
        self.assertIn("TOKBIN=/usr/local/bin/smartdevops-agent-token", text)
        self.assertIn('python3 -m smartdevops agent-token "\\$@"', text)
        self.assertIn('exec sudo -u smartdevops env SDO_DATA_DIR="\\$SDO_DATA_DIR"', text)


if __name__ == "__main__":
    unittest.main()

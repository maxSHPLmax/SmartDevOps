"""S5b (D55): a Cloudflare quick tunnel found on its own. Synthetic data only."""
import support  # noqa: F401
import json
import unittest
from datetime import timedelta

from smartdevops import collect_apps as ca
from smartdevops import collect_network as cn
from smartdevops import ports_helper as ph, run
from smartdevops.store import Store, iso

import test_network as tn
from test_network import NOW, CollectorBase, fake_exec, helper_data

TOKEN = "eyJhIjoiZmFrZS10b2tlbi1mb3ItdGVzdHMtb25seSJ9"
QUICK_SHOW = ("{ path=/usr/bin/cloudflared ; argv[]=/usr/bin/cloudflared --no-autoupdate tunnel --url http://localhost:7301 ; "
              "ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=0 ; code=(null) ; status=0/0 }\n")
NAMED_SHOW = "{ path=/usr/bin/cloudflared ; argv[]=/usr/bin/cloudflared --no-autoupdate tunnel run --token %s ; ignore_errors=no }\n" % TOKEN
LOG = ("INF Thank you for trying Cloudflare Tunnel.\n"
       "INF |  https://old-sample-words.trycloudflare.com  |\n"
       "INF Registered tunnel connection connIndex=0\n"
       "INF |  https://brave-sample-words-here.trycloudflare.com  |\n"
       "INF see https://www.cloudflare.com/website-terms/\n")


def quick_exec(show=QUICK_SHOW, log=LOG, log_rc=0, calls=None):
    def ex(argv, timeout):
        if calls is not None:
            calls.append(tuple(argv))
        if argv[:2] == ["/usr/bin/systemctl", "show"]:
            return 0, show.encode(), b""
        if argv[0] == "/usr/bin/journalctl":
            return log_rc, log.encode(), b""
        return fake_exec(argv, timeout)
    return ex


class ParseTests(unittest.TestCase):
    def test_quick_tunnel_forms(self):
        want = {"scheme": "http", "port": 7301, "service": "http://localhost:7301"}
        self.assertEqual(ph.parse_quick_tunnel(QUICK_SHOW), want)
        self.assertEqual(ph.parse_quick_tunnel("/usr/bin/cloudflared tunnel --url=http://localhost:7301\n"), want)
        self.assertEqual(ph.parse_quick_tunnel("/usr/bin/cloudflared tunnel --url http://127.0.0.1:5000")["port"], 5000)

    def test_not_a_quick_tunnel(self):
        for text in (NAMED_SHOW, "/usr/bin/cloudflared tunnel --config /etc/cloudflared/config.yml run",
                     "/usr/bin/cloudflared tunnel --url http://192.0.2.10:5000",     # not on this Pi
                     "/usr/bin/cloudflared tunnel --token=%s --url http://localhost:1" % TOKEN,
                     "/usr/bin/other tunnel --url http://localhost:5000", "", "garbage"):
            self.assertIsNone(ph.parse_quick_tunnel(text), text)

    def test_last_address_wins_and_lookalikes_ignored(self):
        self.assertEqual(ph.quick_address(LOG), "https://brave-sample-words-here.trycloudflare.com")
        self.assertIsNone(ph.quick_address("https://x.trycloudflare.com.evil.example\nhttps://trycloudflare.com\n"))
        self.assertIsNone(ph.quick_address(""))


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_allow_list_entries_fixed(self):
        self.assertEqual(run.HELPER_ALLOWED["quick-tunnel-cmd"].argv,
                         ("/usr/bin/systemctl", "show", "-p", "ExecStart", "--value", "cloudflared.service"))
        self.assertEqual(run.HELPER_ALLOWED["quick-tunnel-log"].argv[:3], ("/usr/bin/journalctl", "-u", "cloudflared.service"))
        for name in ("quick-tunnel-cmd", "quick-tunnel-log"):
            self.assertEqual(run.HELPER_ALLOWED[name].max_extra, 0)
            self.assertNotIn(name, run.ALLOWED)

    def test_only_the_two_new_commands_run(self):
        calls = []
        helper_data(self.tmp.path, exec_fn=quick_exec(calls=calls))
        progs = {c[:2] for c in calls}
        self.assertEqual(progs, {("/usr/bin/ss", "-ltunpH"), ("/usr/bin/ss", "-tnpH"), ("/usr/bin/tailscale", "serve"),
                                 ("/usr/bin/systemctl", "show"), ("/usr/bin/journalctl", "-u")})

    def test_quick_tunnel_written(self):
        data = helper_data(self.tmp.path, exec_fn=quick_exec())
        self.assertEqual(data["quick_tunnel"], {"scheme": "http", "port": 7301, "service": "http://localhost:7301", "ok": True,
                                                "address": "https://brave-sample-words-here.trycloudflare.com", "address_ok": True})
        self.assertEqual(data["errors"], [])

    def test_named_tunnel_token_never_kept_and_journal_not_read(self):
        calls = []
        data = helper_data(self.tmp.path, exec_fn=quick_exec(show=NAMED_SHOW, calls=calls))
        self.assertIsNone(data["quick_tunnel"])
        self.assertNotIn(TOKEN, json.dumps(data))
        self.assertFalse(any(c[0] == "/usr/bin/journalctl" for c in calls))

    def test_failures_are_not_fatal(self):
        data = helper_data(self.tmp.path, exec_fn=quick_exec(log_rc=1))
        self.assertEqual((data["quick_tunnel"]["port"], data["quick_tunnel"]["address"], data["quick_tunnel"]["address_ok"]), (7301, None, False))

        def broken(argv, timeout):
            if argv[:2] == ["/usr/bin/systemctl", "show"]:
                return 1, b"", b"failed"
            return fake_exec(argv, timeout)
        data = helper_data(self.tmp.path, exec_fn=broken)
        self.assertFalse(data["quick_tunnel"]["ok"])
        self.assertEqual(data["errors"], ["quick-tunnel-cmd exited 1"])
        self.assertIsNotNone(data["sockets"])
        self.assertIsNotNone(data["connections"])


class CollectorTests(CollectorBase):
    def write(self, **kw):
        self.write_ports(helper_data(self.tmp.path, exec_fn=quick_exec(**kw)))

    def later(self, hours):
        self.clock.t = NOW + timedelta(hours=hours)

    def test_entry_warning_and_counts(self):
        self.write()
        self.col.run_once()
        v = self.view()
        q = self.entries()["quick:7301"]
        self.assertEqual((q["kind"], q["reach"], q["app"], q["target"], q["level"]),
                         ("quick", "public", "app-three", "http://localhost:7301", "warn"))
        self.assertEqual(q["entry"], "https://brave-sample-words-here.trycloudflare.com")
        self.assertEqual(q["answer"], self.entries()["route:grades.example.org"]["answer"])   # same port, same check
        self.assertNotIn((7301, "https://brave-sample-words-here.trycloudflare.com"), self.gets)   # never called
        self.assertEqual((v["counts"]["quick"], v["counts"]["public"]), (1, 6))
        items = [i for i in cn.attention(v) if "quick tunnel" in i["title"]]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["level"], "warn")
        self.assertIn("public without Cloudflare login", items[0]["title"])

    def test_tunnel_already_running_is_baseline_and_address_change_is_not_new(self):
        s5 = helper_data(self.tmp.path)
        del s5["quick_tunnel"]                           # a ports file written by the S5 helper
        self.write_ports(s5)
        self.col.run_once()
        self.later(1)
        self.write()
        self.col.run_once()                              # first S5b reading: baseline for the quick tunnel
        self.assertFalse(self.entries()["quick:7301"]["new"])
        self.later(2)
        self.write(log=LOG + "INF |  https://other-sample-words.trycloudflare.com  |\n")
        self.col.run_once()
        q = self.entries()["quick:7301"]
        self.assertFalse(q["new"])
        self.assertEqual(q["address"], "https://other-sample-words.trycloudflare.com")
        self.assertEqual(self.view()["counts"]["public_new"], 0)

    def test_new_quick_tunnel_after_baseline_is_new(self):
        self.write(show="")
        self.col.run_once()
        self.later(1)
        self.write()
        self.col.run_once()
        self.assertTrue(self.entries()["quick:7301"]["new"])

    def test_failed_reads_carry_entry_and_address(self):
        self.write()
        self.col.run_once()
        self.later(1)
        self.write(log_rc=1)
        self.col.run_once()
        self.assertEqual(self.entries()["quick:7301"]["address"], "https://brave-sample-words-here.trycloudflare.com")

        def broken(argv, timeout):
            return (1, b"", b"") if argv[:2] == ["/usr/bin/systemctl", "show"] else fake_exec(argv, timeout)
        self.later(2)
        self.write_ports(helper_data(self.tmp.path, exec_fn=broken))
        self.col.run_once()
        q = self.entries()["quick:7301"]
        self.assertFalse(q.get("gone"))
        self.assertFalse(q["new"])

    def test_address_not_in_journal(self):
        self.write(log="INF nothing here\n")
        self.col.run_once()
        q = self.entries()["quick:7301"]
        self.assertIsNone(q["address"])
        self.assertEqual(q["entry"], "random address on trycloudflare.com")

    def test_quick_tunnel_to_a_lan_port_bypasses_it(self):
        self.write(show="/usr/bin/cloudflared tunnel --url http://localhost:7201\n")
        self.col.run_once()
        self.assertEqual(self.entries()["lan:tcp:7201"]["level"], "bad")

    def test_address_not_in_samples(self):
        self.write()
        self.col.run_once()
        conn = self.store.open()
        rows = conn.execute("SELECT metric FROM sample").fetchall()
        conn.close()
        self.assertFalse(any("trycloudflare" in r[0] for r in rows))


class HostRowTests(unittest.TestCase):
    def test_host_row_note(self):
        tmp = support.TempDir()
        try:
            store = Store(tmp.path / "s.sqlite3")
            store.setup()
            ports = tmp.path / "ports.json"
            ports.write_text(json.dumps({**helper_data(tmp.path, exec_fn=quick_exec()), "written_at": iso(NOW)}), encoding="utf-8")

            def host_exec(argv, timeout):
                if argv[1] == "show":
                    return 0, b"Id=cloudflared.service\nLoadState=loaded\nActiveState=active\nSubState=running\n", b""
                return 0, b"cloudflared\t2026.11.0\n", b""
            col = ca.AppsCollector(store, run.Runner(run.ALLOWED, host_exec), own_units=("app-three",),
                                   apps_file=tmp.path / "none.json", conf_file=tmp.path / "none.conf",
                                   ports_file=ports, http_get=lambda p, path, t: 200, now=lambda: NOW)
            col.run_once()
            host = {x["unit"]: x for x in ca.apps_view(store, now=NOW)["snapshot"]["host"]}["cloudflared.service"]
            self.assertEqual(host["note"], "quick tunnel to port 7301 · 4 routes declared · tunnel state unknown")
        finally:
            tmp.cleanup()

    def test_reached_at_tag_and_used_by(self):
        """D57: the app behind the quick tunnel is public in Reached at and listed under "used by"."""
        tmp = support.TempDir()
        try:
            store = Store(tmp.path / "s.sqlite3")
            store.setup()
            services = {"units": [{"unit": "app-three.service", "name": "app-three", "active": "active", "since": iso(NOW), "restarts": 0,
                                   "listens": [{"proto": "tcp", "address": "127.0.0.1", "port": 7301, "scope": "localhost"}]}],
                        "timers": []}
            conn = store.open()
            conn.execute("INSERT INTO snapshot (taken_at, kind, json) VALUES (?, 'services', ?)", (iso(NOW), json.dumps(services)))
            conn.commit()
            conn.close()
            ports = tmp.path / "ports.json"

            def collect(log):
                data = helper_data(tmp.path, network_conf=None, exec_fn=quick_exec(log=log))
                ports.write_text(json.dumps({**data, "written_at": iso(NOW)}), encoding="utf-8")

                def host_exec(argv, timeout):
                    if argv[1] == "show":
                        return 0, b"Id=cloudflared.service\nLoadState=loaded\nActiveState=active\nSubState=running\n", b""
                    return 0, b"cloudflared\t2026.11.0\n", b""
                ca.AppsCollector(store, run.Runner(run.ALLOWED, host_exec), own_units=("app-three",),
                                 apps_file=tmp.path / "none.json", conf_file=tmp.path / "none.conf",
                                 ports_file=ports, http_get=lambda p, path, t: 200, now=lambda: NOW).run_once()
                return ca.apps_view(store, now=NOW)["snapshot"]

            snap = collect(LOG)
            app = snap["apps"][0]
            quick = [p for p in app["reached"] if p.get("via") == "quick"]
            self.assertEqual(quick, [{"proto": "https", "address": "brave-sample-words-here.trycloudflare.com", "port": 7301,
                                      "scope": "public", "via": "quick"}])
            self.assertTrue(app["public"])
            self.assertFalse(any(p.get("via") == "cloudflare" for p in app["reached"]))      # no routes declared
            host = {x["unit"]: x for x in snap["host"]}
            self.assertEqual(host["cloudflared.service"]["used_by"], ["app-three"])
            self.assertEqual(host["cloudflared.service"]["note"], "quick tunnel to port 7301 · no routes declared (network.conf) · tunnel state unknown")
            self.assertNotIn("app-three", host.get("tailscaled.service", {}).get("used_by", []))
            # address not in the journal: still public, with a placeholder
            snap = collect("INF nothing\n")
            self.assertIn({"proto": "https", "address": "random address", "port": 7301, "scope": "public", "via": "quick"},
                          snap["apps"][0]["reached"])
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()

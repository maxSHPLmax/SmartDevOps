import support  # noqa: F401
import json
import unittest

from smartdevops import auth, config, web
from smartdevops.store import Store

PW = "correct horse battery"


def make_app(tmp, secure=True):
    cfg = config.load({"SDO_DATA_DIR": str(tmp.path), "SDO_WEB_DIR": str(support.ROOT / "web"),
                       "SDO_SECURE_COOKIE": "1" if secure else "0"})
    store = Store(cfg.db_path)
    store.setup()
    a = auth.Auth(store)
    a.set_password(PW, iterations=1000)
    return web.App(cfg, a)


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = support.TempDir()
        self.app = make_app(self.tmp)
        self.app.get("/api/secretish", lambda r: (200, {"API_TOKEN": "abc123", "url": "https://u:p@h/x"}))
        self.live = support.LiveServer(self.app)

    def tearDown(self):
        self.live.stop()
        self.tmp.cleanup()

    def sign_in(self, pw=PW):
        r, raw = self.live.request("POST", "/api/signin", {"password": pw})
        cookie = r.getheader("Set-Cookie") or ""
        return r, json.loads(raw or b"{}"), cookie.split(";")[0]

    def test_security_headers_on_every_response(self):
        for method, path in [("GET", "/signin"), ("GET", "/api/health"), ("GET", "/"), ("GET", "/nope"),
                             ("GET", "/static/app.css"), ("GET", "/api/me")]:
            r, _ = self.live.request(method, path)
            csp = r.getheader("Content-Security-Policy") or ""
            self.assertIn("default-src 'self'", csp, path)
            self.assertIn("frame-ancestors 'none'", csp, path)
            self.assertNotIn("unsafe-inline", csp, path)
            self.assertEqual(r.getheader("X-Content-Type-Options"), "nosniff", path)
            self.assertEqual(r.getheader("Referrer-Policy"), "no-referrer", path)

    def test_signed_out_is_refused_everywhere_but_health_and_signin(self):
        r, raw = self.live.request("GET", "/api/health")
        self.assertEqual(r.status, 200)
        self.assertEqual(set(json.loads(raw)), {"ok", "version"})
        r, _ = self.live.request("GET", "/signin")
        self.assertEqual(r.status, 200)
        r, _ = self.live.request("GET", "/")
        self.assertEqual(r.status, 303)
        self.assertEqual(r.getheader("Location"), "/signin")
        for path in ("/api/me", "/api/secretish"):
            r, _ = self.live.request("GET", path)
            self.assertEqual(r.status, 401, path)

    def test_sign_in_cookie_flags_and_access(self):
        r, data, cookie = self.sign_in()
        self.assertEqual(r.status, 200)
        flags = r.getheader("Set-Cookie")
        for f in ("HttpOnly", "Secure", "SameSite=Strict", "Max-Age=%d" % (14 * 86400)):
            self.assertIn(f, flags)
        r, _ = self.live.request("GET", "/", cookie=cookie)
        self.assertEqual(r.status, 200)
        r, raw = self.live.request("GET", "/api/me", cookie=cookie)
        self.assertEqual(r.status, 200)
        r, _ = self.live.request("GET", "/signin", cookie=cookie)
        self.assertEqual(r.status, 303)

    def test_wrong_password_and_lockout(self):
        for _ in range(4):
            r, data, _ = self.sign_in("wrong wrong wrong")
            self.assertEqual(r.status, 401)
        r, data, _ = self.sign_in("wrong wrong wrong")
        self.assertEqual(r.status, 429)
        self.assertEqual(data["error"], "locked")
        r, data, _ = self.sign_in(PW)
        self.assertEqual(r.status, 429)

    def test_sign_out_ends_session(self):
        _, _, cookie = self.sign_in()
        r, _ = self.live.request("POST", "/api/signout", {}, cookie=cookie)
        self.assertEqual(r.status, 200)
        r, _ = self.live.request("GET", "/api/me", cookie=cookie)
        self.assertEqual(r.status, 401)

    def test_post_needs_json(self):
        r, _ = self.live.request("POST", "/api/signin", None, headers={"Content-Type": "text/plain"})
        self.assertEqual(r.status, 415)

    def test_api_output_is_masked(self):
        _, _, cookie = self.sign_in()
        r, raw = self.live.request("GET", "/api/secretish", cookie=cookie)
        data = json.loads(raw)
        self.assertEqual(data["API_TOKEN"], "***")
        self.assertNotIn("u:p@", data["url"])

    def test_static_rejects_traversal(self):
        for p in ("/static/../server/smartdevops/auth.py", "/static/%2e%2e/x", "/static/.hidden"):
            r, _ = self.live.request("GET", p)
            self.assertEqual(r.status, 404, p)

    def test_non_loopback_host_refused(self):
        with self.assertRaises(config.ConfigError):
            config.load({"SDO_HOST": "0.0.0.0"})


if __name__ == "__main__":
    unittest.main()

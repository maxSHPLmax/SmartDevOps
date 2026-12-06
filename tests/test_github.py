"""PROJ-1 (D133): the GitHub reader's one call. A fake opener everywhere: no test touches the network."""
import support  # noqa: F401
import base64
import io
import json
import socket
import unittest
import urllib.error
import urllib.request
from datetime import timezone
from urllib.parse import urlsplit

from smartdevops import github

TOKEN = "gh" + "p_SECRETtoken0123456789abcdefghijklmnop"       # built here so no token-shaped literal sits in the repository


class Resp:
    def __init__(self, status=200, body=b"{}", headers=None):
        self.status = status
        self.headers = headers or {}
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode()

    def read(self, n=-1):
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def b64file(text, sha="s1"):
    return {"type": "file", "encoding": "base64", "sha": sha, "content": base64.b64encode(text.encode()).decode()}


class FakeGitHub:
    """An opener that answers from a table of paths (with query) and records every request it sees."""

    def __init__(self):
        self.routes = {}
        self.calls = []                 # (method, host, path-with-query, headers)

    def add(self, path, data=None, status=200, headers=None, etag=None, error=None):
        self.routes[path] = {"data": data, "status": status, "headers": dict(headers or {}), "etag": etag, "error": error}
        return self

    def open(self, req, timeout=None):
        parts = urlsplit(req.full_url)
        path = parts.path + ("?" + parts.query if parts.query else "")
        self.calls.append((req.get_method(), parts.netloc, path, {k.lower(): v for k, v in req.header_items()}, timeout))
        route = self.routes.get(path)
        if route is None:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}"))
        if route["error"] is not None:
            raise route["error"]
        if route["etag"] and req.get_header("If-none-match") == route["etag"]:
            raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", {**route["headers"], "ETag": route["etag"]}, io.BytesIO(b""))
        hdr = dict(route["headers"])
        if route["etag"]:
            hdr["ETag"] = route["etag"]
        if route["status"] >= 400:
            raise urllib.error.HTTPError(req.full_url, route["status"], "x", hdr, io.BytesIO(b"{}"))
        return Resp(route["status"], route["data"], hdr)


class CallTests(unittest.TestCase):
    def test_get_only_to_the_fixed_host_with_fixed_headers(self):
        fake = FakeGitHub().add("/user/repos?per_page=100", [])
        r = github.get("/user/repos?per_page=100", TOKEN, "etag-1", fake)
        self.assertTrue(r.ok)
        method, host, path, hdr, timeout = fake.calls[0]
        self.assertEqual((method, host, path, timeout), ("GET", "api.github.com", "/user/repos?per_page=100", 5.0))
        self.assertEqual(hdr["user-agent"], "SmartDevOps")
        self.assertEqual(hdr["accept"], "application/vnd.github+json")
        self.assertEqual(hdr["authorization"], "Bearer " + TOKEN)
        self.assertEqual(hdr["if-none-match"], "etag-1")

    def test_no_token_no_authorization_header(self):
        fake = FakeGitHub().add("/users/someone/repos", [])
        github.get("/users/someone/repos", "", None, fake)
        self.assertNotIn("authorization", fake.calls[0][3])
        self.assertNotIn("if-none-match", fake.calls[0][3])

    def test_anything_but_a_plain_path_is_refused_without_a_call(self):
        fake = FakeGitHub()
        for bad in ("https://evil.example/x", "//evil.example/x", "user/repos", "", "/a b", "/x\r\nHost: evil", None):
            r = github.get(bad, TOKEN, None, fake)
            self.assertTrue(r.error.startswith("refused"), bad)
        self.assertEqual(fake.calls, [])

    def test_the_code_has_no_method_but_get_and_no_other_host(self):
        text = (support.ROOT / "server" / "smartdevops" / "github.py").read_text(encoding="utf-8")
        self.assertIn('method="GET"', text)
        for word in ('"POST"', '"PUT"', '"PATCH"', '"DELETE"'):
            self.assertNotIn(word, text)
        import re
        self.assertIsNone(re.search(r"Request\([^)]*data", text))     # no body is ever sent
        self.assertEqual(github.HOST, "api.github.com")
        self.assertEqual(github.BASE, "https://api.github.com")

    def test_a_redirect_is_not_followed(self):
        self.assertIsNone(github._NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/"))
        seen = []
        real = urllib.request.build_opener
        urllib.request.build_opener = lambda *h: (seen.extend(h) or FakeGitHub().add("/x", {}))
        try:
            github.get("/x", "", None)
        finally:
            urllib.request.build_opener = real
        self.assertIn(github._NoRedirect, seen)


class ReasonTests(unittest.TestCase):
    def one(self, error=None, status=200, headers=None, data=None, tz=timezone.utc):
        fake = FakeGitHub().add("/x", data, status=status, headers=headers, error=error)
        return github.get("/x", TOKEN, None, fake, tz=tz)

    def test_short_reasons_without_url_or_token(self):
        cases = [
            (dict(status=401), "HTTP 401"), (dict(status=404), "HTTP 404"), (dict(status=500), "HTTP 500"), (dict(status=403), "HTTP 403"),
            (dict(error=TimeoutError()), "timeout"), (dict(error=urllib.error.URLError(socket.timeout("timed out"))), "timeout"),
            (dict(error=urllib.error.URLError("Name or service not known")), "no network"), (dict(error=OSError("boom")), "no network"),
        ]
        for kw, want in cases:
            r = self.one(**kw)
            self.assertEqual(r.error, want, kw)
            for secret in (TOKEN, "api.github.com", "/x"):
                self.assertNotIn(secret, r.error)

    def test_rate_limit_has_the_reset_time(self):
        for code in (403, 429):
            r = self.one(status=code, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1796567400"})
            self.assertTrue(r.rate_limited)
            self.assertEqual(r.reset, 1796567400)
            from datetime import datetime
            at = datetime.fromtimestamp(1796567400, timezone.utc).strftime("%H:%M")
            self.assertEqual(r.error, "HTTP %d rate limit, resets %s" % (code, at))

    def test_403_with_requests_left_is_not_a_rate_limit(self):
        r = self.one(status=403, headers={"X-RateLimit-Remaining": "12", "X-RateLimit-Reset": "1796567400"})
        self.assertFalse(r.rate_limited)
        self.assertEqual(r.error, "HTTP 403")

    def test_not_modified_keeps_the_etag(self):
        fake = FakeGitHub().add("/x", {"a": 1}, etag='"abc"')
        r = github.get("/x", "", '"abc"', fake)
        self.assertTrue(r.not_modified)
        self.assertEqual(r.etag, '"abc"')
        self.assertEqual(r.error, "")

    def test_too_large_and_not_json(self):
        fake = FakeGitHub()
        fake.routes["/big"] = {"data": None, "status": 200, "headers": {}, "etag": None, "error": None}
        fake.open = lambda req, timeout=None: Resp(200, b"x" * (github.READ_LIMIT + 5))
        self.assertEqual(github.get("/big", "", None, fake).error, "answer too large")
        fake.open = lambda req, timeout=None: Resp(200, b"<html>")
        self.assertEqual(github.get("/x", "", None, fake).error, "not JSON")

    def test_next_page_only_on_the_own_host(self):
        good = '<https://api.github.com/user/repos?page=2>; rel="next", <https://api.github.com/user/repos?page=9>; rel="last"'
        evil = '<https://evil.example/user/repos?page=2>; rel="next"'
        self.assertEqual(github._next_path(good), "/user/repos?page=2")
        self.assertIsNone(github._next_path(evil))
        self.assertIsNone(github._next_path(None))


class FileTextTests(unittest.TestCase):
    def test_decoded_and_cut(self):
        r = github.Reply(status=200, data=b64file("héllo\n" * 20000, "sha9"))
        text, sha = github.file_text(r, 100)
        self.assertEqual(sha, "sha9")
        self.assertLessEqual(len(text.encode()), 100)

    def test_not_a_file(self):
        self.assertIsNone(github.file_text(github.Reply(status=200, data=[{"type": "file"}])))
        self.assertIsNone(github.file_text(github.Reply(status=404)))
        self.assertIsNone(github.file_text(github.Reply(status=200, data={"type": "dir"})))


if __name__ == "__main__":
    unittest.main()

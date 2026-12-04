"""HTTP server: the page shell, the sign-in, static files and the JSON API.

Binds to loopback only (config.py refuses anything else); the tailnet reaches it through
`tailscale serve`. Every response carries the security headers below. Request logs hold the
method, path and status only.
"""
from __future__ import annotations

import json
import logging
import mimetypes
import re
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from . import version
from .auth import SESSION_DAYS, Auth
from .config import Config
from .mask import mask_obj

log = logging.getLogger("smartdevops.web")

COOKIE = "sdo_session"
MAX_BODY = 4096
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
STATIC_NAME = re.compile(r"^[a-z0-9][a-z0-9_\-]*(\.[a-z0-9]+)+$")
TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".html": "text/html; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
         ".ico": "image/x-icon", ".webmanifest": "application/manifest+json"}

Handler = Callable[["Request"], tuple[int, object]]


class Request:
    def __init__(self, handler: "RequestHandler", body: object = None):
        self.h = handler
        self.body = body
        self.path = urlsplit(handler.path).path


class App:
    """Routes for the JSON API. Later units register theirs with `get` and `post`."""

    def __init__(self, config: Config, auth: Auth):
        self.config = config
        self.auth = auth
        self.routes: dict[tuple[str, str], tuple[Handler, bool]] = {}
        self.mcp = None          # AG-2: an mcp.Server; /mcp uses agent tokens, never the sign-in cookie
        self.get("/api/health", lambda r: (200, {"ok": True, "version": version()}), public=True)
        self.get("/api/me", lambda r: (200, {"signed_in": True, "version": version()}))

    def get(self, path: str, fn: Handler, public: bool = False) -> None:
        self.routes[("GET", path)] = (fn, public)

    def post(self, path: str, fn: Handler, public: bool = False) -> None:
        self.routes[("POST", path)] = (fn, public)

    def server(self) -> ThreadingHTTPServer:
        app = self

        class Bound(RequestHandler):
            pass

        Bound.app = app
        srv = ThreadingHTTPServer((self.config.host, self.config.port), Bound)
        srv.daemon_threads = True
        return srv


class Raw:
    """A non-JSON answer from a route (AG-1: the handbook file). The route masks its own content."""

    def __init__(self, body: bytes, ctype: str, headers: dict | None = None):
        self.body, self.ctype, self.headers = body, ctype, headers or {}


class RequestHandler(BaseHTTPRequestHandler):
    app: App
    server_version = "SmartDevOps"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    # ---- plumbing -------------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:  # noqa: N802 (http.server API)
        return  # replaced by _log, which never logs bodies, cookies or query strings

    def _log(self, status: int) -> None:
        log.info("%s %s %d", self.command, urlsplit(self.path).path[:200], status)

    def _headers(self, status: int, ctype: str, length: int, extra: dict | None = None) -> None:
        self.send_response(status)
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            if isinstance(v, list):
                for item in v:
                    self.send_header(k, item)
            else:
                self.send_header(k, v)
        self.end_headers()
        self._log(status)

    def send_json(self, status: int, data: object, extra: dict | None = None) -> None:
        body = json.dumps(mask_obj(data), separators=(",", ":")).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8", len(body), extra)
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_file(self, path: Path) -> None:
        try:
            body = path.read_bytes()
        except OSError:
            return self.send_json(404, {"error": "not found"})
        ctype = TYPES.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self._headers(200, ctype, len(body))
        if self.command != "HEAD":
            self.wfile.write(body)

    def redirect(self, location: str) -> None:
        self._headers(303, "text/plain; charset=utf-8", 0, {"Location": location})

    def token(self) -> str | None:
        raw = self.headers.get("Cookie")
        if not raw:
            return None
        try:
            c = SimpleCookie()
            c.load(raw)
        except CookieError:
            return None
        m = c.get(COOKIE)
        return m.value if m else None

    def signed_in(self) -> bool:
        return self.app.auth.check(self.token())

    def cookie(self, token: str, max_age: int) -> str:
        parts = ["%s=%s" % (COOKIE, token), "Path=/", "HttpOnly", "SameSite=Strict", "Max-Age=%d" % max_age]
        if self.app.config.secure_cookie:
            parts.append("Secure")
        return "; ".join(parts)

    # ---- methods --------------------------------------------------------------
    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path.startswith("/api/"):
            return self._api("GET", path, None)
        if path == "/mcp":       # AG-2: no event stream is offered (POST only)
            return self.send_json(405, {"error": "POST only"}, {"Allow": "POST"})
        if path.startswith("/static/"):
            name = path[len("/static/"):]
            if not STATIC_NAME.match(name):
                return self.send_json(404, {"error": "not found"})
            return self.send_file(self.app.config.web_dir / name)
        if path == "/signin":
            if self.signed_in():
                return self.redirect("/")
            return self.send_file(self.app.config.web_dir / "signin.html")
        if path == "/":
            if not self.signed_in():
                return self.redirect("/signin")
            return self.send_file(self.app.config.web_dir / "index.html")
        return self.send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            # Forces a CORS preflight for any cross-site attempt; with SameSite=Strict this closes CSRF.
            return self.send_json(415, {"error": "JSON only"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            return self.send_json(413, {"error": "body too large"})
        raw = self.rfile.read(length) if length else b""
        if path == "/mcp":
            return self._mcp(raw)
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            return self.send_json(400, {"error": "bad JSON"})
        if path == "/api/signin":
            return self._sign_in(body)
        if path == "/api/signout":
            self.app.auth.sign_out(self.token())
            return self.send_json(200, {"ok": True}, {"Set-Cookie": self.cookie("", 0)})
        return self._api("POST", path, body)

    def _sign_in(self, body: object) -> None:
        password = body.get("password") if isinstance(body, dict) else None
        token, reason = self.app.auth.sign_in(password if isinstance(password, str) else "")
        if token:
            return self.send_json(200, {"ok": True}, {"Set-Cookie": self.cookie(token, SESSION_DAYS * 86400)})
        if reason.startswith("locked:"):
            secs = int(reason.split(":")[1])
            return self.send_json(429, {"error": "locked", "seconds": secs}, {"Retry-After": str(secs)})
        if reason == "no-password":
            return self.send_json(409, {"error": "no-password"})
        return self.send_json(401, {"error": "wrong"})

    def _mcp(self, raw: bytes) -> None:
        """AG-2 (D86, D89): agent tokens only; the session cookie is never looked at here."""
        if self.app.mcp is None:
            return self.send_json(404, {"error": "not found"})
        try:
            status, body, extra = self.app.mcp.handle(raw, self.headers)
        except Exception:  # never leak a traceback to an agent
            log.exception("error in POST /mcp")
            status, body, extra = 500, {"jsonrpc": "2.0", "id": None, "error": {"code": -32603, "message": "internal error"}}, {}
        if body is None:
            self._headers(status, "application/json; charset=utf-8", 0, extra)
            return
        self.send_json(status, body, extra)

    def _api(self, method: str, path: str, body: object) -> None:
        route = self.app.routes.get((method, path))
        if route is None:
            return self.send_json(404, {"error": "not found"})
        fn, public = route
        if not public and not self.signed_in():
            return self.send_json(401, {"error": "sign in"})
        try:
            status, data = fn(Request(self, body))
        except Exception:  # never leak a traceback to the page
            log.exception("error in %s %s", method, path)
            status, data = 500, {"error": "internal error"}
        if isinstance(data, Raw):
            self._headers(status, data.ctype, len(data.body), data.headers)
            if self.command != "HEAD":
                self.wfile.write(data.body)
            return
        self.send_json(status, data)


__all__ = ["App", "Raw", "Request", "RequestHandler", "COOKIE", "SECURITY_HEADERS", "HTTPStatus"]

"""PROJ-1 (D133): the board's second outbound call. One function, GET only, `api.github.com` only.

The host is fixed in code and no other method exists. 5 s timeout, no redirects, at most 1 MiB read, a fixed
`Accept` and `User-Agent` (nothing about the owner or the Pi). The token travels only as a bearer header; errors
are kept as short reasons without the URL or the token. Tests inject a fake opener: nothing here is ever called
from a test with the real network.
"""
from __future__ import annotations

import base64
import binascii
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime

HOST = "api.github.com"
BASE = "https://" + HOST
TIMEOUT = 5.0
READ_LIMIT = 1024 * 1024
ACCEPT = "application/vnd.github+json"
USER_AGENT = "SmartDevOps"
_PATH = re.compile(r"^/(?!/)[A-Za-z0-9._~!$&'()*+,;=:@%/?-]*$")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


@dataclass
class Reply:
    """What one call came to. `error` is a short reason (never the URL or the token); empty on success or 304."""
    status: int = 0
    data: object = None
    etag: str | None = None
    error: str = ""
    reset: int | None = None            # epoch seconds, set when the rate limit is used up
    next_page: str | None = None        # path of the next page of a list
    headers: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == 200 and not self.error

    @property
    def not_modified(self) -> bool:
        return self.status == 304

    @property
    def missing(self) -> bool:
        return self.status == 404

    @property
    def rate_limited(self) -> bool:
        return self.reset is not None


def reset_text(epoch: int | None, tz=None) -> str:
    if epoch is None:
        return ""
    t = datetime.fromtimestamp(epoch, tz) if tz is not None else datetime.fromtimestamp(epoch)
    return t.strftime("%H:%M")


def _next_path(link: str | None) -> str | None:
    """The `rel="next"` target of a Link header, reduced to a path on our own host (anything else is dropped)."""
    for part in (link or "").split(","):
        m = re.match(r'\s*<([^>]+)>\s*;\s*rel="next"', part)
        if m and m.group(1).startswith(BASE + "/"):
            return m.group(1)[len(BASE):]
    return None


def get(path: str, token: str = "", etag: str | None = None, opener=None, tz=None) -> Reply:
    """GET https://api.github.com<path>. Never raises for network or HTTP trouble: the Reply says what happened."""
    if not _PATH.match(path or ""):
        return Reply(error="refused: not a plain path")
    headers = {"Accept": ACCEPT, "User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = "Bearer " + token
    if etag:
        headers["If-None-Match"] = etag
    req = urllib.request.Request(BASE + path, method="GET", headers=headers)
    opener = opener or urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=TIMEOUT) as r:
            status = r.status
            hdr = {k.lower(): v for k, v in r.headers.items()}
            body = r.read(READ_LIMIT + 1)
    except urllib.error.HTTPError as exc:
        hdr = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        if exc.code == 304:
            return Reply(status=304, etag=hdr.get("etag") or etag, headers=hdr)
        reply = Reply(status=exc.code, error="HTTP %d" % exc.code, headers=hdr)
        if exc.code in (403, 429) and hdr.get("x-ratelimit-remaining") == "0" and hdr.get("x-ratelimit-reset", "").isdigit():
            reply.reset = int(hdr["x-ratelimit-reset"])
            reply.error = "HTTP %d rate limit, resets %s" % (exc.code, reset_text(reply.reset, tz))
        return reply
    except TimeoutError:
        return Reply(error="timeout")
    except urllib.error.URLError as exc:
        return Reply(error="timeout" if "timed out" in str(exc.reason) else "no network")
    except OSError:
        return Reply(error="no network")
    if len(body) > READ_LIMIT:
        return Reply(status=status, error="answer too large")
    try:
        data = json.loads(body.decode("utf-8", "replace")) if body else None
    except ValueError:
        return Reply(status=status, error="not JSON")
    return Reply(status=status, data=data, etag=hdr.get("etag"), next_page=_next_path(hdr.get("link")), headers=hdr)


def file_text(reply: Reply, limit: int = 64 * 1024) -> tuple[str, str] | None:
    """(text, sha) of a `contents` answer for one file, cut at `limit` bytes; None when it is not a file."""
    d = reply.data
    if not isinstance(d, dict) or d.get("type") != "file" or d.get("encoding") != "base64":
        return None
    try:
        raw = base64.b64decode(d.get("content") or "")[:limit]
    except (binascii.Error, ValueError):
        return None
    return raw.decode("utf-8", "ignore"), str(d.get("sha") or "")

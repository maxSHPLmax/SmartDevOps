"""Shared test helpers. Importing this puts server/ on the path."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import http.client
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
FIXTURES = Path(__file__).resolve().parent / "fixtures"


class TempDir:
    def __init__(self):
        self.path = Path(tempfile.mkdtemp(prefix="sdo-test-"))

    def cleanup(self):
        shutil.rmtree(self.path, ignore_errors=True)


class LiveServer:
    """Runs the real HTTP server on a free loopback port in a thread."""

    def __init__(self, app):
        from dataclasses import replace
        app.config = replace(app.config, port=0)
        self.app = app
        self.srv = app.server()
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def request(self, method, path, body=None, cookie=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            hdrs.setdefault("Content-Type", "application/json")
        if cookie:
            hdrs["Cookie"] = cookie
        conn.request(method, path, body=data, headers=hdrs)
        r = conn.getresponse()
        raw = r.read()
        conn.close()
        return r, raw

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


def quiet_apps(store, tmp):
    """An apps collector that runs no real command and reads no real file (S4)."""
    from smartdevops import run
    from smartdevops.collect_apps import AppsCollector
    quiet = run.Runner(run.ALLOWED, lambda argv, timeout: (0, b"", b""))
    return AppsCollector(store, quiet, apps_file=tmp / "no-apps.json", conf_file=tmp / "no-apps.conf",
                         ports_file=tmp / "no-ports.json", http_get=lambda port, path, timeout: 200)

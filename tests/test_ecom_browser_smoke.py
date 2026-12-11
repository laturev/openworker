"""End-to-end browser smoke test — opt-in only.

`ECOMCLAW_BROWSER_SMOKE=1` launches a real browser (bundled Chromium when present,
otherwise a system Edge/Chrome) against a throwaway profile and drives one page. It is
not part of the default run: CI has no browser, and a test owning a window must never
decide a build.
"""

from __future__ import annotations

import http.server
import os
import socket
import threading
from pathlib import Path

import pytest

from coworker.ecom.browser import BrowserHost
from coworker.web import guard

pytestmark = pytest.mark.skipif(
    not os.environ.get("ECOMCLAW_BROWSER_SMOKE"),
    reason="set ECOMCLAW_BROWSER_SMOKE=1 to drive a real browser",
)


class _Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server API
        body = (
            b"<title>smoke</title><h1>Shop</h1>"
            b'<a href="/next">next</a>'
            b'<input name="q" placeholder="Search">'
            b"<button>Add</button>"
        )
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # noqa: A002 - http.server API
        pass


def test_the_host_opens_drives_and_survives(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "check_url", lambda url: None)  # the test's own loopback
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    host = BrowserHost("smoke", root=Path(tmp_path), headless=True)
    try:
        info = host.start()
        assert info["tabs"] and info["engine"]
        host.goto(f"http://localhost:{port}/")
        view = host.snapshot()
        assert "Shop" in view or "smoke" in view
        assert "[e1]" in view
        host.fill("e2", "speaker")
        host.click("e3")
        shot = host.screenshot(str(Path(tmp_path) / "shot.png"))
        assert Path(shot).stat().st_size > 0
        label = host.new_tab(f"http://localhost:{port}/next")
        assert label in {row["label"] for row in host.tabs()}
        assert host.hand_off()["handed_off"] is True
        assert host.take_back()["handed_off"] is False
    finally:
        host.stop(quit_browser=True)
        server.shutdown()

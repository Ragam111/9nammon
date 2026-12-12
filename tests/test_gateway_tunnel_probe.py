"""deploy/gateway/app_server.example.py: the tunnel probe in /healthz stays inside its timeout.

On the HP, urllib's Windows proxy lookup made the 0.5 s probe of cloudflared's /ready take
~32 s ("[healthz][warn] slow: 32.1 s (... rest 31.8 s)"), so it now uses http.client."""
from __future__ import annotations

import importlib.util
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from localserver import LocalHTTPServer

_spec = importlib.util.spec_from_file_location("app_server_example_tunnel", ROOT / "deploy" / "gateway" / "app_server.example.py")
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)


def _serve(status: int):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status if self.path == "/ready" else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = LocalHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class TunnelProbeTests(unittest.TestCase):
    def _probe(self, status):
        srv = _serve(status)
        try:
            return app._metrics_ready(f"127.0.0.1:{srv.server_address[1]}")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_ready_is_true(self):
        self.assertTrue(self._probe(200))

    def test_not_ready_is_false(self):
        self.assertFalse(self._probe(503))

    def test_closed_port_is_false(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.assertFalse(app._metrics_ready(f"127.0.0.1:{port}"))

    def test_bad_value_is_false(self):
        self.assertFalse(app._metrics_ready("127.0.0.1:notaport"))

    def test_never_uses_urllib(self):
        # urllib's proxy lookup is what stalled; the probe must not go through it.
        srv = _serve(200)
        try:
            with mock.patch.object(app.urllib.request, "urlopen", side_effect=AssertionError("urllib used")), \
                    mock.patch.object(app.urllib.request, "getproxies", side_effect=AssertionError("proxy lookup")):
                self.assertTrue(app._metrics_ready(f"127.0.0.1:{srv.server_address[1]}"))
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()

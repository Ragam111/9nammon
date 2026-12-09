"""tests/localserver.py: a test server never shares its port with another listener."""
from __future__ import annotations

import http.client
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from localserver import EXCLUSIVE_BIND, LocalHTTPServer  # noqa: E402


class _Ok(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


class LocalServerTests(unittest.TestCase):
    def test_serves_on_a_port_the_os_picks(self):
        httpd = LocalHTTPServer(("127.0.0.1", 0), _Ok)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            port = httpd.server_address[1]
            self.assertGreater(port, 0)
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/")
            resp = conn.getresponse()
            self.assertEqual((resp.status, resp.read()), (200, b"ok"))
            conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_cannot_bind_a_port_another_server_listens_on(self):
        first = ThreadingHTTPServer(("127.0.0.1", 0), _Ok)
        try:
            with self.assertRaises(OSError):
                LocalHTTPServer(("127.0.0.1", first.server_address[1]), _Ok).server_close()
        finally:
            first.server_close()

    @unittest.skipUnless(os.name == "nt", "the shared-port bind is Windows behaviour")
    def test_windows_plain_server_can_share_a_listening_port(self):
        """The cause LocalHTTPServer guards against: on Windows, SO_REUSEADDR lets a second
        plain ThreadingHTTPServer bind a port that is already listening."""
        self.assertTrue(EXCLUSIVE_BIND)
        first = ThreadingHTTPServer(("127.0.0.1", 0), _Ok)
        try:
            second = ThreadingHTTPServer(("127.0.0.1", first.server_address[1]), _Ok)
            second.server_close()
        finally:
            first.server_close()


if __name__ == "__main__":
    unittest.main()

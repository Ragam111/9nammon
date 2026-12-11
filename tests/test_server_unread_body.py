"""A POST answered before its body is read (403 Origin, 401 no token, 404 PUT ...)
must still be read off the socket before the server closes it. Bodies over DRAIN_MAX_BYTES
(such as a 400 too big) are deliberately not drained.

Closing a TCP socket that has unread received bytes sends RST instead of FIN (Windows and
Linux both). The client then sees ConnectionResetError / [WinError 10054] or 10053 where it
expected the 403, as on the Windows CI job. The gateway drains for the same reason (#305).
"""

import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from localserver import LocalHTTPServer  # noqa: E402

import server  # noqa: E402


class UnreadBodyIsDrainedTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.handler = server.make_handler(Path(self._tmp.name), None)
        self.unread = []
        unread = self.unread

        class Probe(self.handler):
            def finish(self):
                # What a close() now would leave in the kernel: any byte here means RST.
                # Linux still hands the client the 403 before the RST, Windows does not,
                # so this is the check that fails on every platform.
                self.connection.setblocking(False)
                try:
                    unread.append(len(self.connection.recv(65536, socket.MSG_PEEK)))
                except (BlockingIOError, InterruptedError):
                    unread.append(0)
                except OSError:
                    unread.append(-1)
                finally:
                    self.connection.setblocking(True)
                super().finish()

        self.httpd = LocalHTTPServer(("127.0.0.1", 0), Probe)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self._tmp.cleanup()

    def _raw(self, method, path, headers, body):
        """Send head and body in one write, then read until the server closes.
        Returns (response bytes, how it closed: "fin" or the reset error)."""
        head = f"{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
        head += "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        head += f"Content-Length: {len(body)}\r\n\r\n"
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        got = b""
        try:
            sock.sendall(head.encode("ascii") + body)
            # A client that reads late (a busy CI runner) finds the RST already there.
            time.sleep(0.2)
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    return got, "fin"
                got += chunk
        except (ConnectionResetError, ConnectionAbortedError) as exc:
            return got, type(exc).__name__
        finally:
            sock.close()

    def _assert_answered_then_closed(self, method, path, headers, status, body=None):
        body = body if body is not None else b'{"text": "' + b"x" * 200_000 + b'"}'
        raw, closed = self._raw(method, path, headers, body)
        self.assertEqual(self.unread, [0], "request body left unread when the server closed")
        self.assertEqual(closed, "fin", (raw[:200], closed))
        self.assertTrue(raw.startswith(f"HTTP/1.0 {status} ".encode()), raw[:200])

    def test_cross_origin_post_403(self):
        self._assert_answered_then_closed(
            "POST", "/api/todos", {"Origin": "https://evil.example",
                                   "Content-Type": "application/json"}, 403)

    def test_post_without_token_401(self):
        self._assert_answered_then_closed(
            "POST", "/api/todos", {"Content-Type": "application/json"}, 401)

    def test_unused_write_method_404(self):
        self._assert_answered_then_closed(
            "PUT", "/api/todos", {"X-Auth-Token": self.handler.session_token}, 404)

    def test_body_read_by_the_route_still_closes_cleanly(self):
        self._assert_answered_then_closed(
            "POST", "/api/todos", {"X-Auth-Token": self.handler.session_token,
                                   "Content-Type": "application/json"}, 200,
            body=b'{"text": "read by the route"}')


if __name__ == "__main__":
    unittest.main()

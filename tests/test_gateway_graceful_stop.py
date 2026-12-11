"""deploy/gateway/app_server.example.py: graceful stop (drain on SIGTERM/SIGINT).

The drain logic is tested in process on every platform (the handler is called directly).
The signal tests run the real gateway in a subprocess and send it SIGTERM; they are skipped on
Windows, where SIGTERM cannot be delivered to a running Python process the same way.
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import org_store  # noqa: E402

GATEWAY = ROOT / "deploy" / "gateway" / "app_server.example.py"
_spec = importlib.util.spec_from_file_location("app_server_example_stop", GATEWAY)
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

CHAT = {"messages": [{"role": "user", "content": "hi"}], "model": "qwen2.5-coder:1.5b"}


def make_project(base: Path) -> tuple[Path, Path, str]:
    project, web = base / "project", base / "web"
    project.mkdir()
    web.mkdir()
    (web / "index.html").write_text("<h1>dash</h1>")
    org_store.create_user(project, "boss", "pw-123456789", "CEO")
    org_store.create_user(project, "dev", "pw-123456789", "USER", created_by_role="CEO")
    key = org_store.create_api_key(project, "dev", "free", actor_role="CEO")["key"]
    return project, web, key


def request(port, method, path, body=None, headers=None, timeout=10):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request(method, path, body=body, headers={"Host": f"localhost:{port}", **(headers or {})})
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        c.close()


class StopDrainSettingTests(unittest.TestCase):
    def test_default_bounds_and_bad_values(self):
        self.assertEqual(app.DRAIN_ON_STOP_S, 100.0)
        self.assertEqual(app.stop_drain_s({}), 100.0)
        self.assertEqual(app.stop_drain_s({"LCA_STOP_DRAIN_S": ""}), 100.0)
        self.assertEqual(app.stop_drain_s({"LCA_STOP_DRAIN_S": "30"}), 30.0)
        self.assertEqual(app.stop_drain_s({"LCA_STOP_DRAIN_S": "0"}), 0.0)
        self.assertEqual(app.stop_drain_s({"LCA_STOP_DRAIN_S": "-5"}), 0.0)
        self.assertEqual(app.stop_drain_s({"LCA_STOP_DRAIN_S": "9999"}), app.DRAIN_ON_STOP_MAX_S)
        for bad in ("abc", "nan", "inf"):
            self.assertEqual(app.stop_drain_s({"LCA_STOP_DRAIN_S": bad}), 100.0, bad)


class InProcessDrainTests(unittest.TestCase):
    """GracefulStop called directly: no signals, so this runs on Windows too."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.project, web, key = make_project(base)
        self.bearer = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        self.release = threading.Event()
        self.entered = threading.Event()
        self.chats: list[threading.Thread] = []

        def slow_generate(project_root, model, messages, num_ctx, options):
            self.entered.set()
            self.release.wait(30)
            return "slow answer"

        self.gw = app.Gateway(self.project, web, base / "audit.log", env={})
        self.gw.generate = slow_generate
        self.server = app.build_server(self.gw, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.serving = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.serving.start()

    def tearDown(self):
        self.release.set()
        for t in self.chats:   # the chat may still be settling quota in the temp project
            t.join(10)
        if self.serving.is_alive():
            self.server.shutdown()
        self.server.server_close()
        self.gw.audit.close()
        self.tmp.cleanup()

    def start_chat(self):
        out = {}

        def run():
            try:
                out["reply"] = request(self.port, "POST", "/api/chat", json.dumps(CHAT), self.bearer, timeout=30)
            except Exception as exc:  # noqa: BLE001
                out["error"] = exc
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self.chats.append(t)
        self.assertTrue(self.entered.wait(10), "the chat never reached the model")
        return t, out

    def test_in_flight_chat_finishes_and_new_requests_get_503(self):
        chat, out = self.start_chat()
        self.assertEqual(self.gw.inflight, 1)
        stop = app.GracefulStop(self.gw, self.server, drain_s=20)
        stop()
        status, headers, body = request(self.port, "GET", "/healthz")
        self.assertEqual((status, json.loads(body)["status"]), (503, "draining"))
        status, headers, body = request(self.port, "GET", "/api/whoami", headers=self.bearer)
        self.assertEqual((status, json.loads(body)["error"]), (503, "draining"))
        self.assertEqual(headers.get("Retry-After"), str(app.DRAIN_RETRY_AFTER_S))
        self.assertEqual(headers.get("Connection"), "close")
        self.assertEqual(request(self.port, "GET", "/api/health")[0], 503)
        self.assertTrue(self.serving.is_alive(), "the listener must stay up while a chat runs")
        self.release.set()
        chat.join(10)
        self.assertNotIn("error", out)
        status, _, body = out["reply"]
        self.assertEqual((status, json.loads(body)["reply"]), (200, "slow answer"))
        stop.thread.join(10)
        self.assertTrue(stop.drained)
        self.serving.join(10)
        self.assertFalse(self.serving.is_alive(), "serve_forever must end after the drain")
        self.assertEqual(self.gw.inflight, 0)

    def test_drain_deadline_is_enforced(self):
        self.start_chat()
        stop = app.GracefulStop(self.gw, self.server, drain_s=0.5)
        start = time.monotonic()
        stop()
        stop.thread.join(10)
        self.serving.join(10)
        self.assertFalse(self.serving.is_alive())
        self.assertFalse(stop.drained)
        self.assertLess(time.monotonic() - start, 3)

    def test_second_signal_ends_the_drain_at_once(self):
        self.start_chat()
        stop = app.GracefulStop(self.gw, self.server, drain_s=60)
        start = time.monotonic()
        stop()
        stop()
        stop.thread.join(10)
        self.serving.join(10)
        self.assertFalse(self.serving.is_alive())
        self.assertFalse(stop.drained)
        self.assertLess(time.monotonic() - start, 3)

    def test_idle_gateway_stops_at_once(self):
        stop = app.GracefulStop(self.gw, self.server, drain_s=60)
        start = time.monotonic()
        stop()
        stop.thread.join(10)
        self.serving.join(10)
        self.assertTrue(stop.drained)
        self.assertLess(time.monotonic() - start, 3)

    def test_cors_preflight_is_answered_while_draining(self):
        stop = app.GracefulStop(self.gw, self.server, drain_s=20)
        self.start_chat()   # keeps the drain open while we ask
        stop()
        origin = {"Origin": "https://lcacode.com", "Access-Control-Request-Method": "POST"}
        status, headers, _ = request(self.port, "OPTIONS", "/api/chat", headers=origin)
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "https://lcacode.com")
        status, headers, body = request(self.port, "POST", "/api/chat", json.dumps(CHAT),
                                        {**self.bearer, "Origin": "https://lcacode.com"})
        self.assertEqual((status, json.loads(body)["error"]), (503, "draining"))
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "https://lcacode.com")
        status, headers, _ = request(self.port, "OPTIONS", "/api/chat",
                                     headers={**origin, "Origin": "https://evil.example"})
        self.assertEqual(status, 403)   # the allowlist still applies
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def _keepalive(self) -> socket.socket:
        """A raw connection that made one keep-alive request and read its whole response."""
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        sock.sendall(f"GET /healthz HTTP/1.1\r\nHost: localhost:{self.port}\r\n\r\n".encode())
        head, body = read_response(sock)
        self.assertIn(b" 200 ", head.split(b"\r\n", 1)[0])
        self.assertNotIn(b"connection: close", head.lower())
        return sock

    def test_idle_keepalive_connection_does_not_delay_exit(self):
        sock = self._keepalive()
        try:
            stop = app.GracefulStop(self.gw, self.server, drain_s=60)
            start = time.monotonic()
            stop()
            stop.thread.join(10)
            self.serving.join(10)
            self.assertFalse(self.serving.is_alive())
            self.assertTrue(stop.drained)
            self.assertLess(time.monotonic() - start, 3)
        finally:
            close_quietly(sock)

    def test_keepalive_request_during_drain_gets_503_and_close(self):
        sock = self._keepalive()
        try:
            self.start_chat()   # holds the drain open
            stop = app.GracefulStop(self.gw, self.server, drain_s=20)
            stop()
            sock.sendall(f"GET /api/whoami HTTP/1.1\r\nHost: localhost:{self.port}\r\n"
                         f"Authorization: {self.bearer['Authorization']}\r\n\r\n".encode())
            head, body = read_response(sock)
            self.assertIn(b" 503 ", head.split(b"\r\n", 1)[0])
            self.assertIn(b"connection: close", head.lower())
            self.assertEqual(json.loads(body)["error"], "draining")
            self.assertEqual(read_until_eof(sock), b"", "the gateway must close the connection")
        finally:
            close_quietly(sock)


def read_response(sock: socket.socket) -> tuple[bytes, bytes]:
    """Read one HTTP response with a Content-Length body; returns (head, body)."""
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise AssertionError(f"connection closed mid-head: {buf!r}")
        buf += chunk
    head, rest = buf.split(b"\r\n\r\n", 1)
    m = re.search(rb"(?im)^content-length:\s*(\d+)", head)
    need = int(m.group(1)) if m else 0
    while len(rest) < need:
        chunk = sock.recv(4096)
        if not chunk:
            break
        rest += chunk
    return head, rest[:need]


def read_until_eof(sock: socket.socket) -> bytes:
    data = b""
    while True:
        try:
            chunk = sock.recv(4096)
        except ConnectionResetError:   # Windows may reset instead of FIN; still closed
            return data
        if not chunk:
            return data
        data += chunk


def close_quietly(sock: socket.socket) -> None:
    """Half-close first and drain, so Windows does not turn the close into an RST."""
    try:
        sock.shutdown(socket.SHUT_WR)
        sock.settimeout(2)
        read_until_eof(sock)
    except OSError:
        pass
    sock.close()


RUNNER = textwrap.dedent("""
    import importlib.util, sys, time
    spec = importlib.util.spec_from_file_location("app_server_example", sys.argv[1])
    app = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    SLOW = float(sys.argv[2])

    def slow_stream(project_root, model, messages, num_ctx, options):
        yield ("delta", "hel")
        time.sleep(SLOW)
        yield ("delta", "lo")
        yield ("done", {"prompt_tokens": 3, "completion_tokens": 2})

    app.model_backend.stream_events = slow_stream   # read by Gateway() inside main()
    sys.exit(app.main(sys.argv[3:]))
""")


@unittest.skipIf(os.name == "nt", "SIGTERM to a running process differs on Windows")
class SigtermSubprocessTests(unittest.TestCase):
    """The real gateway (main()) in a subprocess, with a slow fake model stream."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.project, self.web, key = make_project(base)
        self.bearer = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        self.runner = base / "runner.py"
        self.runner.write_text(RUNNER, encoding="utf-8")
        self.proc = None

    def tearDown(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(10)
        if self.proc is not None:
            self.proc.stderr.close()
        self.tmp.cleanup()

    def start(self, slow_s: float, drain_s: str | None = None) -> int:
        env = {k: v for k, v in os.environ.items() if not k.startswith("LCA_")}
        env["LOCALAPPDATA"] = str(Path(self.tmp.name) / "appdata")
        env["PYTHONUNBUFFERED"] = "1"
        if drain_s is not None:
            env["LCA_STOP_DRAIN_S"] = drain_s
        self.proc = subprocess.Popen(
            [sys.executable, str(self.runner), str(GATEWAY), str(slow_s),
             "--project-dir", str(self.project), "--web-root", str(self.web), "--port", "0"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.lines: list[str] = []
        found = threading.Event()
        port = {}

        def read():
            for line in self.proc.stderr:
                self.lines.append(line)
                m = re.search(r"app_server on http://127\.0\.0\.1:(\d+)", line)
                if m:
                    port["p"] = int(m.group(1))
                    found.set()
        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()
        self.assertTrue(found.wait(20), f"gateway did not start: {''.join(self.lines)}")
        return port["p"]

    def open_stream(self, port):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        c.request("POST", "/api/chat", body=json.dumps({**CHAT, "stream": True}),
                  headers={"Host": f"localhost:{port}", **self.bearer})
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        first = json.loads(r.readline())    # http.client de-chunks: one NDJSON line
        self.assertEqual(first, {"delta": "hel"})
        return c, r

    def test_sigterm_drains_the_stream_then_exits_0(self):
        port = self.start(slow_s=3)
        c, r = self.open_stream(port)
        start = time.monotonic()
        self.proc.send_signal(signal.SIGTERM)
        time.sleep(0.3)
        self.assertIsNone(self.proc.poll(), "the gateway exited with a chat still streaming")
        status, headers, body = request(port, "GET", "/api/whoami", headers=self.bearer)
        self.assertEqual((status, json.loads(body)["error"]), (503, "draining"))
        self.assertIn("Retry-After", headers)
        status, _, body = request(port, "GET", "/healthz")
        self.assertEqual((status, json.loads(body)["status"]), (503, "draining"))
        rest = [json.loads(line) for line in r.read().splitlines() if line.strip()]
        c.close()
        self.assertEqual(rest[0], {"delta": "lo"})
        self.assertEqual((rest[-1]["reply"], rest[-1]["done"]), ("hello", True))
        self.assertEqual(self.proc.wait(app.DRAIN_ON_STOP_S), 0)
        self.assertLess(time.monotonic() - start, 15)
        self.reader.join(5)
        self.assertTrue(any("drained" in line for line in self.lines), "".join(self.lines))

    def test_drain_deadline_still_exits_0(self):
        port = self.start(slow_s=60, drain_s="1")
        c, _ = self.open_stream(port)
        self.addCleanup(c.close)
        start = time.monotonic()
        self.proc.send_signal(signal.SIGTERM)
        self.assertEqual(self.proc.wait(15), 0)
        self.assertLess(time.monotonic() - start, 10)
        self.reader.join(5)
        self.assertTrue(any("stopping anyway" in line for line in self.lines), "".join(self.lines))

    def test_idle_gateway_exits_0_on_sigterm(self):
        self.start(slow_s=0)
        start = time.monotonic()
        self.proc.send_signal(signal.SIGTERM)
        self.assertEqual(self.proc.wait(15), 0)
        self.assertLess(time.monotonic() - start, 5)


if __name__ == "__main__":
    unittest.main()

"""deploy/gateway/app_server.example.py: the gateway never shares 8421 with another listener.

On Windows, SO_REUSEADDR lets a second socket listen on a port that is already listening; a
leftover gateway could then take half the connections and never answer (setup step 4 on the HP:
"gateway /healthz does not answer"). See EXCLUSIVE_BIND in the gateway."""
from __future__ import annotations

import importlib.util
import os
import socket
import sys
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

GATEWAY = ROOT / "deploy" / "gateway" / "app_server.example.py"
_spec = importlib.util.spec_from_file_location("app_server_example_bind", GATEWAY)
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)


class _Quiet(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass


class ExclusiveBindTests(unittest.TestCase):
    def test_exclusive_on_windows_only(self):
        self.assertEqual(app.EXCLUSIVE_BIND, os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"))
        # SO_REUSEADDR and SO_EXCLUSIVEADDRUSE cannot be set together on one socket.
        self.assertEqual(app.GatewayServer.allow_reuse_address, not app.EXCLUSIVE_BIND)

    def test_second_gateway_cannot_bind_a_listening_port(self):
        first = HTTPServer(("127.0.0.1", 0), _Quiet)
        try:
            with self.assertRaises(OSError):
                app.GatewayServer(("127.0.0.1", first.server_address[1]), _Quiet,
                                  max_workers=1).server_close()
        finally:
            first.server_close()

    def test_bind_sets_exclusiveaddruse_when_enabled(self):
        calls = []

        class _Sock:
            def setsockopt(self, *args):
                calls.append(args)

        server = app.GatewayServer.__new__(app.GatewayServer)
        server.socket = _Sock()
        with mock.patch.object(app, "EXCLUSIVE_BIND", True), \
                mock.patch.object(app.socket, "SO_EXCLUSIVEADDRUSE", -5, create=True), \
                mock.patch.object(app.HTTPServer, "server_bind") as parent_bind:
            server.server_bind()
        self.assertIn((app.socket.SOL_SOCKET, -5, 1), calls)
        parent_bind.assert_called_once()

    def test_bind_leaves_socket_alone_when_disabled(self):
        server = app.GatewayServer.__new__(app.GatewayServer)
        server.socket = mock.Mock()
        with mock.patch.object(app, "EXCLUSIVE_BIND", False), \
                mock.patch.object(app.HTTPServer, "server_bind") as parent_bind:
            server.server_bind()
        server.socket.setsockopt.assert_not_called()
        parent_bind.assert_called_once()


if __name__ == "__main__":
    unittest.main()

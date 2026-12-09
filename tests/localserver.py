"""LocalHTTPServer: the ThreadingHTTPServer every server test starts on 127.0.0.1 port 0.

On Windows, SO_REUSEADDR (which http.server sets by default) lets a second socket bind and
listen on a port another socket already listens on, and which one gets a new connection is
undefined. A test server could then share its port with a listener left over from an earlier
test that never answers, and the request waits until the client times out (seen on the
Windows CI job as "TimeoutError: timed out" in test_hw_meter_api, test_server_request_guard
and test_server_proxy_hosts). CPython's own test helpers bind with SO_EXCLUSIVEADDRUSE on
Windows for this reason, as server.find_free_port does. Other platforms are unchanged.
"""
from __future__ import annotations

import os
import socket
from http.server import ThreadingHTTPServer

EXCLUSIVE_BIND = os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE")


class LocalHTTPServer(ThreadingHTTPServer):
    # SO_REUSEADDR and SO_EXCLUSIVEADDRUSE cannot be set together on one socket.
    allow_reuse_address = not EXCLUSIVE_BIND

    def server_bind(self):
        if EXCLUSIVE_BIND:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

"""server.py records request stats after the response, not before it.

stats_store.record opens SQLite and commits on every answer. On the Windows CI runner that took
~0.1 s at the median and up to several seconds (antivirus on the journal files), and it ran before
the response was written, so test clients timed out at 5 s on GET /api/version and GET /
(test_server_request_guard, test_server_proxy_hosts). These tests hold record() on purpose.
"""

import http.client
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from localserver import LocalHTTPServer  # noqa: E402

import server  # noqa: E402
from app import stats_store  # noqa: E402

HOLD_S = 1.5


class StatsAfterResponseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.handler = server.make_handler(Path(self._tmp.name), None)
        self.httpd = LocalHTTPServer(("127.0.0.1", 0), self.handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        real = stats_store.record
        self.hold = True

        def slow_record(*args, **kwargs):
            if self.hold:
                time.sleep(HOLD_S)  # a slow disk / antivirus scan
            real(*args, **kwargs)

        patcher = mock.patch.object(stats_store, "record", slow_record)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()  # joins handler threads still recording
        self._tmp.cleanup()

    def _get(self, path, token=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=HOLD_S * 4)
        conn.request("GET", path, headers={"X-Auth-Token": token} if token else {})
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        return resp.status, raw

    def test_slow_stats_write_does_not_delay_the_response(self):
        t = time.monotonic()
        status, raw = self._get("/api/version")
        self.assertEqual(status, 200, raw)
        self.assertLess(time.monotonic() - t, HOLD_S * 0.5)

    def test_admin_stats_still_counts_requests_answered_before_it(self):
        self._get("/api/version")
        self._get("/api/health")
        self.hold = False
        status, raw = self._get("/api/admin/stats", token=self.handler.session_token)
        self.assertEqual(status, 200, raw)
        endpoints = {e["endpoint"] for e in json.loads(raw)["by_endpoint"]}
        self.assertLessEqual({"/api/version", "/api/health"}, endpoints)


if __name__ == "__main__":
    unittest.main()

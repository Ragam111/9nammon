"""deploy/gateway/app_server.example.py: a slow /healthz says which probe took the time.

On the HP (HDD, 8 GB) /healthz stalled ~33 s, then answered in 0.1 s; the log line names the
part that stalled so the next run shows the cause."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("app_server_example_slow", ROOT / "deploy" / "gateway" / "app_server.example.py")
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)


class SlowHealthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        (t / "project").mkdir()
        (t / "web").mkdir()
        self.gw = app.Gateway(t / "project", t / "web", t / "audit.log", env={})

    def tearDown(self):
        self.gw.audit.close()
        self.tmp.cleanup()

    def _health(self, clock):
        err = io.StringIO()
        backend = mock.Mock()
        backend.is_available.return_value = True
        with mock.patch.object(app.time, "monotonic", side_effect=clock), \
                mock.patch.object(app.org_store, "store_health", return_value={"ok": True, "source": "lca.db"}), \
                mock.patch.object(app.model_backend, "get_backend", return_value=backend), \
                contextlib.redirect_stderr(err):
            code, body = self.gw.health()
        return code, body, err.getvalue()

    def test_slow_backend_probe_is_named(self):
        # t0, after store, (held-slot clock), after backend, end
        code, body, err = self._health([100.0, 100.1, 100.1, 131.1, 131.2])
        self.assertEqual(code, 200)
        self.assertIn("[healthz][warn] slow: 31.2 s", err)
        self.assertIn("store 0.1 s, backend 31.0 s, rest 0.1 s", err)

    def test_fast_health_logs_nothing(self):
        code, body, err = self._health([100.0, 100.0, 100.0, 100.1, 100.2])
        self.assertEqual(code, 200)
        self.assertEqual(err, "")


if __name__ == "__main__":
    unittest.main()

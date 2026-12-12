"""deploy/gateway/app_server.example.py: a slow /healthz says which probe took the time.

On the HP (HDD, 8 GB) /healthz stalled ~33 s, then answered in 0.1 s; the log line names the
part that stalled so the next run shows the cause."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import itertools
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
        ticks = itertools.chain(clock, itertools.repeat(clock[-1]))
        with mock.patch.object(app.time, "monotonic", side_effect=lambda: next(ticks)), \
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


class StartupOrderTests(unittest.TestCase):
    """main() prepares the store before it opens the port: a bound socket that is not served
    yet queues connections with no answer (the HP's ~33 s /healthz stall)."""

    def test_store_is_prepared_before_the_port_opens(self):
        order = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        def fake_build(gw, host, port):
            order.append("bind")
            gw.audit.close()
            raise OSError("stop here")

        err = io.StringIO()
        with mock.patch.object(app.org_store, "init_storage", side_effect=lambda root: order.append("init")), \
                mock.patch.object(app.org_store, "bootstrap_needed",
                                  side_effect=lambda root: order.append("bootstrap") or False), \
                mock.patch.object(app, "build_server", side_effect=fake_build), \
                mock.patch.object(app, "default_data_dir", return_value=Path(tmp.name)), \
                contextlib.redirect_stderr(err):
            rc = app.main(["--project-dir", tmp.name, "--web-root", tmp.name])
        self.assertEqual(rc, 2)
        self.assertEqual(order, ["init", "bootstrap", "bind"])
        self.assertRegex(err.getvalue(), r"app_server: store ready in \d+\.\d s")

    def test_unreadable_store_still_opens_the_port(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bound = []

        def fake_build(gw, host, port):
            bound.append(True)
            gw.audit.close()
            raise OSError("stop here")

        with mock.patch.object(app.org_store, "init_storage", side_effect=RuntimeError("disk")), \
                mock.patch.object(app.org_store, "bootstrap_needed", side_effect=RuntimeError("disk")), \
                mock.patch.object(app, "build_server", side_effect=fake_build), \
                mock.patch.object(app, "default_data_dir", return_value=Path(tmp.name)), \
                contextlib.redirect_stderr(io.StringIO()):
            app.main(["--project-dir", tmp.name, "--web-root", tmp.name])
        self.assertEqual(bound, [True])


if __name__ == "__main__":
    unittest.main()

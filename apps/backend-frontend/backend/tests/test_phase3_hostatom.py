import unittest

from fastapi.testclient import TestClient

from app.auth import create_user
from app.db import Database
from app.main import create_app
from tests.helpers import FakeModel, make_settings, ok_stream


class Phase3ApiContractTest(unittest.TestCase):
    def setUp(self):
        self.settings = make_settings()
        self.db = Database(self.settings.data_dir / "app.db")
        create_user(self.db, "phase3", "correct-horse-battery")
        self.model = FakeModel([ok_stream(["x"])])
        self.logs = __import__("io").StringIO()
        self.app = create_app(self.settings, self.model.transport, self.logs)

    def test_health_live_and_ready_contract(self):
        with TestClient(self.app, base_url="http://127.0.0.1:8000") as client:
            live = client.get("/api/health/live")
            ready = client.get("/api/health/ready")
        self.assertEqual(live.status_code, 200)
        self.assertEqual(live.json()["status"], "live")
        self.assertIn(ready.status_code, (200, 503))
        self.assertIn("database", ready.json())

    def test_v1_routes_require_authentication(self):
        with TestClient(self.app, base_url="http://127.0.0.1:8000") as client:
            paths = (
                ("POST", "/api/v1/lca/execute", {"prompt": "hi"}),
                ("GET", "/api/v1/lca/stream"),
                ("GET", "/api/v1/system/telemetry"),
                ("GET", "/api/v1/audit/logs"),
            )
            for method, path, *body in paths:
                kwargs = {"json": body[0]} if body else {}
                response = client.request(method, path, **kwargs)
                self.assertEqual(response.status_code, 401, path)

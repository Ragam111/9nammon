import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.auth import create_user
from app.db import Database
from app.main import create_app
from tests.helpers import FakeModel, make_settings, ok_stream

ROOT = Path(__file__).resolve().parents[4]
FRONTEND = ROOT / "apps" / "backend-frontend" / "frontend" / "src"


class Phase4FrontendContractTest(unittest.TestCase):
    def test_status_and_telemetry_ui_are_wired_through_backend(self):
        app = (FRONTEND / "App.tsx").read_text(encoding="utf-8")
        router = (FRONTEND / "router.ts").read_text(encoding="utf-8")
        api = (FRONTEND / "api.ts").read_text(encoding="utf-8")
        self.assertIn("HostStatus", app)
        self.assertIn('"system"', router)
        self.assertIn("/api/v1/system/telemetry", api)

    def test_frontend_never_calls_ollama_or_database_directly(self):
        text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in FRONTEND.rglob("*")
            if path.is_file() and path.suffix in (".ts", ".tsx")
        )
        self.assertNotIn("127.0.0.1:11434", text)
        self.assertNotIn(".db", text)

    def test_vite_proxy_injects_internal_auth_and_frontend_contract_is_unified(self):
        vite = (FRONTEND.parent / "vite.config.ts").read_text(encoding="utf-8")
        api = (FRONTEND / "api.ts").read_text(encoding="utf-8")
        host_status = (FRONTEND / "components" / "HostStatus.tsx").read_text(encoding="utf-8")
        system = (FRONTEND / "pages" / "System.tsx").read_text(encoding="utf-8")
        self.assertIn("X-LCA-Internal-Proxy", vite)
        self.assertIn("INTERNAL_PROXY_TOKEN", vite)
        self.assertIn("/api/v1/lca/execute", api)
        self.assertIn("active_plan", api)
        self.assertIn("verifier_passed", api)
        self.assertIn("warmup", host_status)
        self.assertIn("mount", host_status)
        self.assertIn("fallback_events", system)

    def test_v1_internal_proxy_header_is_required_when_configured(self):
        settings = make_settings(internal_proxy_token="phase4-secret")
        db = Database(settings.data_dir / "app.db")
        create_user(db, "phase4", "correct-horse-battery")
        app = create_app(settings, FakeModel([ok_stream(["x"])]).transport)
        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            client.post("/api/auth/login", json={"username": "phase4", "password": "correct-horse-battery"})
            wrong = client.post(
                "/api/v1/lca/execute",
                json={"prompt": "hi"},
                headers={"X-LCA-Internal-Proxy": "wrong"},
            )
            accepted = client.post(
                "/api/v1/lca/execute",
                json={"prompt": "hi"},
                headers={"X-LCA-Internal-Proxy": "phase4-secret"},
            )
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(wrong.json()["error"]["type"], "auth")
        self.assertNotEqual(accepted.status_code, 401)

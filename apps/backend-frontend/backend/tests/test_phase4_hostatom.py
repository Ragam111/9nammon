from pathlib import Path
import unittest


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

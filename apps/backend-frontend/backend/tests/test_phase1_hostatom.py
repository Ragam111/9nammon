from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[4]
APP = ROOT / "apps" / "backend-frontend"


class Phase1BootstrapTest(unittest.TestCase):
    def test_env_is_ignored_and_example_exists(self):
        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".env", gitignore)
        example = APP / ".env.example"
        self.assertTrue(example.is_file())

    def test_decoupled_folder_layout_exists(self):
        self.assertTrue((APP / "frontend").is_dir())
        self.assertTrue((APP / "backend").is_dir())
        self.assertTrue((APP / "database").is_dir())

    def test_local_services_do_not_bind_all_interfaces(self):
        files = [
            APP / "backend" / "scripts" / "dev_server.py",
            APP / "backend" / "scripts" / "e2e_server.py",
        ]
        text = "\n".join(path.read_text(encoding="utf-8") for path in files if path.is_file())
        self.assertIn("127.0.0.1", text)
        self.assertNotIn("0.0.0.0", text)

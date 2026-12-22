from pathlib import Path
import tempfile
import unittest

from app.db import Database
from app.history import start
from app.auth import create_user


class Phase2ContractsTest(unittest.TestCase):
    def test_verification_schema_exists_and_prompt_is_hashed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "app.db")
            create_user(db, "phase2", "correct-horse-battery")
            with db.session() as conn:
                user_id = conn.execute(
                    "SELECT id FROM users WHERE username='phase2'"
                ).fetchone()["id"]
            with db.session() as conn:
                tables = {
                    row["name"]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                self.assertIn("execution_logs", tables)
                self.assertIn("verification_records", tables)
                self.assertIn("system_events", tables)
            run_id = start(db, user_id, "qwen2.5-coder:1.5b", "super-sensitive prompt")
            with db.session() as conn:
                row = conn.execute(
                    "SELECT prompt_hash, prompt FROM execution_logs WHERE id=?",
                    (run_id,),
                ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["prompt"], "")
            self.assertEqual(len(row["prompt_hash"]), 64)

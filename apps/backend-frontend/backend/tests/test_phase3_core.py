import asyncio
import tempfile
import unittest
from pathlib import Path

from app.auth import create_user
from app.db import Database
from app.history import start
from app.phase3 import (
    CircuitBreaker,
    InferenceGate,
    InferenceQueueFull,
    record_system_event,
    record_verification,
    resolve_execution_plan,
    validate_model_mount,
    verify_execution,
)


class InferenceGateTest(unittest.TestCase):
    def test_max_workers_is_one_and_queue_rejects_second_request(self):
        gate = InferenceGate(max_workers=1, max_waiting=1)
        asyncio.run(gate.acquire())
        with self.assertRaises(InferenceQueueFull):
            asyncio.run(gate.acquire())
        asyncio.run(gate.release())
        gate.shutdown()
        self.assertEqual(gate.max_workers, 1)

    def test_circuit_breaker_opens_after_bounded_failures(self):
        breaker = CircuitBreaker(failure_threshold=2)
        self.assertFalse(breaker.is_open)
        breaker.record_failure()
        self.assertFalse(breaker.is_open)
        breaker.record_failure()
        self.assertTrue(breaker.is_open)
        breaker.record_success()
        self.assertFalse(breaker.is_open)


class MountAndVerificationTest(unittest.TestCase):
    def test_model_mount_validation_is_deterministic(self):
        with tempfile.TemporaryDirectory() as tmp:
            mounted = validate_model_mount(tmp)
            missing = validate_model_mount(str(Path(tmp) / "missing"))
        self.assertEqual(mounted.status, "mounted")
        self.assertEqual(missing.status, "mount_missing")

    def test_verifier_passes_clean_output_and_rejects_secret_or_empty_output(self):
        clean = verify_execution("A deterministic and useful answer.")
        secret = verify_execution("Use sk-test-secret-1234")
        empty = verify_execution("")
        self.assertTrue(clean.passed)
        self.assertFalse(secret.passed)
        self.assertFalse(empty.passed)

    def test_plan_routes_are_unified_and_bounded(self):
        primary = resolve_execution_plan("ok", 2600, 100)
        fallback = resolve_execution_plan("ok", 900, 100)
        offline = resolve_execution_plan("offline", 2600, 100)
        for result in (primary, fallback, offline):
            self.assertIn(result.active_plan, ("A", "B", "C"))
            self.assertTrue(result.status in ("ok", "fallback", "error"))
        self.assertEqual(primary.active_plan, "A")
        self.assertEqual(fallback.active_plan, "B")
        self.assertEqual(offline.active_plan, "C")

    def test_verification_and_fallback_records_are_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "app.db")
            create_user(db, "phase3-record", "correct-horse-battery")
            with db.session() as conn:
                user_id = conn.execute(
                    "SELECT id FROM users WHERE username='phase3-record'"
                ).fetchone()["id"]
            execution_id = start(db, user_id, "qwen2.5-coder:1.5b", "verify me")
            verifier = verify_execution("clean answer")
            record_verification(db, execution_id, verifier, "B", 25)
            record_system_event(
                db,
                layer_id=8,
                event_type="fallback_transition",
                message="Plan A -> Plan B",
            )
            with db.session() as conn:
                verification = conn.execute(
                    "SELECT layer_6_passed FROM verification_records WHERE execution_id=?",
                    (execution_id,),
                ).fetchone()
                event = conn.execute(
                    "SELECT layer_id, event_type FROM system_events ORDER BY id DESC LIMIT 1"
                ).fetchone()
                execution = conn.execute(
                    "SELECT active_plan, latency_ms FROM execution_logs WHERE id=?",
                    (execution_id,),
                ).fetchone()
        self.assertEqual((verification["layer_6_passed"], event["layer_id"], event["event_type"]),
                         (1, 8, "fallback_transition"))
        self.assertEqual((execution["active_plan"], execution["latency_ms"]), ("B", 25))

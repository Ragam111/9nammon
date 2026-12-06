"""F2: real token counts per request, from the model reply to a usage_events row in lca.db.

Covers each hop: Ollama JSON -> local_coder.call_ollama (raw counters) -> model_backend.Reply
(.usage) -> gateway /api/chat -> org_store.record_usage_event, plus token_totals (the F3 window sum).
"""

from __future__ import annotations

import http.client
import io
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import local_coder  # noqa: E402
import org_store  # noqa: E402
from app import db, model_backend  # noqa: E402
from app.providers.ollama import token_counts  # noqa: E402
from test_backend_hardening import HI, MODEL, Base  # noqa: E402


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _ollama_json(content="hello", **counts) -> _Resp:
    return _Resp(json.dumps({"message": {"role": "assistant", "content": content}, "done": True,
                             **counts}).encode())


class ParserTests(unittest.TestCase):
    def test_token_counts_from_ollama_fields(self):
        self.assertEqual(token_counts({"prompt_eval_count": 31, "eval_count": 7}),
                         {"prompt_tokens": 31, "completion_tokens": 7})

    def test_no_counts_is_empty(self):
        self.assertEqual(token_counts({"done": True}), {})
        self.assertEqual(token_counts(None), {})

    def test_call_ollama_keeps_raw_counters(self):
        with mock.patch.object(local_coder.urllib.request, "urlopen",
                               return_value=_ollama_json("hi there", prompt_eval_count=12, eval_count=3)):
            text = local_coder.call_ollama("m", [{"role": "user", "content": "x"}])
        self.assertEqual(text, "hi there")
        self.assertIsInstance(text, str)
        self.assertEqual(text.meta, {"prompt_eval_count": 12, "eval_count": 3})


class BackendReplyTests(unittest.TestCase):
    MSGS = [{"role": "user", "content": "x"}]

    def test_ollama_reply_carries_real_tokens(self):
        with mock.patch.object(local_coder.urllib.request, "urlopen",
                               return_value=_ollama_json("ok", prompt_eval_count=40, eval_count=9)):
            reply = model_backend.OllamaBackend().generate("m", self.MSGS)
        self.assertEqual(reply, "ok")
        self.assertEqual(reply.usage, {"prompt_tokens": 40, "completion_tokens": 9})
        self.assertEqual(json.dumps({"reply": reply}), '{"reply": "ok"}')  # still plain text on the wire

    def test_plain_text_backend_has_no_usage(self):
        with mock.patch.object(model_backend, "call_ollama", lambda *a, **k: "OK"):
            reply = model_backend.OllamaBackend().generate("m", self.MSGS)
        self.assertEqual((reply, reply.usage), ("OK", {}))

    def test_openai_compatible_usage(self):
        body = {"choices": [{"message": {"content": "yo"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}}
        with mock.patch.object(model_backend.urllib.request, "urlopen",
                               return_value=_Resp(json.dumps(body).encode())):
            reply = model_backend.OpenAICompatBackend("http://127.0.0.1:9/v1").generate("m", self.MSGS)
        self.assertEqual((reply, reply.usage), ("yo", {"prompt_tokens": 5, "completion_tokens": 2}))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        conn = sqlite3.connect(db.db_path(self.root))
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM usage_events ORDER BY id")]
        finally:
            conn.close()

    def test_migration_creates_table_and_window_index(self):
        org_store.list_api_keys(self.root)  # prepares the store
        conn = sqlite3.connect(db.db_path(self.root))
        try:
            self.assertGreaterEqual(conn.execute("PRAGMA user_version").fetchone()[0], 13)
            cols = [r[0] for r in conn.execute(
                "SELECT name FROM pragma_index_info('idx_usage_events_key_at')")]
        finally:
            conn.close()
        self.assertEqual(cols, ["key_id", "at_ms"])

    def test_records_real_counts_and_total(self):
        rec = org_store.record_usage_event(self.root, "k1", "dev", "free", MODEL,
                                           {"prompt_tokens": 120, "completion_tokens": 30}, at_ms=1000)
        self.assertEqual(rec["total_tokens"], 150)
        row = self.rows()[0]
        self.assertEqual((row["key_id"], row["owner"], row["tier"], row["model"], row["endpoint"]),
                         ("k1", "dev", "free", MODEL, "chat"))
        self.assertEqual((row["prompt_tokens"], row["completion_tokens"], row["total_tokens"],
                          row["requests"], row["at_ms"]), (120, 30, 150, 1, 1000))

    def test_unknown_or_bad_counts_are_null_not_guessed(self):
        for usage in (None, {}, {"prompt_tokens": -1, "completion_tokens": 3},
                      {"prompt_tokens": True, "completion_tokens": "9"}, {"prompt_tokens": 4}):
            org_store.record_usage_event(self.root, "k1", "dev", "free", MODEL, usage)
        rows = self.rows()
        self.assertTrue(all(r["total_tokens"] is None for r in rows))
        self.assertEqual(rows[-1]["prompt_tokens"], 4)
        self.assertIsNone(rows[2]["prompt_tokens"])
        self.assertEqual(rows[2]["completion_tokens"], 3)

    def test_drop_removes_only_that_event(self):
        a = org_store.record_usage_event(self.root, "k1", "dev", "free", MODEL, None)["id"]
        b = org_store.record_usage_event(self.root, "k1", "dev", "free", MODEL, None)["id"]
        self.assertTrue(org_store.drop_usage_event(self.root, a))
        self.assertFalse(org_store.drop_usage_event(self.root, a))
        self.assertEqual([r["id"] for r in self.rows()], [b])

    def test_token_totals_per_key_and_range(self):
        for key, at, p, c in (("a", 1000, 10, 5), ("a", 2000, 20, 5), ("a", 3000, 1, 1), ("b", 2000, 99, 1)):
            org_store.record_usage_event(self.root, key, "u", "free", MODEL,
                                         {"prompt_tokens": p, "completion_tokens": c}, at_ms=at)
        org_store.record_usage_event(self.root, "a", "u", "free", MODEL, None, at_ms=2500)
        self.assertEqual(org_store.token_totals(self.root, "a", 1000),
                         {"tokens": 42, "requests": 4, "unknown_requests": 1})
        self.assertEqual(org_store.token_totals(self.root, "a", 1500, 3000),  # end is exclusive
                         {"tokens": 25, "requests": 2, "unknown_requests": 1})
        self.assertEqual(org_store.token_totals(self.root, "zzz", 0),
                         {"tokens": 0, "requests": 0, "unknown_requests": 0})


class GatewayTests(Base):
    def events(self):
        return org_store._read(self.project, "SELECT * FROM usage_events ORDER BY id")

    def test_delivered_chat_records_real_tokens(self):
        self.gw.generate = lambda *a, **k: model_backend.Reply(
            "answer", {"prompt_tokens": 210, "completion_tokens": 64})
        status, _, body = self.chat(HI)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["reply"], "answer")
        rows = self.events()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["key_id"], r["owner"], r["tier"], r["model"]), (self.key_id, "dev", "free", MODEL))
        self.assertEqual((r["prompt_tokens"], r["completion_tokens"], r["total_tokens"]), (210, 64, 274))
        self.assertEqual(self.used(), 1)  # one request on the daily counter

    def test_backend_without_counts_records_nulls(self):
        status, _, _ = self.chat(HI)  # Base's fake returns a plain "ok"
        self.assertEqual(status, 200)
        r = self.events()[0]
        self.assertIsNone(r["total_tokens"])
        self.assertEqual(r["requests"], 1)
        self.assertGreater(r["charged_tokens"], 0)  # F3: unknown counts are charged the reserved estimate

    def test_failed_chat_records_nothing(self):
        def down(*a, **k):
            raise model_backend.BackendError("down")
        self.gw.generate = down
        status, _, _ = self.chat(HI)
        self.assertEqual(status, 502)
        self.assertEqual(self.events(), [])
        self.assertEqual(self.used(), 0)

    def test_undelivered_answer_is_not_metered(self):
        handler = self.server.RequestHandlerClass
        original = handler._json

        def broken(self_, status, body, *a, **k):
            if status == 200:
                raise BrokenPipeError("caller gone")
            return original(self_, status, body, *a, **k)

        with mock.patch.object(handler, "_json", broken):
            try:
                self.chat(HI)
            except (ConnectionError, http.client.HTTPException, OSError):
                pass
        deadline = time.monotonic() + 5
        while self.used() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.events(), [])
        self.assertEqual(self.used(), 0)

    def test_metering_failure_does_not_break_the_answer(self):
        with mock.patch.object(org_store, "quota_settle", side_effect=sqlite3.OperationalError("disk")):
            status, _, body = self.chat(HI)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["reply"], "ok")


if __name__ == "__main__":
    unittest.main()

"""Opt-in streaming chat (``"stream": true``): NDJSON deltas, settle, release, gates first.

Runs the real loopback gateway with a fake ``stream_events`` backend, plus the Ollama
streaming parser against a fake ``urlopen``.
"""

from __future__ import annotations

import http.client
import io
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import org_store  # noqa: E402
from app import model_backend  # noqa: E402
from test_backend_hardening import HI, MODEL, Base  # noqa: E402

STREAM_HI = {**HI, "stream": True}


class _Lines(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _ndjson(*objs) -> _Lines:
    return _Lines(b"".join(json.dumps(o).encode() + b"\n" for o in objs))


class OllamaStreamTests(unittest.TestCase):
    MSGS = [{"role": "user", "content": "x"}]

    def test_deltas_then_real_counts(self):
        lines = _ndjson({"message": {"content": "he"}, "done": False},
                        {"message": {"content": "llo"}, "done": False},
                        {"message": {"content": ""}, "done": True, "prompt_eval_count": 31, "eval_count": 2})
        with mock.patch.object(model_backend.urllib.request, "urlopen", return_value=lines) as op:
            events = list(model_backend.OllamaBackend().stream_events("m", self.MSGS))
        self.assertEqual(events, [("delta", "he"), ("delta", "llo"),
                                  ("done", {"prompt_tokens": 31, "completion_tokens": 2})])
        sent = json.loads(op.call_args[0][0].data)
        self.assertIs(sent["stream"], True)
        self.assertEqual(op.call_args[1]["timeout"], model_backend.OLLAMA_TIMEOUT_S)

    def test_error_line_raises(self):
        lines = _ndjson({"message": {"content": "a"}}, {"error": "model crashed"})
        with mock.patch.object(model_backend.urllib.request, "urlopen", return_value=lines):
            gen = model_backend.OllamaBackend().stream_events("m", self.MSGS)
            self.assertEqual(next(gen), ("delta", "a"))
            with self.assertRaises(model_backend.BackendError):
                next(gen)

    def test_stream_cut_before_done_raises(self):
        lines = _ndjson({"message": {"content": "a"}})
        with mock.patch.object(model_backend.urllib.request, "urlopen", return_value=lines):
            with self.assertRaises(model_backend.BackendError):
                list(model_backend.OllamaBackend().stream_events("m", self.MSGS))

    def test_unreachable_is_backend_error(self):
        with mock.patch.object(model_backend.urllib.request, "urlopen", side_effect=ConnectionRefusedError()):
            with self.assertRaises(model_backend.BackendError):
                list(model_backend.OllamaBackend().stream_events("m", self.MSGS))

    def test_overall_deadline(self):
        def slow_lines():
            for _ in range(5):
                time.sleep(0.05)
                yield json.dumps({"message": {"content": "a"}}).encode() + b"\n"

        class Slow(_Lines):
            def __iter__(self):
                return slow_lines()

        with mock.patch.object(model_backend.urllib.request, "urlopen", return_value=Slow()):
            with self.assertRaises(model_backend.BackendError):
                list(model_backend.OllamaBackend().stream_events("m", self.MSGS, timeout_s=0.12))

    def test_default_backend_wraps_generate(self):
        class One(model_backend.Backend):
            def generate(self, model, messages, num_ctx=8192, options=None):
                return model_backend.Reply("whole", {"prompt_tokens": 1, "completion_tokens": 2})

        self.assertEqual(list(One().stream_events("m", self.MSGS)),
                         [("delta", "whole"), ("done", {"prompt_tokens": 1, "completion_tokens": 2})])


class GatewayStreamTests(Base):
    env = {"LCA_CHAT_CONCURRENCY": "1"}

    def setUp(self):
        super().setUp()
        self.gw.chat_wait_s = 1.0
        self.closed = threading.Event()
        self.stream_calls = 0

        def fake_stream(project_root, model, messages, num_ctx, options):
            self.stream_calls += 1
            try:
                yield ("delta", "Hel")
                yield ("delta", "lo")
                yield ("done", {"prompt_tokens": 210, "completion_tokens": 64})
            finally:
                self.closed.set()
        self.gw.stream_events = fake_stream

    def events(self):
        return org_store._read(self.project, "SELECT * FROM usage_events ORDER BY id")

    def open_stream(self, payload=STREAM_HI):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/chat", body=json.dumps(payload),
                  headers={"Host": f"localhost:{self.port}", "Content-Type": "application/json",
                           "Authorization": f"Bearer {self.key}"})
        return c, c.getresponse()

    def stream(self, payload=STREAM_HI):
        c, r = self.open_stream(payload)
        lines = [json.loads(x) for x in r.read().splitlines() if x.strip()]
        c.close()
        return r, lines

    def wait_slot_free(self):
        deadline = time.monotonic() + 5
        while self.gw.chat_slots.in_use and time.monotonic() < deadline:
            time.sleep(0.02)
        return self.gw.chat_slots.in_use

    def test_deltas_then_final_line_and_real_settle(self):
        r, lines = self.stream()
        self.assertEqual(r.status, 200)
        self.assertTrue(r.getheader("Content-Type").startswith("application/x-ndjson"))
        self.assertEqual(r.getheader("Transfer-Encoding"), "chunked")
        self.assertIsNone(r.getheader("Content-Length"))
        self.assertEqual(lines[:2], [{"delta": "Hel"}, {"delta": "lo"}])
        final = lines[-1]
        self.assertEqual(len(lines), 3)
        self.assertIs(final["done"], True)
        self.assertEqual(final["reply"], "Hello")
        self.assertEqual(final["model"], MODEL)
        self.assertEqual(final["usage"], {"prompt_tokens": 210, "completion_tokens": 64})
        self.assertIn("quota", final)
        self.assertEqual(set(final["quota"]) & {"weekly", "monthly"}, {"weekly"})  # same shape as /api/chat
        self.assertEqual(final["context"]["num_ctx"], 8192)
        rows = self.events()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["prompt_tokens"], rows[0]["completion_tokens"], rows[0]["total_tokens"]),
                         (210, 64, 274))
        self.assertEqual(self.used(), 1)
        self.assertEqual(self.wait_slot_free(), 0)

    def test_keep_alive_after_stream(self):
        c, r = self.open_stream()
        r.read()
        c.request("POST", "/api/chat", body=json.dumps(HI),
                  headers={"Host": f"localhost:{self.port}", "Content-Type": "application/json",
                           "Authorization": f"Bearer {self.key}"})
        r2 = c.getresponse()
        self.assertEqual(r2.status, 200)
        self.assertEqual(json.loads(r2.read())["reply"], "ok")
        c.close()

    def test_mid_stream_error_releases_quota(self):
        def broken(*a, **k):
            yield ("delta", "par")
            raise model_backend.BackendError("oom")
        self.gw.stream_events = broken
        r, lines = self.stream()
        self.assertEqual(r.status, 200)
        self.assertEqual(lines[0], {"delta": "par"})
        self.assertEqual(lines[-1], {"error": "model_unavailable", "model": MODEL, "done": True})
        self.assertEqual(self.events(), [])
        self.assertEqual(self.used(), 0)
        self.assertEqual(self.wait_slot_free(), 0)

    def test_failure_before_first_piece_is_plain_502(self):
        def down(*a, **k):
            raise model_backend.BackendError("down")
            yield  # makes this a generator
        self.gw.stream_events = down
        c, r = self.open_stream()
        self.assertEqual(r.status, 502)
        self.assertTrue(r.getheader("Content-Type").startswith("application/json"))
        self.assertEqual(json.loads(r.read())["error"], "model_unavailable")
        c.close()
        self.assertEqual(self.used(), 0)
        self.assertEqual(self.wait_slot_free(), 0)

    def test_client_disconnect_stops_model_settles_part_and_frees_slot(self):
        def endless(*a, **k):
            try:
                for _ in range(400):
                    yield ("delta", "word ")
                    time.sleep(0.01)
                yield ("done", {})
            finally:
                self.closed.set()
        self.gw.stream_events = endless
        c, r = self.open_stream()
        self.assertEqual(json.loads(r.readline()), {"delta": "word "})
        c.sock.shutdown(2)
        c.close()
        self.assertTrue(self.closed.wait(5), "the model stream was not closed after the caller left")
        self.assertEqual(self.wait_slot_free(), 0)
        deadline = time.monotonic() + 5
        while not self.events() and time.monotonic() < deadline:
            time.sleep(0.02)
        rows = self.events()
        self.assertEqual(len(rows), 1)              # the produced part is settled, not refunded
        self.assertGreater(rows[0]["completion_tokens"], 0)
        self.assertEqual(org_store._read(self.project, "SELECT COUNT(*) AS n FROM quota_reservations")[0]["n"], 0)
        status, _, _ = self.chat(HI)                 # the slot is free for the next caller
        self.assertEqual(status, 200)

    def test_non_stream_unchanged(self):
        for payload in (HI, {**HI, "stream": False}, {**HI, "stream": "yes"}):
            status, headers, body = self.chat(payload)
            self.assertEqual(status, 200)
            self.assertTrue(headers["Content-Type"].startswith("application/json"))
            data = json.loads(body)
            self.assertEqual(data["reply"], "ok")
            self.assertNotIn("done", data)
            self.assertNotIn("usage", data)
        self.assertEqual(self.stream_calls, 0)

    def test_quota_429_comes_before_any_stream(self):
        self.set_used(org_store.TIER_DAILY_LIMIT["free"])
        c, r = self.open_stream()
        self.assertEqual(r.status, 429)
        self.assertTrue(r.getheader("Content-Type").startswith("application/json"))
        self.assertIn("quota", json.loads(r.read()))
        c.close()
        self.assertEqual(self.stream_calls, 0)

    def test_bad_key_401_before_any_stream(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/chat", body=json.dumps(STREAM_HI),
                  headers={"Host": f"localhost:{self.port}", "Content-Type": "application/json",
                           "Authorization": "Bearer lca_wrong"})
        r = c.getresponse()
        r.read()  # closing with the reply unread sends a TCP RST on Windows (WinError 10054 in the server)
        self.assertIn(r.status, (401, 403))
        c.close()
        self.assertEqual(self.stream_calls, 0)

    def test_cors_headers_same_as_json_reply(self):
        origin = "https://lcacode.com"
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/chat", body=json.dumps(STREAM_HI),
                  headers={"Host": f"localhost:{self.port}", "Content-Type": "application/json",
                           "Origin": origin, "Authorization": f"Bearer {self.key}"})
        r = c.getresponse()
        r.read()
        c.close()
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Access-Control-Allow-Origin"), origin)
        self.assertEqual(r.getheader("Access-Control-Expose-Headers"), "Content-Type")


if __name__ == "__main__":
    unittest.main()

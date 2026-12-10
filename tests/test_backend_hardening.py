"""Option B backend hardening: quota, crash paths, store durability, health, sessions.

Each test here reproduces a finding of the backend audit (security, QA and
reliability agents) against the real loopback gateway or the real module.
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import org_store  # noqa: E402
from app import chat_rag, model_backend  # noqa: E402
from app.tier_params import validate_params  # noqa: E402
from lca_core.middleware import FairSlots  # noqa: E402

_spec = importlib.util.spec_from_file_location("app_server_hardening", ROOT / "deploy" / "gateway" / "app_server.example.py")
app = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app)

MODEL = "qwen2.5-coder:1.5b"


class Base(unittest.TestCase):
    env: dict = {}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.project, web = t / "project", t / "web"
        self.project.mkdir()
        web.mkdir()
        (web / "index.html").write_text("<h1>dash</h1>")
        org_store.create_user(self.project, "boss", "pw-123456789", "CEO")
        org_store.create_user(self.project, "dev", "pw-123456789", "USER", created_by_role="CEO")
        issued = org_store.create_api_key(self.project, "dev", "free", actor_role="CEO")
        self.key, self.key_id = issued["key"], issued["key_id"]
        self.gw = app.Gateway(self.project, web, t / "audit.log", env={"GOOGLE_CLIENT_SECRET": "s", **self.env},
                              exchange=lambda code, uri, secret: {"name": "Dev", "email": "dev@example.com"})
        self.calls = []

        def fake_generate(project_root, model, messages, num_ctx, options):
            self.calls.append({"model": model, "num_ctx": num_ctx, "options": options})
            return "ok"
        self.gw.generate = fake_generate
        self.gw.available_ram = lambda: 0   # RAM unknown: no free-RAM fallback unless a test sets it
        self.server = app.build_server(self.gw, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.gw.audit.close()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None, timeout=10):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        c.request(method, path, body=body, headers={"Host": f"localhost:{self.port}", **(headers or {})})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    def chat_raw(self, body: bytes | str, headers=None):
        return self.req("POST", "/api/chat", body, {"Content-Type": "application/json",
                                                    "Authorization": f"Bearer {self.key}", **(headers or {})})

    def chat(self, payload, headers=None):
        return self.chat_raw(json.dumps(payload), headers)

    def used(self) -> int:
        rec = next(k for k in org_store.list_api_keys(self.project) if k["key_id"] == self.key_id)
        return rec["used_today"] if rec["usage_date"] == org_store._today_str() else 0

    def set_used(self, n: int):
        org_store._write(self.project, lambda conn: conn.execute(
            "UPDATE org_api_keys SET used_today=?, usage_date=? WHERE key_id=?",
            (n, org_store._today_str(), self.key_id)))


HI = {"messages": [{"role": "user", "content": "hi"}]}


class QuotaTests(Base):
    env = {"LCA_CHAT_CONCURRENCY": "10"}

    def test_concurrent_requests_cannot_overspend(self):
        limit = org_store.TIER_DAILY_LIMIT["free"]
        self.set_used(limit - 1)

        def slow(*a, **kw):
            time.sleep(0.3)
            return "ok"
        self.gw.generate = slow
        codes = []
        threads = [threading.Thread(target=lambda: codes.append(self.chat(HI)[0])) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(codes), [200] + [429] * 9)
        self.assertEqual(self.used(), limit)

    def test_backend_failure_refunds(self):
        def down(*a, **kw):
            raise model_backend.BackendError("down")
        self.gw.generate = down
        self.assertEqual(self.chat(HI)[0], 502)
        self.assertEqual(self.used(), 0)

    def test_unexpected_backend_exception_is_502_and_refunds(self):
        def boom(*a, **kw):
            raise TimeoutError("timed out")
        self.gw.generate = boom
        status, _, data = self.chat(HI)
        self.assertEqual((status, json.loads(data)["error"]), (502, "model_unavailable"))
        self.assertEqual(self.used(), 0)

    def test_client_that_gave_up_is_not_charged(self):
        done = threading.Event()

        def slow(*a, **kw):
            time.sleep(0.6)
            done.set()
            return "late answer"
        self.gw.generate = slow
        body = json.dumps(HI).encode()
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(b"POST /api/chat HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\n"
                  + f"Authorization: Bearer {self.key}\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
        time.sleep(0.1)
        s.close()  # like Cloudflare giving up with a 524
        self.assertTrue(done.wait(5))
        time.sleep(0.3)
        self.assertEqual(self.used(), 0)

    def test_busy_refunds(self):
        self.gw.chat_slots = FairSlots(1)
        self.gw.chat_slots.acquire("someone else", 0)
        self.gw.chat_wait_s = 0.1
        self.assertEqual(self.chat(HI)[0], 503)
        self.assertEqual(self.used(), 0)


class CrashPathTests(Base):
    def test_nan_and_infinite_params(self):
        for raw in ('{"messages":[{"role":"user","content":"x"}],"params":{"temperature":NaN}}',
                    '{"messages":[{"role":"user","content":"x"}],"params":{"top_p":Infinity}}',
                    '{"messages":[{"role":"user","content":"x"}],"params":{"temperature":1e400}}'):
            self.assertEqual(self.chat_raw(raw)[0], 400, raw)
        self.assertEqual(self.calls, [])
        self.assertFalse(validate_params("free", {"temperature": float("nan")})[0])
        self.assertFalse(validate_params("free", {"max_tokens": float("inf")})[0])

    def test_deeply_nested_json(self):
        raw = '{"messages":' + "[" * 30_000 + "]" * 30_000 + "}"
        self.assertEqual(self.chat_raw(raw)[0], 400)
        self.assertEqual(self.req("GET", "/healthz")[0], 200)

    def test_lone_surrogate(self):
        raw = '{"messages":[{"role":"user","content":"\\ud800"}]}'
        self.assertEqual(self.chat_raw(raw)[0], 400)
        self.assertEqual(self.used(), 0)

    def test_null_byte_and_long_static_paths(self):
        h = {"Authorization": f"Bearer {self.key}"}
        self.assertEqual(self.req("GET", "/%00", headers=h)[0], 404)
        self.assertEqual(self.req("GET", "/" + "a" * 5000, headers=h)[0], 404)
        self.assertEqual(self.req("GET", "/", headers=h)[0], 200)

    def test_chunked_body_is_411(self):
        status, _, _ = self.req("POST", "/api/chat", None, {"Transfer-Encoding": "chunked"})
        self.assertEqual(status, 411)

    def test_other_methods_are_405(self):
        for method in ("PUT", "DELETE", "PATCH"):
            self.assertEqual(self.req(method, "/api/chat")[0], 405, method)

    def test_handler_has_socket_timeout(self):
        self.assertTrue(0 < (app.make_handler(self.gw).timeout or 0) <= 120)


class ModelTests(Base):
    def test_only_small_models(self):
        # A bigger or unknown model is never run: the default answers and the reply says so.
        for asked in ("qwen2.5-coder:7b", "llama3:70b"):
            status, _, body = self.chat({**HI, "model": asked})
            out = json.loads(body)
            self.assertEqual((status, out["model"], out["requested_model"], out["model_fallback"]),
                             (200, MODEL, asked, "not_offered"), asked)
            self.assertEqual(self.calls[-1]["model"], MODEL)
        self.assertEqual(self.chat({**HI, "model": 7})[0], 400)
        self.assertEqual(self.chat({**HI, "model": "x" * 200})[0], 400)
        for model in ("qwen2.5-coder:1.5b", "qwen2.5-coder:0.5b"):
            self.assertEqual(self.chat({**HI, "model": model})[0], 200, model)
        self.assertEqual(self.calls[-1]["model"], "qwen2.5-coder:0.5b")

    def test_auto_pins_the_default_and_whoami_agrees(self):
        self.assertEqual(self.chat({**HI, "model": "auto"})[0], 200)
        self.assertEqual(self.calls[-1]["model"], MODEL)
        me = json.loads(self.req("GET", "/api/whoami", headers={"Authorization": f"Bearer {self.key}"})[2])
        self.assertEqual(me["default_model"], MODEL)
        self.assertEqual(me["models"], ["qwen2.5-coder:1.5b", "qwen2.5-coder:0.5b"])

    def test_one_context_size_and_bounded_answer(self):
        self.chat(HI)
        self.chat({**HI, "params": {"num_ctx": 4096, "max_tokens": 2048}})
        self.assertEqual({c["num_ctx"] for c in self.calls}, {8192})
        self.assertTrue(all(c["options"]["num_predict"] <= app.CHAT_MAX_TOKENS for c in self.calls))
        self.assertLessEqual(app.CHAT_MAX_TOKENS, 800)


class BackendErrorTests(unittest.TestCase):
    def check(self, exc=None, value=None):
        def fake(*a, **kw):
            if exc:
                raise exc
            return value
        with mock.patch.object(model_backend, "call_ollama", fake):
            with self.assertRaises(model_backend.BackendError):
                model_backend.OllamaBackend().generate("m", [{"role": "user", "content": "x"}])

    def test_socket_and_protocol_errors_become_backend_errors(self):
        import http.client as hc
        for exc in (TimeoutError("t"), ConnectionResetError(), hc.RemoteDisconnected("gone"),
                    hc.IncompleteRead(b""), TypeError("list indices"), ValueError("bad")):
            self.check(exc=exc)

    def test_non_text_reply(self):
        self.check(value=None)
        self.check(value={"x": 1})

    def test_timeout_is_under_cloudflare_limit(self):
        self.assertLess(model_backend.OLLAMA_TIMEOUT_S, 100)


class RagTests(unittest.TestCase):
    def test_org_and_quota_files_never_indexed(self):
        with tempfile.TemporaryDirectory() as d:
            excluded = chat_rag._excluder(Path(d))
            for name in ("org.json", "org.json.bak", ".org.lock", "usage_quotas.json", "sub/org.json",
                         "data/lca.db", "data/lca.db-wal", "backups/org.json.20261206-101500.bak"):
                self.assertTrue(excluded(name), name)
            self.assertFalse(excluded("app/main.py"))


def _corrupt_db(project: Path) -> None:
    """Overwrite the key store with garbage, as a failing disk would."""
    path = project / "data" / "lca.db"
    for extra in (path.with_name("lca.db-wal"), path.with_name("lca.db-shm")):
        extra.unlink(missing_ok=True)
    path.write_bytes(b"not a database" * 100)


def _consume_many(project: str, key_id: str, n: int) -> None:
    sys.path.insert(0, str(ROOT))
    import org_store as store  # fresh import in the child process
    for _ in range(n):
        store.consume_quota(Path(project), key_id)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name)
        org_store.create_user(self.p, "boss", "pw-123456789", "CEO")
        self.issued = org_store.create_api_key(self.p, "boss", "free", actor_role="CEO")

    def tearDown(self):
        self.tmp.cleanup()

    def test_store_is_sqlite_wal_with_busy_timeout(self):
        conn = org_store._open(org_store._prepare(self.p))
        try:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertGreaterEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 1000)
        finally:
            conn.close()

    def test_corrupt_store_is_unhealthy_and_refuses_keys(self):
        self.assertTrue(org_store.store_health(self.p)["ok"])
        _corrupt_db(self.p)
        for fresh_process in (False, True):
            if fresh_process:
                org_store._PREPARED.clear()
                org_store.db._READY.clear()
            self.assertEqual(org_store.store_health(self.p), {"ok": False, "source": "unreadable"})
            self.assertIsNone(org_store.verify_api_key(self.p, self.issued["key"]))  # fail closed
            self.assertEqual(org_store.consume_quota(self.p, self.issued["key_id"]), (False, 0))

    def test_refund(self):
        key_id = self.issued["key_id"]
        before = org_store.consume_quota(self.p, key_id)[1]
        org_store.refund_quota(self.p, key_id)
        self.assertEqual(org_store.consume_quota(self.p, key_id)[1], before)

    def test_both_copies_of_the_store_match(self):
        # the gateway imports ./org_store.py, app.* imports app/org_store.py: same file, same database
        self.assertEqual((ROOT / "org_store.py").read_bytes(), (ROOT / "app" / "org_store.py").read_bytes())

    def test_two_processes_never_lose_an_update(self):
        import multiprocessing
        ctx = multiprocessing.get_context("spawn")
        procs = [ctx.Process(target=_consume_many, args=(str(self.p), self.issued["key_id"], 30)) for _ in range(2)]
        for pr in procs:
            pr.start()
        for pr in procs:
            pr.join(60)
            self.assertEqual(pr.exitcode, 0)
        rec = next(k for k in org_store.list_api_keys(self.p) if k["key_id"] == self.issued["key_id"])
        self.assertEqual(rec["used_today"], 60)


class ImportTests(unittest.TestCase):
    """The one-time move from org.json: the original stays, a dated copy goes to backups/."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = Path(self.tmp.name)
        self.raw = "lca_f_" + "k" * 40
        self.org = {
            "users": {"boss": {"role": "CEO", "password": "pbkdf2_sha256$1$aa$bb", "active": True}},
            "api_keys": {"key1": {"key_hash": org_store._hash_key(self.raw), "prefix": self.raw[:12],
                                  "owner": "boss", "tier": "free", "daily_limit": 100, "used_today": 7,
                                  "usage_date": org_store._today_str(), "active": True}},
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_import_keeps_keys_counters_and_the_original(self):
        text = json.dumps(self.org)
        (self.p / "org.json").write_text(text)
        rec = org_store.verify_api_key(self.p, self.raw)
        self.assertIsNotNone(rec)
        self.assertEqual(rec["owner"], "boss")
        self.assertEqual(org_store.consume_quota(self.p, "key1"), (True, 92))  # 7 used before + 1
        self.assertEqual((self.p / "org.json").read_text(), text)            # untouched
        self.assertEqual(len(list((self.p / "backups").glob("org.json.*.bak"))), 1)
        self.assertEqual(org_store.init_storage(self.p)["keys"], 1)

    def test_import_runs_once(self):
        (self.p / "org.json").write_text(json.dumps(self.org))
        org_store.init_storage(self.p)
        org_store.revoke_api_key(self.p, "key1", actor_role="CEO")
        org_store._PREPARED.clear()  # a new process
        org_store.init_storage(self.p)
        self.assertIsNone(org_store.verify_api_key(self.p, self.raw))  # not re-imported over the revoke

    def test_unreadable_org_json_is_skipped_not_marked(self):
        (self.p / "org.json").write_text("{trunc")
        self.assertIsNone(org_store.init_storage(self.p))
        self.assertTrue(org_store.store_health(self.p)["ok"])
        (self.p / "org.json").write_text(json.dumps(self.org))  # fixed by hand
        org_store._PREPARED.clear()
        self.assertIsNotNone(org_store.verify_api_key(self.p, self.raw))


class HealthTests(Base):
    def test_healthz_reports_and_needs_no_key(self):
        status, _, data = self.req("GET", "/healthz")
        body = json.loads(data)
        self.assertEqual(status, 200)
        self.assertEqual(body["store"], "ok")
        self.assertIn("model_backend", body)
        self.assertNotIn(self.key[:12], data.decode())

    def test_corrupt_store_fails_health(self):
        _corrupt_db(self.project)
        status, _, data = self.req("GET", "/healthz")
        self.assertEqual((status, json.loads(data)["store"]), (503, "unreadable"))

    def test_stuck_chat_slot_fails_health(self):
        self.gw.slot_started[object()] = time.monotonic() - 10_000
        self.assertEqual(self.req("GET", "/healthz")[0], 503)

    def test_public_health_for_the_hub(self):
        hub = {"Origin": "https://lcacode.com"}
        status, headers, data = self.req("GET", "/api/health", headers=hub)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "https://lcacode.com")
        self.assertEqual(set(json.loads(data)), {"status"})  # nothing beyond the status word
        self.assertIn(json.loads(data)["status"], ("ok", "degraded"))
        self.assertEqual(self.req("GET", "/api/health", headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.req("POST", "/api/health", "", hub)[0], 405)

    def test_public_health_is_cached(self):
        calls = []
        real = self.gw.health
        self.gw.health = lambda: (calls.append(1), real())[1]
        for _ in range(5):
            self.req("GET", "/api/health")
        self.assertEqual(len(calls), 1)

    def test_access_page_still_works(self):
        self.assertEqual(self.req("GET", "/access")[0], 200)


class SessionTests(Base):
    def cookie(self, headers):
        return headers.get("Set-Cookie", "").split(";")[0]

    def test_access_rotates_the_session_id(self):
        planted = self.gw.sessions.create()[0]
        status, headers, _ = self.req("POST", "/access", urllib.parse.urlencode({"key": self.key}),
                                      {"Content-Type": "application/x-www-form-urlencoded",
                                       "Cookie": f"lca_sid={planted}"})
        self.assertEqual(status, 302)
        new = self.cookie(headers).split("=", 1)[1]
        self.assertNotEqual(new, planted)
        self.assertIsNone(self.gw.sessions.get(planted))
        self.assertEqual(self.gw.sessions.get(new)["key"], self.key)

    def test_flood_of_sign_in_starts_keeps_logged_in_users(self):
        self.gw.sessions.cap = 50
        _, headers, _ = self.req("POST", "/access", urllib.parse.urlencode({"key": self.key}),
                                 {"Content-Type": "application/x-www-form-urlencoded"})
        sid = self.cookie(headers).split("=", 1)[1]
        for _ in range(120):
            self.gw.sessions.create()  # what /auth/google?mode=start does for a new browser
        self.assertIsNotNone(self.gw.sessions.get(sid))

    def test_sign_in_starts_are_rate_limited(self):
        codes = [self.req("GET", "/auth/google?mode=start")[0] for _ in range(40)]
        self.assertIn(429, codes)


if __name__ == "__main__":
    unittest.main()

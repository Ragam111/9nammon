"""Retrieved code in chat prompts (app/chat_rag.py + server/chat_hub wiring). No network."""

from __future__ import annotations

import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from localserver import LocalHTTPServer  # noqa: E402

import server  # noqa: E402
from app import chat_rag  # noqa: E402
from app.providers.base import ChatResponse, Usage  # noqa: E402
from lca_core.rag import estimate_tokens  # noqa: E402
from swarm_telemetry.loop import LoopError, check_model  # noqa: E402

SECRET_WORD = "zebrapassphrase"
USER = {"role": "USER", "username": "u"}


def _project(root: Path, enabled=True, **extra):
    cfg = {"CHAT_RAG_ENABLED": "1" if enabled else "0", **extra}
    (root / "config.json").write_text(json.dumps({**cfg, "note": f"verify bearer token {SECRET_WORD}"}),
                                      encoding="utf-8")
    (root / "gate.py").write_text("def verify_bearer_token(raw):\n    return raw.startswith('lca_')\n",
                                  encoding="utf-8")
    for name in (".env", "server.pem", "secrets.bin", "app_server.py"):
        (root / name).write_text(f"verify bearer token {SECRET_WORD}\n", encoding="utf-8")
    (root / "data").mkdir(exist_ok=True)
    (root / "data" / "leak.py").write_text(f"verify_bearer_token = '{SECRET_WORD}'\n", encoding="utf-8")


def _msgs(text="how do we verify the bearer token?"):
    return [{"role": "system", "content": "sys"}, {"role": "user", "content": text}]


class AugmentTests(unittest.TestCase):
    def setUp(self):
        chat_rag.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        chat_rag.reset()
        self.tmp.cleanup()

    def test_adds_one_system_message_after_system_without_secrets(self):
        _project(self.root)
        msgs = _msgs()
        out = chat_rag.augment(self.root, USER, msgs, 8192)
        self.assertEqual(len(msgs), 2)  # input untouched
        self.assertEqual([m["role"] for m in out], ["system", "system", "user"])
        self.assertIn("### gate.py", out[1]["content"])
        self.assertNotIn(SECRET_WORD, out[1]["content"])

    def test_off_guest_empty_and_budget(self):
        _project(self.root, enabled=False)
        m = _msgs()
        self.assertIs(chat_rag.augment(self.root, USER, m), m)
        chat_rag.reset()
        _project(self.root)
        for ident in (None, {"role": "GUEST"}):
            m = _msgs()
            self.assertIs(chat_rag.augment(self.root, ident, m), m)
        m = _msgs("kubernetes helm")
        self.assertIs(chat_rag.augment(self.root, USER, m), m)
        self.assertEqual(chat_rag.augment(self.root, USER, []), [])
        self.assertEqual(chat_rag.budget_for(self.root, 1000), 150)      # 15% of num_ctx
        self.assertEqual(chat_rag.budget_for(self.root, 100_000), 600)   # default cap
        out = chat_rag.augment(self.root, USER, _msgs(), 1000)
        ctx = out[1]["content"].split("\n\n", 1)[1]
        self.assertLessEqual(estimate_tokens(ctx), 150)

    def test_custom_root_and_bad_root(self):
        other = self.root / "workspace"
        other.mkdir()
        (other / "billing.py").write_text("def charge_invoice(): pass\n", encoding="utf-8")
        _project(self.root, CHAT_RAG_ROOT=str(other))
        out = chat_rag.augment(self.root, USER, _msgs("charge invoice"))
        self.assertIn("### billing.py", out[1]["content"])
        chat_rag.reset()
        _project(self.root, CHAT_RAG_ROOT=str(self.root / "missing"))
        m = _msgs()
        self.assertIs(chat_rag.augment(self.root, USER, m), m)

    def test_failure_never_breaks_chat(self):
        _project(self.root)
        m = _msgs()
        with mock.patch.object(chat_rag, "index_for", side_effect=RuntimeError("boom")):
            self.assertIs(chat_rag.augment(self.root, USER, m), m)

    def test_refresh_is_throttled(self):
        _project(self.root)
        idx = chat_rag.index_for(self.root.resolve(), now=100.0)
        (self.root / "new.py").write_text("def fresh_helper(): pass\n", encoding="utf-8")
        self.assertIs(chat_rag.index_for(self.root.resolve(), now=110.0), idx)
        self.assertEqual(idx.query("fresh helper"), [])
        chat_rag.index_for(self.root.resolve(), now=100.0 + chat_rag.REFRESH_S)
        self.assertEqual(idx.query("fresh helper")[0]["doc_id"], "new.py")


class ChatWiringTests(unittest.TestCase):
    def setUp(self):
        chat_rag.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _project(self.root)
        self.calls = []

        def chat(messages, model, *, provider, project_root=None, **_opts):
            self.calls.append([m if isinstance(m, dict) else {"role": m.role, "content": m.content}
                               for m in messages])
            return ChatResponse("ok", model, provider, Usage(3, 4, 7, False, "provider"), None)

        self.patch = mock.patch("app.providers.chat", chat)
        self.patch.start()
        handler = server.make_handler(self.root, None)
        self.auth = {"X-Auth-Token": handler.session_token}
        self.httpd = LocalHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.patch.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        chat_rag.reset()
        self.tmp.cleanup()

    def _post(self, path, payload):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        conn.request("POST", path, body=json.dumps(payload).encode(),
                     headers={"Content-Type": "application/json", **self.auth})
        resp = conn.getresponse()
        raw = resp.read().decode()
        conn.close()
        return resp.status, json.loads(raw) if raw else {}

    def _retrieved(self, messages):
        return [m["content"] for m in messages if m["role"] == "system" and "### gate.py" in m["content"]]

    def test_stateless_and_saved_conversation_get_context_once(self):
        q = "where do we verify the bearer token"
        st, _ = self._post("/api/chat", {"provider": "openai", "model": "gpt-4o-mini",
                                         "messages": [{"role": "user", "content": q}]})
        self.assertEqual(st, 200)
        self.assertEqual(len(self._retrieved(self.calls[-1])), 1)

        st, _ = self._post("/api/chat", {"provider": "openai", "model": "gpt-4o-mini", "rag": False,
                                         "messages": [{"role": "user", "content": q}]})
        self.assertEqual(self._retrieved(self.calls[-1]), [])

        st, created = self._post("/api/chat/conversations", {"title": "rag"})
        cid = created["conversation"]["id"]
        st, _ = self._post("/api/chat", {"conversation_id": cid, "content": q,
                                         "provider": "ollama", "model": "qwen"})
        self.assertEqual(st, 200)
        sent = self.calls[-1]
        self.assertEqual(len(self._retrieved(sent)), 1)
        self.assertTrue(all(SECRET_WORD not in m["content"] for m in sent))


class ModelPreflightTests(unittest.TestCase):
    def test_missing_model_names_the_fix(self):
        with self.assertRaises(LoopError) as cm:
            check_model("ollama", "qwen2.5-coder:1.5b", lister=lambda: [{"name": "llama3:latest"}])
        self.assertIn("ollama pull qwen2.5-coder:1.5b", str(cm.exception))
        self.assertIn("llama3", str(cm.exception))
        check_model("ollama", "llama3", lister=lambda: [{"name": "llama3:latest"}])
        check_model("anthropic", "anything", lister=lambda: [])

    def test_ollama_down(self):
        def down():
            raise OSError("refused")
        with self.assertRaises(LoopError) as cm:
            check_model("ollama", "x", lister=down)
        self.assertIn("ollama serve", str(cm.exception))


if __name__ == "__main__":
    unittest.main()

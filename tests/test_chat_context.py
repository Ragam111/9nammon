"""PR-B: the gateway fits a chat into num_ctx itself, so Ollama never cuts the system prompt
off the front, old turns go first, and the kept prefix stays stable for Ollama's prompt cache."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import chat_context as cc  # noqa: E402

SYS = {"role": "system", "content": "You are Local Code Assistant."}


def turns(n: int, size: int = 400) -> list:
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"question {i} " + "q" * size})
        out.append({"role": "assistant", "content": f"answer {i} " + "a" * size})
    return out


class EstimateTests(unittest.TestCase):
    def test_ascii_and_thai(self):
        self.assertEqual(cc.estimate_tokens(""), 0)
        self.assertEqual(cc.estimate_tokens("a" * 7), 2)
        self.assertEqual(cc.estimate_tokens("ก" * 10), 5)
        # never under the old 3-chars rule for Thai, not far over it for code
        self.assertGreaterEqual(cc.estimate_tokens("ก" * 300), 100)
        self.assertLessEqual(cc.estimate_tokens("x" * 350), 100)


class FitTests(unittest.TestCase):
    def test_a_short_chat_passes_unchanged(self):
        msgs = [SYS] + turns(2) + [{"role": "user", "content": "now?"}]
        out, info = cc.fit(msgs, 8192, 600)
        self.assertEqual(out, msgs)
        self.assertEqual((info["dropped"], info["shortened"], info["merged"]), (0, 0, 0))
        self.assertEqual(info["prompt_tokens"], cc.message_tokens(msgs))

    def test_long_chat_keeps_the_system_prompt_and_the_newest_question(self):
        msgs = [SYS] + turns(19, 3000) + [{"role": "user", "content": "the newest question"}]
        out, info = cc.fit(msgs, 8192, 600)
        self.assertEqual(out[0], SYS)
        self.assertEqual(out[-1]["content"], "the newest question")
        self.assertEqual(out[1]["role"], "user")  # never starts on a reply
        self.assertGreater(info["dropped"], 0)
        self.assertLessEqual(info["prompt_tokens"], info["budget"])
        self.assertLessEqual(cc.message_tokens(out), 8192 - 600)

    def test_older_replies_are_shortened_the_latest_is_not(self):
        long = "x" * 5000
        msgs = [SYS, {"role": "user", "content": "a"}, {"role": "assistant", "content": long},
                {"role": "user", "content": "b"}, {"role": "assistant", "content": long},
                {"role": "user", "content": "c"}]
        out, info = cc.fit(msgs, 32768, 600)
        self.assertEqual(info["shortened"], 1)
        self.assertIn("ตัดคำตอบเก่าตรงกลาง", out[2]["content"])
        self.assertLess(len(out[2]["content"]), 2600)
        self.assertEqual(out[4]["content"], long)

    def test_a_too_long_newest_message_is_cut_in_the_middle(self):
        text = "HEAD" + "z" * 60000 + "TAIL"
        out, info = cc.fit([SYS, {"role": "user", "content": text}], 8192, 600)
        self.assertTrue(out[-1]["content"].startswith("HEAD"))
        self.assertTrue(out[-1]["content"].endswith("TAIL"))
        self.assertIn("ตัดข้อความยาวตรงกลาง", out[-1]["content"])
        self.assertLessEqual(info["prompt_tokens"], info["budget"])

    def test_retrieved_code_gives_way_before_the_instructions(self):
        rag = {"role": "system", "content": "code:\n" + "c" * 40000}
        out, _ = cc.fit([SYS, rag, {"role": "user", "content": "q" * 8000}], 8192, 600)
        self.assertEqual(out[0], SYS)
        self.assertLessEqual(cc.message_tokens(out), 8192 - 600)

    def test_repeated_resend_and_blank_runs_are_tidied(self):
        msgs = [SYS, {"role": "user", "content": "fix it\n\n\n\n\nplease  "},
                {"role": "user", "content": "fix it\n\nplease"}]
        out, info = cc.fit(msgs, 8192, 600)
        self.assertEqual(info["merged"], 1)
        self.assertEqual(out[1:], [{"role": "user", "content": "fix it\n\nplease"}])

    def test_code_indentation_is_kept(self):
        code = "```py\ndef f():\n    return 1\n```"
        out, _ = cc.fit([SYS, {"role": "user", "content": code}], 8192, 600)
        self.assertEqual(out[-1]["content"], code)

    def test_input_is_not_mutated(self):
        msgs = [SYS] + turns(19, 3000) + [{"role": "user", "content": "q"}]
        before = [dict(m) for m in msgs]
        cc.fit(msgs, 8192, 600)
        self.assertEqual(msgs, before)

    def test_kept_prefix_is_stable_across_turns(self):
        """A sliding client window (the hub keeps 40 messages): the start of what is sent moves
        far less often than once per turn, so Ollama can reuse its cached prefix."""
        convo = turns(60, 800)
        starts = []
        for n in range(20, 58):
            window = convo[max(0, 2 * n - 39):2 * n] + [{"role": "user", "content": f"turn {n}"}]
            out, info = cc.fit([SYS] + window, 8192, 600)
            self.assertLessEqual(info["prompt_tokens"], info["budget"])
            starts.append(out[1]["content"])
        changes = sum(1 for a, b in zip(starts, starts[1:]) if a != b)
        self.assertLess(changes, len(starts) * 0.4)  # without anchors: every turn

    def test_budget_smaller_than_one_message_still_returns_the_question(self):
        out, info = cc.fit([SYS, {"role": "user", "content": "hello"}], 700, 600)
        self.assertEqual(out[-1]["role"], "user")
        self.assertEqual(info["dropped"], 0)



sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_backend_hardening import Base  # noqa: E402


class GatewayFitTests(Base):
    def test_long_chat_reaches_the_model_fitted_with_instructions_first(self):
        seen = []
        orig = self.gw.generate

        def spy(root, model, messages, num_ctx, options):
            seen.append(messages)
            return orig(root, model, messages, num_ctx, options)
        self.gw.generate = spy
        msgs = []
        for i in range(19):
            msgs += [{"role": "user", "content": f"q{i} " + "x" * 1500},
                     {"role": "assistant", "content": f"a{i} " + "y" * 1500}]
        msgs.append({"role": "user", "content": "the newest"})
        status, _, body = self.chat({"messages": msgs})
        self.assertEqual(status, 200, body)
        sent = seen[-1]
        self.assertEqual(sent[0]["role"], "system")
        self.assertEqual(sent[-1]["content"], "the newest")
        self.assertLessEqual(cc.message_tokens(sent), 8192 - 600)
        ctx = json.loads(body)["context"]
        self.assertEqual(ctx["num_ctx"], 8192)
        self.assertGreater(ctx["dropped_messages"], 0)
        self.assertLessEqual(ctx["prompt_tokens"], 8192)

    def test_short_chat_reports_nothing_dropped(self):
        status, _, body = self.chat({"messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["context"]["dropped_messages"], 0)


class KeepAliveTests(unittest.TestCase):
    def test_keep_alive_is_only_sent_when_configured(self):
        import os
        from unittest import mock

        import local_coder
        self.assertNotIn("keep_alive", local_coder.get_tuning_options(8192))
        with mock.patch.dict(os.environ, {"LCA_OLLAMA_KEEP_ALIVE": ""}):
            self.assertIsNone(local_coder.ollama_keep_alive())
            self.assertEqual(local_coder.with_keep_alive({}), {})
        for good in ("5m", "1h", "0", "-1", "90s"):
            with mock.patch.dict(os.environ, {"LCA_OLLAMA_KEEP_ALIVE": good}):
                self.assertEqual(local_coder.with_keep_alive({}), {"keep_alive": good})
        for bad in ("forever", "5 m", "1d", "999999h"):
            with mock.patch.dict(os.environ, {"LCA_OLLAMA_KEEP_ALIVE": bad}):
                self.assertIsNone(local_coder.ollama_keep_alive())

    def test_call_ollama_sends_keep_alive_outside_options(self):
        import io
        from unittest import mock

        import local_coder
        sent = {}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=None):
            sent.update(json.loads(req.data))
            return Resp(json.dumps({"message": {"content": "ok"}}).encode())
        import os
        with mock.patch.object(local_coder.urllib.request, "urlopen", fake_urlopen), \
                mock.patch.dict(os.environ, {"LCA_OLLAMA_KEEP_ALIVE": "30m"}):
            local_coder.call_ollama("m", [{"role": "user", "content": "hi"}], 8192)
        self.assertEqual(sent["keep_alive"], "30m")
        self.assertIn("keep_alive", sent)
        self.assertNotIn("keep_alive", sent["options"])


class DesktopServerFitTests(unittest.TestCase):
    def test_desktop_chat_is_fitted_and_odd_input_passes_through(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("lca_root_server_for_fit", ROOT / "server.py")
        srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(srv)
        long = [SYS] + turns(19, 3000) + [{"role": "user", "content": "newest"}]
        out = srv._fit_chat(long, 8192)
        self.assertEqual(out[0], SYS)
        self.assertEqual(out[-1]["content"], "newest")
        self.assertLess(len(out), len(long))
        odd = [SYS, {"role": "user", "content": "x", "images": ["..."]}]
        self.assertIs(srv._fit_chat(odd, 8192), odd)
        self.assertIs(srv._fit_chat(long, "big"), long)


if __name__ == "__main__":
    unittest.main()

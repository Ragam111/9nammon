"""The specialized suite (lca-tech, lca-pro, lca-core-reasoner, lca-exec): released per name by
scripts/model_refresh.py into data/models.json, offered and routed by the gateway, with a clean
fallback to the default for unknown or unreleased names, low free RAM, or a fine-tune that fails
at once. Every reply names the model that actually answered."""
from __future__ import annotations

import http.client
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import model_refresh as mr  # noqa: E402
from app import resource_budget as rb  # noqa: E402
from app import trained_model as tm  # noqa: E402
from test_backend_hardening import Base  # noqa: E402
from test_trained_model import FakeOllama  # noqa: E402

SHA = "b" * 64
GB = rb.GB
STOCK_BASES = {"qwen2.5-coder:1.5b": "qwen2.5-coder:1.5b", "qwen2.5-coder:0.5b": "qwen2.5-coder:0.5b"}


def entry(name, **kw):
    return {"tag": f"{name}:latest", "base": "qwen2.5-coder:1.5b", "sha256": SHA, **kw}


def suite_file(*names, lca_ai=False, **extra):
    doc = {"v": 1, "suite": {n: entry(n) for n in names}}
    if lca_ai:
        doc.update(tag="lca-ai:latest", base="qwen2.5-coder:1.5b", sha256="a" * 64)
    doc["suite"].update(extra)
    return json.dumps(doc)


class SuiteRecordTests(unittest.TestCase):
    def test_suite_only_file_offers_the_suite_in_order(self):
        r = tm.parse(suite_file("lca-exec", "lca-tech"))
        self.assertIsNone(r["tag"])
        models, default = tm.chat_models(r)
        self.assertEqual(models, tm.STOCK_MODELS + ("lca-tech:latest", "lca-exec:latest"))
        self.assertEqual(default, "qwen2.5-coder:1.5b")
        self.assertEqual(tm.bases(models, r)["lca-exec:latest"], "qwen2.5-coder:1.5b")

    def test_all_four_names_and_lca_ai(self):
        r = tm.parse(suite_file(*tm.SUITE_NAMES, lca_ai=True))
        models, _ = tm.chat_models(r)
        self.assertEqual(models[2:], ("lca-ai:latest", "lca-tech:latest", "lca-pro:latest",
                                      "lca-core-reasoner:latest", "lca-exec:latest"))
        info = tm.model_info(models, r)
        self.assertEqual([info[m]["label"] for m in models[2:]],
                         ["LCA AI", "LCA Tech", "LCA Pro", "LCA Core Reasoner", "LCA Exec"])
        self.assertTrue(all(info[m]["trained"] for m in models[2:]))
        self.assertNotIn("sha256", json.dumps(info))

    def test_bad_entries_are_dropped_one_by_one(self):
        r = tm.parse(suite_file("lca-tech",
                                **{"lca-pro": entry("lca-pro", base="qwen2.5-coder:7b"),
                                   "lca-exec": entry("lca-tech"),            # tag of another name
                                   "lca-core-reasoner": entry("lca-core-reasoner", sha256="x"),
                                   "lca-huge": entry("lca-huge")}))
        self.assertEqual(list(r["suite"]), ["lca-tech"])
        self.assertIsNone(tm.parse(suite_file(**{"lca-pro": entry("lca-pro", base="qwen2.5-coder:7b")})))
        # A bad lca-ai record still refuses the whole file, as before.
        bad_top = json.loads(suite_file("lca-tech"))
        bad_top.update(tag="lca-ai:latest", base="qwen2.5-coder:7b", sha256="a" * 64)
        self.assertIsNone(tm.parse(json.dumps(bad_top)))

    def test_a_suite_default(self):
        r = tm.parse(suite_file(**{"lca-pro": entry("lca-pro", default=True)}))
        self.assertEqual(tm.chat_models(r)[1], "lca-pro:latest")

    def test_resolve(self):
        models = tm.STOCK_MODELS + ("lca-tech:latest",)
        d = "qwen2.5-coder:1.5b"
        self.assertEqual(tm.resolve(None, models, d), (d, None))
        self.assertEqual(tm.resolve("auto", models, d), (d, None))
        self.assertEqual(tm.resolve("lca-tech", models, d), ("lca-tech:latest", None))
        self.assertEqual(tm.resolve("lca-tech:latest", models, d), ("lca-tech:latest", None))
        self.assertEqual(tm.resolve("qwen2.5-coder:0.5b", models, d), ("qwen2.5-coder:0.5b", None))
        for unreleased in ("lca-pro", "lca-exec:latest", "lca-tech:20260101-deadbeef"):
            self.assertEqual(tm.resolve(unreleased, models, d), (d, "not_offered"), unreleased)
        # outside the allowlist: refused, never a fallback (CLAUDE.md: no 7b or larger)
        for refused in ("qwen2.5-coder:7b", "qwen2.5-coder:32b", "qwen2.5-coder", "llama3:70b",
                        "lca-ai:latest", "lca-huge", "lca-pro:../x"):
            self.assertEqual(tm.resolve(refused, models, d), (None, None), refused)


class PickOfferedTests(unittest.TestCase):
    bases = {**STOCK_BASES, "lca-tech:latest": "qwen2.5-coder:1.5b", "lca-pro:latest": "qwen2.5-coder:1.5b"}

    def pick(self, model, avail, loaded=None):
        return rb.pick_offered(model, self.bases, avail=avail, loaded=loaded)

    def test_unknown_ram_or_enough_ram_keeps_the_model(self):
        self.assertEqual(self.pick("lca-tech:latest", 0)["model"], "lca-tech:latest")
        self.assertEqual(self.pick("lca-tech:latest", int(2.3 * GB)), {
            "model": "lca-tech:latest", "reason": None, "available_ram": int(2.3 * GB), "fits": True})

    def test_low_ram_falls_back_to_the_small_stock_model(self):
        out = self.pick("lca-tech:latest", int(1.9 * GB))
        self.assertEqual((out["model"], out["reason"], out["fits"]), ("qwen2.5-coder:0.5b", "low_ram", True))
        out = self.pick("lca-tech:latest", int(0.5 * GB))   # nothing fits: smallest, best effort
        self.assertEqual((out["model"], out["reason"], out["fits"]), ("qwen2.5-coder:0.5b", "low_ram", False))
        out = self.pick("qwen2.5-coder:0.5b", int(0.5 * GB))
        self.assertEqual((out["model"], out["reason"]), ("qwen2.5-coder:0.5b", None))

    def test_the_loaded_model_gives_its_ram_back(self):
        # One model loaded at a time: asking for it again needs nothing, a switch frees its RAM.
        self.assertEqual(self.pick("lca-tech:latest", int(1.5 * GB), loaded="lca-tech:latest")["model"],
                         "lca-tech:latest")
        self.assertEqual(self.pick("lca-pro:latest", int(1.5 * GB), loaded="lca-tech:latest")["model"],
                         "lca-pro:latest")
        self.assertEqual(self.pick("lca-pro:latest", int(1.5 * GB), loaded="qwen2.5-coder:0.5b")["model"],
                         "qwen2.5-coder:0.5b")

    def test_never_a_model_that_is_not_offered(self):
        for avail in (0, int(0.1 * GB), int(64 * GB)):
            for m in self.bases:
                self.assertIn(self.pick(m, avail)["model"], self.bases)
        self.assertNotIn("qwen2.5-coder:7b", {self.pick(m, int(64 * GB))["model"] for m in self.bases})


class SuiteRefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.data = self.dir / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def gguf(self, name, body):
        p = self.dir / name
        p.write_bytes(b"GGUF" + body)
        return p

    def cli(self, *args, fake):
        lines = []
        code = mr.main(["--data-dir", str(self.data), *args], run=fake, log=lines.append)
        return code, json.loads(lines[-1]), lines

    def test_each_name_has_its_own_tag_record_and_rollback(self):
        fake = FakeOllama()
        base = ("--base", "qwen2.5-coder:1.5b", "--apply")
        code, ai, _ = self.cli("release", str(self.gguf("ai.gguf", b"ai")), *base, fake=fake)
        self.assertEqual(code, 0)
        code, t1, _ = self.cli("release", str(self.gguf("t1.gguf", b"t1")), "--name", "lca-tech", *base, fake=fake)
        self.assertEqual((code, t1["name"]), (0, "lca-tech"))
        self.assertTrue(t1["tag"].startswith("lca-tech:"))
        self.assertIn("lca-tech:latest", fake.tags)
        rec = tm.load(self.data)
        self.assertEqual(rec["tag"], "lca-ai:latest")          # lca-ai kept
        self.assertEqual(rec["suite"]["lca-tech"]["tag"], "lca-tech:latest")
        # a second lca-tech release prunes only lca-tech tags, never lca-ai's
        code, t2, _ = self.cli("release", str(self.gguf("t2.gguf", b"t2")), "--name", "lca-tech", *base, fake=fake)
        self.assertEqual(t2["previous"], t1["tag"])
        self.assertIn(ai["tag"], fake.tags)
        code, t3, _ = self.cli("release", str(self.gguf("t3.gguf", b"t3")), "--name", "lca-tech", *base, fake=fake)
        self.assertNotIn(t1["tag"], fake.tags)
        self.assertIn(ai["tag"], fake.tags)
        code, back, _ = self.cli("rollback", "--name", "lca-tech", "--apply", fake=fake)
        self.assertEqual((code, back["tag"]), (0, t2["tag"]))
        self.assertEqual(tm.load(self.data)["suite"]["lca-tech"]["sha256"], mr.sha256_of(self.dir / "t2.gguf"))
        self.assertEqual(self.cli("rollback", "--apply", fake=fake)[0], 2)   # lca-ai has no previous
        # a suite default takes over from lca-ai's
        self.cli("release", str(self.gguf("ai2.gguf", b"ai2")), "--default", *base, fake=fake)
        self.assertEqual(tm.chat_models(tm.load(self.data))[1], "lca-ai:latest")
        self.cli("release", str(self.gguf("x.gguf", b"x")), "--name", "lca-exec", "--default", *base, fake=fake)
        self.assertEqual(tm.chat_models(tm.load(self.data))[1], "lca-exec:latest")
        # off per name; the file goes when nothing is left
        self.cli("off", "--name", "lca-exec", "--apply", fake=fake)
        self.assertNotIn("lca-exec", tm.load(self.data)["suite"])
        self.cli("off", "--apply", fake=fake)
        rec = tm.load(self.data)
        self.assertEqual((rec["tag"], list(rec["suite"])), (None, ["lca-tech"]))
        self.cli("off", "--name", "lca-tech", "--apply", fake=fake)
        self.assertFalse(tm.models_file(self.data).exists())

    def test_weekly_per_name_and_the_size_rules_still_hold(self):
        fake = FakeOllama()
        inbox = self.dir / "lca-pro"
        inbox.mkdir()
        (inbox / "w1.gguf").write_bytes(b"GGUFpro")
        code, out, lines = self.cli("weekly", "--name", "lca-pro", "--inbox", str(inbox), "--base",
                                    "qwen2.5-coder:0.5b", fake=fake)
        self.assertEqual((code, out["dry_run"], fake.cmds), (0, True, []))
        self.assertTrue(any(" create lca-pro:" in ln for ln in lines))
        code, out, _ = self.cli("weekly", "--name", "lca-pro", "--inbox", str(inbox), "--base",
                                "qwen2.5-coder:0.5b", "--apply", fake=fake)
        self.assertEqual((code, tm.load(self.data)["suite"]["lca-pro"]["base"]), (0, "qwen2.5-coder:0.5b"))
        self.assertEqual(self.cli("release", str(inbox / "w1.gguf"), "--name", "lca-pro", "--base",
                                  "qwen2.5-coder:7b", "--apply", fake=fake)[0], 2)
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            mr.main(["release", str(inbox / "w1.gguf"), "--name", "lca-huge", "--base", "qwen2.5-coder:1.5b"],
                    run=fake, log=lambda *_: None)


class GatewaySuiteTests(Base):
    def setUp(self):
        super().setUp()
        f = tm.models_file(self.project)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(suite_file("lca-tech", "lca-exec"))
        self.auth = {"Authorization": f"Bearer {self.key}"}

    def ask(self, model, **extra):
        status, _, body = self.chat({"messages": [{"role": "user", "content": "hi"}], "model": model, **extra})
        return status, json.loads(body)

    def test_whoami_offers_the_released_suite(self):
        me = json.loads(self.req("GET", "/api/whoami", headers=self.auth)[2])
        self.assertEqual(me["models"][2:], ["lca-tech:latest", "lca-exec:latest"])
        self.assertEqual(me["model_info"]["lca-exec:latest"]["label"], "LCA Exec")
        self.assertEqual(me["default_model"], "qwen2.5-coder:1.5b")

    def test_routes_by_name_and_says_who_answered(self):
        for asked, ran in (("lca-tech", "lca-tech:latest"), ("lca-exec:latest", "lca-exec:latest")):
            status, out = self.ask(asked)
            self.assertEqual((status, out["model"], self.calls[-1]["model"]), (200, ran, ran), asked)
            self.assertNotIn("model_fallback", out)
            self.assertNotIn("requested_model", out)

    def test_a_7b_or_unknown_model_is_refused_with_400(self):
        for asked in ("qwen2.5-coder:7b", "qwen2.5-coder:14b", "llama3:70b", "no-such-model"):
            status, out = self.ask(asked)
            self.assertEqual((status, out["error"]), (400, "model_not_allowed"), asked)
            self.assertNotIn(asked, out["models"])
        self.assertEqual(self.calls, [])                       # nothing ran

    def test_unreleased_suite_names_fall_back_to_the_default(self):
        for asked in ("lca-pro", "lca-core-reasoner:latest"):
            status, out = self.ask(asked)
            self.assertEqual((status, out["model"], out["requested_model"], out["model_fallback"]),
                             (200, "qwen2.5-coder:1.5b", asked, "not_offered"), asked)
            self.assertEqual(self.calls[-1]["model"], "qwen2.5-coder:1.5b")

    def test_low_free_ram_uses_the_small_model(self):
        self.gw.available_ram = lambda: int(1.9 * GB)
        status, out = self.ask("lca-tech")
        self.assertEqual((status, out["model"], out["requested_model"], out["model_fallback"]),
                         (200, "qwen2.5-coder:0.5b", "lca-tech:latest", "low_ram"))
        self.assertEqual(self.calls[-1]["model"], "qwen2.5-coder:0.5b")
        # once a 1.5b-class model is loaded, switching between suite models needs no extra RAM
        self.gw.answered_with("lca-tech:latest")
        self.gw.available_ram = lambda: int(1.3 * GB)
        status, out = self.ask("lca-exec")
        self.assertEqual((out["model"], out.get("model_fallback")), ("lca-exec:latest", None))

    def test_a_fine_tune_that_fails_at_once_is_answered_by_the_default(self):
        def gen(project_root, model, messages, num_ctx, options):
            self.calls.append({"model": model})
            if model == "lca-tech:latest":
                raise RuntimeError("model 'lca-tech:latest' not found")
            return "ok"
        self.gw.generate = gen
        status, out = self.ask("lca-tech")
        self.assertEqual((status, out["model"], out["requested_model"], out["model_fallback"]),
                         (200, "qwen2.5-coder:1.5b", "lca-tech:latest", "model_failed"))
        self.assertEqual([c["model"] for c in self.calls], ["lca-tech:latest", "qwen2.5-coder:1.5b"])

    def test_the_default_failing_is_still_a_clean_502_without_a_retry(self):
        def gen(project_root, model, messages, num_ctx, options):
            self.calls.append({"model": model})
            raise RuntimeError("down")
        self.gw.generate = gen
        status, out = self.ask("qwen2.5-coder:1.5b")
        self.assertEqual((status, out["error"]), (502, "model_unavailable"))
        self.assertEqual(len(self.calls), 1)

    def test_stream_retries_a_missing_fine_tune_and_says_so(self):
        seen = []

        def stream(project_root, model, messages, num_ctx, options):
            seen.append(model)
            if model == "lca-exec:latest":
                raise RuntimeError("not found")
            yield ("delta", "hi")
            yield ("done", {"prompt_tokens": 5, "completion_tokens": 1})
        self.gw.stream_events = stream
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/chat",
                  body=json.dumps({"messages": [{"role": "user", "content": "hi"}], "model": "lca-exec",
                                   "stream": True}),
                  headers={"Host": f"localhost:{self.port}", "Content-Type": "application/json", **self.auth})
        r = c.getresponse()
        lines = [json.loads(x) for x in r.read().splitlines() if x.strip()]
        c.close()
        final = lines[-1]
        self.assertEqual((r.status, final["done"], final["model"], final["requested_model"], final["model_fallback"]),
                         (200, True, "qwen2.5-coder:1.5b", "lca-exec:latest", "model_failed"))
        self.assertEqual(seen, ["lca-exec:latest", "qwen2.5-coder:1.5b"])


if __name__ == "__main__":
    unittest.main()

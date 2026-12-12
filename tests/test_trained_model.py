"""LCA AI: the operator's trained model, released weekly by scripts/model_refresh.py and
offered by the gateway through data/models.json (no compose change, 1.5b/0.5b bases only)."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import model_refresh as mr  # noqa: E402
from app import trained_model as tm  # noqa: E402

SHA = "a" * 64
BKK = timezone(timedelta(hours=7))


def record(**kw):
    return json.dumps({"v": 1, "tag": "lca-ai:latest", "base": "qwen2.5-coder:1.5b", "sha256": SHA, **kw})


class RecordTests(unittest.TestCase):
    def test_valid_record(self):
        r = tm.parse(record(default=True, released="2026-12-09T15:00:00+07:00"))
        self.assertEqual((r["tag"], r["default"]), ("lca-ai:latest", True))
        self.assertEqual(tm.chat_models(r), (tm.STOCK_MODELS + ("lca-ai:latest",), "lca-ai:latest"))
        self.assertEqual(tm.chat_models(tm.parse(record()))[1], "qwen2.5-coder:1.5b")

    def test_model_info_labels(self):
        r = tm.parse(record(released="2026-12-09T15:00:00+07:00"))
        info = tm.model_info(tm.chat_models(r)[0], r)
        self.assertEqual(info["lca-ai:latest"], {"label": "LCA AI", "trained": True,
                                                 "released": "2026-12-09", "base": "qwen2.5-coder:1.5b"})
        self.assertEqual(info["qwen2.5-coder:1.5b"], {"label": "Qwen2.5 Coder 1.5B", "trained": False,
                                                      "released": None, "base": None})
        self.assertEqual(info["qwen2.5-coder:0.5b"]["label"], "Qwen2.5 Coder 0.5B")
        self.assertIsNone(tm.model_info(["lca-ai:latest"], tm.parse(record(released="soon")))["lca-ai:latest"]["released"])
        self.assertEqual(list(tm.model_info(tm.STOCK_MODELS, None)), list(tm.STOCK_MODELS))

    def test_bigger_bases_and_other_tags_are_refused(self):
        for bad in (record(base="qwen2.5-coder:7b"), record(tag="llama3:70b"), record(tag="lca-ai:../x"),
                    record(sha256="xyz"), json.dumps({"v": 2}), "not json", "[]"):
            self.assertIsNone(tm.parse(bad), bad)
        self.assertEqual(tm.chat_models(None), (tm.STOCK_MODELS, "qwen2.5-coder:1.5b"))

    def test_load_missing_or_huge_file(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(tm.load(d))
            f = tm.models_file(d)
            f.parent.mkdir(parents=True)
            f.write_text(record() + " " * (tm.MAX_FILE_BYTES + 1))
            self.assertIsNone(tm.load(d))
            f.write_text(record())
            self.assertEqual(tm.load(d)["sha256"], SHA)


class FakeOllama:
    """Stands in for subprocess.run: records commands, answers like ollama would."""

    def __init__(self, smoke="OK"):
        self.cmds, self.smoke = [], smoke
        self.tags = {"qwen2.5-coder:1.5b"}

    def __call__(self, cmd, capture_output=True, text=True, timeout=None, encoding=None, errors=None):
        # ollama prints UTF-8; a Thai Windows locale (cp874) must not crash the reader thread.
        assert (encoding, errors) == ("utf-8", "replace"), (encoding, errors)
        self.cmds.append(cmd)
        args = None
        if cmd[0] == "ollama":
            args = cmd[1:]
        elif "exec" in cmd:
            rest = cmd[cmd.index("exec") + 3:]          # exec -T <service> <program> ...
            args = rest[1:] if rest[:1] == ["ollama"] else None
        out = ""
        if args is not None:
            if args[:1] == ["show"]:
                out = 'FROM /blobs/base\nTEMPLATE """{{ .System }}\n{{ .Prompt }}"""\nPARAMETER stop "<|im_end|>"\nLICENSE x\n'
            elif args[:1] == ["create"]:
                self.tags.add(args[1])
            elif args[:1] == ["run"]:
                out = self.smoke
            elif args[:1] == ["cp"]:
                self.tags.add(args[2])
            elif args[:1] == ["rm"]:
                self.tags.discard(args[1])
            elif args[:1] == ["list"]:
                out = "NAME ID SIZE MODIFIED\n" + "\n".join(f"{t} x 1GB now" for t in sorted(self.tags))
        return subprocess.CompletedProcess(cmd, 0, out, "")


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.data = self.dir / "data"

    def tearDown(self):
        self.tmp.cleanup()

    def gguf(self, name="m.gguf", body=b"weights"):
        p = self.dir / name
        p.write_bytes(b"GGUF" + body)
        return p

    def cli(self, *args, fake=None):
        fake = fake or FakeOllama()
        lines = []
        code = mr.main(["--data-dir", str(self.data), *args], run=fake, log=lines.append)
        return code, json.loads(lines[-1]), lines, fake

    def test_check_refuses_big_models_and_non_gguf(self):
        with self.assertRaises(ValueError):
            mr.check_gguf(self.gguf(), "qwen2.5-coder:7b")
        bad = self.dir / "x.gguf"
        bad.write_bytes(b"ZZZZ")
        with self.assertRaises(ValueError):
            mr.check_gguf(bad, "qwen2.5-coder:1.5b")
        code, out, _, _ = self.cli("check", str(self.gguf()), "--base", "qwen2.5-coder:0.5b")
        self.assertEqual((code, out["base"]), (0, "qwen2.5-coder:0.5b"))
        self.assertEqual(self.cli("check", str(bad), "--base", "qwen2.5-coder:1.5b")[0], 2)

    def test_dry_run_changes_nothing(self):
        code, out, lines, fake = self.cli("release", str(self.gguf()), "--base", "qwen2.5-coder:1.5b")
        self.assertEqual((code, out["dry_run"]), (0, True))
        self.assertEqual(fake.cmds, [])
        self.assertFalse(tm.models_file(self.data).exists())
        self.assertTrue(any("docker compose" in ln and " create lca-ai:" in ln for ln in lines))

    def test_apply_works_after_the_subcommand_as_the_docs_show(self):
        # The docstring, deploy/README.md and the cron line put --apply last.
        for args in (["--apply", "release", str(self.gguf("a.gguf", b"one")), "--base", "qwen2.5-coder:1.5b"],
                     ["release", str(self.gguf("b.gguf", b"two")), "--base", "qwen2.5-coder:1.5b", "--apply"]):
            fake = FakeOllama()
            code, out, _, _ = self.cli(*args, fake=fake)
            self.assertEqual((code, out.get("dry_run")), (0, None), args)
            self.assertTrue(fake.cmds, args)
            self.assertEqual(tm.load(self.data)["sha256"], out["sha256"], args)
        # Without --apply anywhere it stays a dry run, and --data-dir after the subcommand is honoured.
        other = self.dir / "other"
        code, out, _, fake = self.cli("release", str(self.gguf()), "--base", "qwen2.5-coder:1.5b")
        self.assertEqual((code, out["dry_run"], fake.cmds), (0, True, []))
        code, _, _, _ = self.cli("off", "--data-dir", str(other), "--apply")
        self.assertEqual(code, 0)
        # off removes the record of the dir it is given; the first --data-dir must be left alone
        self.assertTrue(tm.models_file(self.data).exists())
        code, _, _, _ = self.cli("off", "--apply")
        self.assertFalse(tm.models_file(self.data).exists())

    def test_release_then_weekly_then_rollback(self):
        first = self.gguf("week1.gguf", b"one")
        code, out, _, fake = self.cli("--apply", "release", str(first), "--base", "qwen2.5-coder:1.5b")
        self.assertEqual(code, 0, out)
        rec = tm.load(self.data)
        self.assertEqual((rec["tag"], rec["default"]), ("lca-ai:latest", False))
        self.assertIn(out["tag"], fake.tags)
        create = next(c for c in fake.cmds if "create" in c)
        self.assertIn("-f", create)
        # weekly: same file -> nothing changes
        inbox = self.dir / "inbox"
        inbox.mkdir()
        (inbox / "week1.gguf").write_bytes(first.read_bytes())
        code, out2, _, _ = self.cli("--apply", "weekly", "--inbox", str(inbox), "--base", "qwen2.5-coder:1.5b",
                                    fake=fake)
        self.assertEqual(out2["action"], "unchanged")
        # a new file -> released, the old one kept as previous
        (inbox / "week2.gguf").write_bytes(b"GGUFtwo")
        code, out3, _, _ = self.cli("--apply", "weekly", "--inbox", str(inbox), "--base", "qwen2.5-coder:1.5b",
                                    "--default", fake=fake)
        self.assertEqual(out3["action"], "released")
        self.assertEqual(out3["previous"], out["tag"])
        self.assertTrue(tm.load(self.data)["default"])
        code, back, _, _ = self.cli("--apply", "rollback", fake=fake)
        self.assertEqual((code, back["tag"]), (0, out["tag"]))
        self.assertEqual(tm.load(self.data)["sha256"], mr.sha256_of(first))
        self.assertEqual(self.cli("--apply", "rollback", fake=fake)[0], 2)  # only one step back

    def test_failed_smoke_test_keeps_latest(self):
        fake = FakeOllama(smoke="")
        code, out, _, _ = self.cli("--apply", "release", str(self.gguf()), "--base", "qwen2.5-coder:1.5b",
                                   fake=fake)
        self.assertEqual(code, 1)
        self.assertIn("smoke", out["error"])
        self.assertNotIn("lca-ai:latest", fake.tags)
        self.assertFalse(tm.models_file(self.data).exists())

    def test_empty_inbox_and_off(self):
        self.assertEqual(self.cli("weekly", "--inbox", str(self.dir / "none"), "--base",
                                  "qwen2.5-coder:1.5b")[1]["action"], "nothing_new")
        self.cli("--apply", "release", str(self.gguf()), "--base", "qwen2.5-coder:1.5b")
        self.assertTrue(tm.models_file(self.data).exists())
        self.cli("--apply", "off")
        self.assertFalse(tm.models_file(self.data).exists())

    def test_modelfile_keeps_template_and_parameters(self):
        base = 'FROM /blobs/x\nTEMPLATE """a\nb"""\nPARAMETER stop "<|im_end|>"\nSYSTEM one line\n'
        mf = mr.modelfile(base, "/root/.ollama/lca-import/w.gguf")
        self.assertTrue(mf.startswith("FROM /root/.ollama/lca-import/w.gguf\n"))
        self.assertNotIn("/blobs/x", mf)
        self.assertIn('TEMPLATE """a\nb"""', mf)
        self.assertIn('PARAMETER stop "<|im_end|>"', mf)

    def test_host_mode_uses_plain_ollama(self):
        fake = FakeOllama()
        code, _, _, _ = self.cli("--ollama-host", "--apply", "release", str(self.gguf()), "--base",
                                 "qwen2.5-coder:1.5b", fake=fake)
        self.assertEqual(code, 0)
        self.assertTrue(all(c[0] == "ollama" for c in fake.cmds))


from test_backend_hardening import Base  # noqa: E402


class GatewayModelsTests(Base):
    def test_trained_model_appears_without_a_restart_and_goes_away(self):
        auth = {"Authorization": f"Bearer {self.key}"}
        me = json.loads(self.req("GET", "/api/whoami", headers=auth)[2])
        self.assertNotIn("lca-ai:latest", me["models"])
        self.assertEqual(me["model_info"]["qwen2.5-coder:1.5b"]["label"], "Qwen2.5 Coder 1.5B")
        f = tm.models_file(self.project)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(record(default=True))
        me = json.loads(self.req("GET", "/api/whoami", headers=auth)[2])
        self.assertEqual((me["models"][-1], me["default_model"]), ("lca-ai:latest", "lca-ai:latest"))
        self.assertEqual(me["model_info"]["lca-ai:latest"],
                         {"label": "LCA AI", "trained": True, "released": None, "base": "qwen2.5-coder:1.5b"})
        self.assertNotIn("sha256", json.dumps(me["model_info"]))
        status, _, _ = self.chat({"messages": [{"role": "user", "content": "hi"}], "model": "lca-ai:latest"})
        self.assertEqual(status, 200)
        self.assertEqual(self.calls[-1]["model"], "lca-ai:latest")
        f.unlink()
        status, _, body = self.chat({"messages": [{"role": "user", "content": "hi"}], "model": "lca-ai:latest"})
        self.assertEqual((status, json.loads(body)["error"]), (400, "model_not_allowed"))

    def test_a_bigger_model_in_the_file_is_never_offered(self):
        f = tm.models_file(self.project)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(record(base="qwen2.5-coder:7b"))
        me = json.loads(self.req("GET", "/api/whoami", headers={"Authorization": f"Bearer {self.key}"})[2])
        self.assertEqual(me["models"], list(tm.STOCK_MODELS))


if __name__ == "__main__":
    unittest.main()

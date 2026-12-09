"""scripts/customer_kit.py: the customer model kit (Qwen2.5-Coder-1.5B only, no datasets or secrets)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import customer_kit as ck  # noqa: E402

CODER = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
SHAPE_15B = {"architectures": ["Qwen2ForCausalLM"], "hidden_size": 1536, "num_hidden_layers": 28,
             "vocab_size": 151936}


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def make_adapter(d: Path, base: str = CODER) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / "adapter_config.json", {"base_model_name_or_path": base, "peft_type": "LORA", "r": 16})
    (d / "adapter_model.safetensors").write_bytes(b"\x08\x00\x00\x00\x00\x00\x00\x00{}      ")
    write_json(d / "tokenizer_config.json", {"model_max_length": 32768})
    (d / "merges.txt").write_text("#version: 0.2\n", encoding="utf-8")
    return d


def make_full(d: Path, name: str = CODER, **shape) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / "config.json", {"_name_or_path": name, **SHAPE_15B, **shape})
    (d / "model.safetensors").write_bytes(b"fake weights")
    return d


class Quiet:
    def __init__(self):
        self.lines = []

    def __call__(self, msg=""):
        self.lines.append(str(msg))

    @property
    def text(self):
        return "\n".join(self.lines)


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_adapter_on_coder_passes(self):
        rep = ck.check_dir(make_adapter(self.root / "a"))
        self.assertTrue(rep["ok"], rep["reasons"])
        self.assertEqual((rep["kind"], rep["base"]), ("adapter", CODER))

    def test_full_model_and_both_files_pass(self):
        self.assertTrue(ck.check_dir(make_full(self.root / "f"))["ok"])
        d = make_full(make_adapter(self.root / "both"))
        self.assertTrue(ck.check_dir(d)["ok"])
        self.assertTrue(ck.check_dir(make_adapter(self.root / "b", "qwen2.5-coder-1.5b"))["ok"])
        self.assertTrue(ck.check_dir(make_adapter(self.root / "w", r"E:\models\Qwen2.5-Coder-1.5B"))["ok"])

    def test_general_qwen_name_fails(self):
        rep = ck.check_dir(make_full(self.root / "g", "Qwen/Qwen2.5-1.5B-Instruct"))
        self.assertFalse(rep["ok"])
        self.assertIn("does not contain 'qwen2.5-coder-1.5b'", " ".join(rep["reasons"]))
        self.assertFalse(ck.check_dir(make_adapter(self.root / "h", "Qwen/Qwen2.5-Coder-0.5B"))["ok"])
        self.assertFalse(ck.check_dir(make_adapter(self.root / "i", "Qwen/Qwen2.5-Coder-1.5B0"))["ok"])

    def test_7b_shape_fails(self):
        rep = ck.check_dir(make_full(self.root / "s", hidden_size=3584, vocab_size=152064))
        self.assertFalse(rep["ok"])
        text = " ".join(rep["reasons"])
        self.assertIn("hidden_size is 3584", text)
        self.assertIn("7B or larger", text)

    def test_7b_name_fails(self):
        rep = ck.check_dir(make_adapter(self.root / "n", "Qwen/Qwen2.5-Coder-7B-Instruct"))
        self.assertFalse(rep["ok"])
        self.assertIn("looks like 7B", " ".join(rep["reasons"]))

    def test_oversized_weights_fail(self):
        old = ck.MAX_WEIGHTS_BYTES
        ck.MAX_WEIGHTS_BYTES = 4
        try:
            rep = ck.check_dir(make_full(self.root / "big"))
        finally:
            ck.MAX_WEIGHTS_BYTES = old
        self.assertFalse(rep["ok"])
        self.assertIn("looks like 7B or larger", " ".join(rep["reasons"]))

    def test_shape_without_name_fails(self):
        d = self.root / "noname"
        d.mkdir()
        write_json(d / "config.json", SHAPE_15B)
        rep = ck.check_dir(d)
        self.assertFalse(rep["ok"])
        self.assertIn("no base model name found", " ".join(rep["reasons"]))

    def test_non_model_config_fails_without_printing_values(self):
        d = self.root / "lca"
        d.mkdir()
        write_json(d / "config.json", {"TAVILY_API_KEY": "tvly-SECRETVALUE", "COLLECT_TRAINING_DATA": "1"})
        rep = ck.check_dir(d)
        log = Quiet()
        ck.print_check(rep, log)
        self.assertFalse(rep["ok"])
        self.assertIn("not a Hugging Face model config", log.text)
        self.assertNotIn("SECRETVALUE", log.text)

    def test_nothing_found_points_at_subfolder(self):
        make_adapter(self.root / "outer" / "checkpoint-500")
        rep = ck.check_dir(self.root / "outer")
        self.assertFalse(rep["ok"])
        self.assertIn("checkpoint-500", rep["reasons"][0])

    def test_cli_exit_codes(self):
        good = make_adapter(self.root / "c")
        bad = make_full(self.root / "d", "Qwen/Qwen2.5-1.5B")
        self.assertEqual(ck.main(["check", str(good)], log=Quiet()), 0)
        self.assertEqual(ck.main(["check", str(bad)], log=Quiet()), 1)
        self.assertEqual(ck.main(["check", str(self.root / "missing")], log=Quiet()), 2)


class PackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.src = make_adapter(self.root / "src ผลเทรน")  # space + Thai: Windows/UTF-8 safe paths
        for name in ("train.jsonl", "lca_dataset.json", ".env", ".env.local", "server.key", "cert.pem",
                     "dataset.db", "chats.sqlite", "optimizer.pt", "scheduler.pt", "rng_state.pth",
                     "trainer_state.json", "training_args.bin", "README.md", "pytorch_model.bin"):
            (self.src / name).write_text("PRIVATE", encoding="utf-8")
        (self.src / "LICENSE").write_text("Apache License\nVersion 2.0\n", encoding="utf-8")
        (self.src / "model.gguf").write_bytes(b"GGUF....")
        ck_dir = self.src / "checkpoint-100"
        ck_dir.mkdir()
        (ck_dir / "optimizer.pt").write_bytes(b"x")
        self.out = self.root / "kit out"

    def tearDown(self):
        self.tmp.cleanup()

    def test_dry_run_writes_nothing(self):
        log = Quiet()
        res = ck.pack(self.src, self.out, apply=False, with_gguf=False, log=log)
        self.assertTrue(res["dry_run"])
        self.assertFalse(self.out.exists())
        self.assertIn("dry run", log.text)

    def test_dataset_and_secret_files_excluded(self):
        log = Quiet()
        ck.pack(self.src, self.out, apply=True, with_gguf=False, log=log)
        kit = sorted(p.name for p in self.out.iterdir())
        self.assertEqual(kit, sorted(["adapter_config.json", "adapter_model.safetensors", "tokenizer_config.json",
                                      "merges.txt", "LICENSE", "MANIFEST.json", "NOTICE.txt", "README_TH.md"]))
        for p in self.out.iterdir():
            self.assertNotIn("PRIVATE", p.read_text(encoding="utf-8", errors="replace"), p.name)
        for name, why in (("train.jsonl", "dataset"), (".env", "secret"), ("server.key", "key"),
                          ("dataset.db", "database"), ("optimizer.pt", "optimizer"),
                          ("trainer_state.json", "trainer state"), ("training_args.bin", "training arguments"),
                          ("lca_dataset.json", "dataset"), ("checkpoint-100/", "folder"),
                          ("model.gguf", "--with-gguf")):
            self.assertRegex(log.text, rf"skip  {name.replace('.', '[.]')}: .*{why}")

    def test_with_gguf_and_manifest(self):
        ck.pack(self.src, self.out, apply=True, with_gguf=True, log=Quiet())
        m = json.loads((self.out / "MANIFEST.json").read_text(encoding="utf-8"))
        names = {e["file"] for e in m["files"]}
        self.assertIn("model.gguf", names)
        self.assertEqual(m["base"], CODER)
        self.assertTrue(m["created"].endswith("+07:00"))
        e = next(e for e in m["files"] if e["file"] == "adapter_model.safetensors")
        self.assertEqual(e["sha256"], ck.sha256_of(self.src / "adapter_model.safetensors"))
        notice = (self.out / "NOTICE.txt").read_text(encoding="utf-8")
        self.assertIn("Apache License, Version 2.0", notice)
        self.assertIn("LICENSE", notice)
        readme = (self.out / "README_TH.md").read_text(encoding="utf-8")
        self.assertIn("PeftModel.from_pretrained(base, KIT, is_trainable=True)", readme)
        self.assertIn("convert_hf_to_gguf.py", readme)
        self.assertIn("tested by operator", readme)

    def test_tested_versions_fill_readme(self):
        self.assertEqual(ck.main(["pack", str(self.src), "--out", str(self.out), "--apply",
                                  "--tested", "peft=0.0.1-test"], log=Quiet()), 0)
        readme = (self.out / "README_TH.md").read_text(encoding="utf-8")
        self.assertIn("| peft | 0.0.1-test |", readme)
        self.assertIn("| torch | (tested by operator: ____ ) |", readme)
        self.assertEqual(ck.main(["pack", str(self.src), "--out", str(self.root / "o2"),
                                  "--tested", "peft"], log=Quiet()), 2)

    def test_missing_license_warns(self):
        (self.src / "LICENSE").unlink()
        log = Quiet()
        ck.pack(self.src, self.out, apply=True, with_gguf=False, log=log)
        self.assertIn("WARNING: no upstream LICENSE", log.text)
        self.assertIn("WARNING", (self.out / "NOTICE.txt").read_text(encoding="utf-8"))

    def test_refuses_bad_base_out_inside_src_and_nonempty_out(self):
        bad = make_full(self.root / "general", "Qwen/Qwen2.5-1.5B")
        with self.assertRaises(ck.KitError):
            ck.pack(bad, self.out, apply=True, with_gguf=False, log=Quiet())
        self.assertFalse(self.out.exists())
        with self.assertRaises(ck.KitError):
            ck.pack(self.src, self.src / "kit", apply=True, with_gguf=False, log=Quiet())
        self.out.mkdir()
        (self.out / "old.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(ck.KitError):
            ck.pack(self.src, self.out, apply=True, with_gguf=False, log=Quiet())

    def test_size_cap(self):
        old = ck.MAX_KIT_BYTES
        ck.MAX_KIT_BYTES = 10
        try:
            with self.assertRaisesRegex(ck.KitError, "limit is 4 GiB"):
                ck.pack(self.src, self.out, apply=True, with_gguf=False, log=Quiet())
        finally:
            ck.MAX_KIT_BYTES = old
        self.assertFalse(self.out.exists())

    def test_verify_passes_then_detects_tamper_and_extra(self):
        ck.pack(self.src, self.out, apply=True, with_gguf=False, log=Quiet())
        self.assertEqual(ck.main(["verify", str(self.out)], log=Quiet()), 0)
        (self.out / "adapter_model.safetensors").write_bytes(b"tampered")
        log = Quiet()
        self.assertEqual(ck.main(["verify", str(self.out)], log=log), 1)
        self.assertIn("changed: adapter_model.safetensors", log.text)
        (self.out / "train.jsonl").write_text("x", encoding="utf-8")
        log = Quiet()
        ck.main(["verify", str(self.out)], log=log)
        self.assertIn("extra (not in manifest): train.jsonl", log.text)

    def test_verify_rejects_path_traversal(self):
        ck.pack(self.src, self.out, apply=True, with_gguf=False, log=Quiet())
        mf = self.out / "MANIFEST.json"
        m = json.loads(mf.read_text(encoding="utf-8"))
        m["files"].append({"file": "../outside.txt", "bytes": 1, "sha256": "0" * 64})
        mf.write_text(json.dumps(m), encoding="utf-8")
        log = Quiet()
        self.assertEqual(ck.main(["verify", str(self.out)], log=log), 1)
        self.assertIn("unsafe or missing file name", log.text)


if __name__ == "__main__":
    unittest.main()

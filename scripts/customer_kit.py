#!/usr/bin/env python3
"""Pack the operator's fine-tuned LCA model into a kit customers can download and keep training.

    python3 scripts/customer_kit.py check  DIR
    python3 scripts/customer_kit.py pack   DIR --out OUTDIR [--with-gguf] [--apply]
    python3 scripts/customer_kit.py verify OUTDIR

The only allowed base is Qwen2.5-Coder-1.5B (Ollama tag qwen2.5-coder:1.5b), the base or -Instruct.

check: DIR must hold adapter_config.json (PEFT LoRA) and/or config.json (Hugging Face) at its top
  level. Every base name found (adapter_config `base_model_name_or_path`, config `_name_or_path`)
  must contain "qwen2.5-coder-1.5b" (any case). A full config.json must also have the 1.5B shape:
  architectures has Qwen2ForCausalLM, hidden_size 1536, num_hidden_layers 28, vocab_size 151936.
  The general Qwen2.5-1.5B has the same shape, so the name is what tells the two apart.
  Anything that looks like 7B or larger is rejected. Only these fields are printed (a config.json
  that is not a model config, e.g. LCA's own, can hold secrets).

pack: runs check, then copies only model files from the top level of DIR (no subdirectories,
  no symlinks): *.safetensors, config.json, generation_config.json, adapter_config.json,
  tokenizer.json, tokenizer_config.json, vocab.json, merges.txt, special_tokens_map.json,
  added_tokens.json, LICENSE*, and *.gguf with --with-gguf. Datasets, databases, keys, .env*
  and trainer state are never copied; every skipped file is listed with the reason. Refuses
  if the kit would be over 4 GiB. Writes MANIFEST.json (sha256 of every file), NOTICE.txt
  (Apache-2.0 attribution) and README_TH.md (how customers continue training; --tested NAME=VERSION
  fills its table of versions you tested, the rest stay "tested by operator" placeholders).
  Dry run unless --apply. OUTDIR must not exist yet (or be empty) and must be outside DIR.

verify: recomputes every sha256 in OUTDIR/MANIFEST.json; fails on a changed, missing or extra file.

Exit 0 ok, 1 check/verify failed or pack refused, 2 bad input. Python stdlib only;
runs on WSL and on Windows python.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_NAME = "qwen2.5-coder-1.5b"
BASE_RE = re.compile(r"qwen2\.5-coder-1\.5b(?![0-9.])")
SIZE_RE = re.compile(r"(?<![0-9.])(\d+(?:\.\d+)?)b(?![a-z0-9])")
SHAPE = {"hidden_size": 1536, "num_hidden_layers": 28, "vocab_size": 151936}
ARCH = "Qwen2ForCausalLM"
HF_BASE = "Qwen/Qwen2.5-Coder-1.5B-Instruct"
MAX_KIT_BYTES = 4 * 1024 ** 3
MAX_WEIGHTS_BYTES = 4 * 1024 ** 3   # 1.5B in bf16 is ~3 GiB; more than this is not a 1.5B
BKK = timezone(timedelta(hours=7))  # Asia/Bangkok, no DST (no tzdata needed on Windows)

ALLOW_EXACT = {
    "config.json", "generation_config.json", "adapter_config.json", "adapter_model.safetensors",
    "tokenizer.json", "tokenizer_config.json", "vocab.json", "merges.txt",
    "special_tokens_map.json", "added_tokens.json",
}
# Checked before the allowlist; first match wins. Names are compared in lower case.
DENY = [
    ("*.jsonl", "dataset (jsonl)"),
    (".env*", "environment/secret file"),
    ("*.key", "key file"), ("*.pem", "key/certificate file"),
    ("*.db", "database"), ("*.sqlite", "database"), ("*.sqlite3", "database"),
    ("optimizer.pt", "optimizer state"), ("scheduler.pt", "scheduler state"),
    ("rng_state*", "RNG state"), ("trainer_state.json", "trainer state"),
    ("training_args.bin", "training arguments"),
    ("*.bin", "pickle .bin is not packed (use safetensors)"),
    ("*.pt", "pickle .pt is not packed"), ("*.pth", "pickle .pth is not packed"),
    ("*.ckpt", "checkpoint"), ("*.pkl", "pickle"), ("*.pickle", "pickle"),
    ("*.csv", "dataset (csv)"), ("*.parquet", "dataset (parquet)"), ("*.arrow", "dataset (arrow)"),
    ("*.json", "JSON that is not a known model file (could be a dataset)"),
]
TESTED_ROWS = (("python", "python"), ("torch", "torch"), ("transformers", "transformers"),
               ("peft", "peft"), ("datasets", "datasets"),
               ("llama.cpp", "llama.cpp (convert_hf_to_gguf.py)"), ("ollama", "ollama"))
KIT_FILES = ("MANIFEST.json", "NOTICE.txt", "README_TH.md")


class KitError(Exception):
    """The kit cannot be built or does not verify (exit 1)."""


def _load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise KitError(f"{path.name}: cannot read as JSON ({type(exc).__name__})") from None
    if not isinstance(data, dict):
        raise KitError(f"{path.name}: not a JSON object")
    return data


def _sizes_in_name(name: str) -> list:
    return [float(m) for m in SIZE_RE.findall(name.lower())]


def check_dir(src: Path) -> dict:
    """Return a report dict; report["ok"] is False with report["reasons"] when it fails."""
    rep = {"dir": str(src), "found": [], "names": {}, "shape": {}, "reasons": [], "kind": None}
    fail = rep["reasons"].append
    adapter, config = src / "adapter_config.json", src / "config.json"
    has_adapter, has_config = adapter.is_file(), config.is_file()
    if not (has_adapter or has_config):
        nested = sorted({p.parent.relative_to(src).as_posix() for pat in ("adapter_config.json", "config.json")
                         for p in _shallow_glob(src, pat)})
        hint = f"; found in subfolders: {', '.join(nested[:10])} (point at one of them)" if nested else ""
        fail(f"no adapter_config.json or config.json at the top of {src}{hint}")
        rep["ok"] = False
        return rep
    rep["kind"] = "adapter" if has_adapter else "full"
    try:
        if has_adapter:
            rep["found"].append("adapter_config.json")
            a = _load_json(adapter)
            rep["names"]["adapter_config.base_model_name_or_path"] = a.get("base_model_name_or_path")
            rep["peft_type"] = a.get("peft_type")
        if has_config:
            rep["found"].append("config.json")
            c = _load_json(config)
            if "_name_or_path" in c:
                rep["names"]["config._name_or_path"] = c.get("_name_or_path")
            arch = c.get("architectures")
            rep["shape"]["architectures"] = arch
            for k in SHAPE:
                rep["shape"][k] = c.get(k)
            if not isinstance(arch, list):
                fail("config.json has no 'architectures' list: not a Hugging Face model config")
            elif ARCH not in arch:
                fail(f"config.json architectures {arch} does not contain {ARCH}")
            for k, want in SHAPE.items():
                got = c.get(k)
                if got != want:
                    big = isinstance(got, int) and k != "vocab_size" and got > want
                    fail(f"config.json {k} is {got!r}, expected {want}"
                         + (" (bigger than 1.5B: 7B or larger is not allowed)" if big else ""))
    except KitError as exc:
        fail(str(exc))
    names = {k: v for k, v in rep["names"].items() if v is not None}
    if not names:
        fail(f"no base model name found (adapter_config base_model_name_or_path / config _name_or_path); "
             f"the shape alone cannot tell {BASE_NAME} from the general Qwen2.5-1.5B")
    for field, val in names.items():
        if not isinstance(val, str):
            fail(f"{field} is not a string")
            continue
        low = val.lower().replace("\\", "/")
        big = [s for s in _sizes_in_name(low) if s >= 7]
        if big:
            fail(f"{field} = {val!r} looks like {max(big):g}B: 7B or larger is not allowed")
        elif not BASE_RE.search(low):
            fail(f"{field} = {val!r} does not contain '{BASE_NAME}' (only Qwen2.5-Coder-1.5B is allowed)")
    st_bytes = sum(p.stat().st_size for p in src.glob("*.safetensors") if p.is_file() and not p.is_symlink())
    rep["safetensors_bytes"] = st_bytes
    if st_bytes > MAX_WEIGHTS_BYTES:
        fail(f"*.safetensors total {st_bytes / 1024 ** 3:.2f} GiB: too big for 1.5B, looks like 7B or larger")
    rep["base"] = next((v for v in names.values() if isinstance(v, str)), None)
    rep["ok"] = not rep["reasons"]
    return rep


def _shallow_glob(root: Path, name: str, depth: int = 3):
    """Find `name` up to `depth` folders down, skipping hidden folders and virtualenvs."""
    level = [root]
    for _ in range(depth):
        nxt = []
        for d in level:
            try:
                kids = [k for k in d.iterdir() if k.is_dir() and not k.is_symlink()]
            except OSError:
                continue
            for k in kids:
                if k.name.startswith(".") or k.name in ("node_modules", "__pycache__", "venv"):
                    continue
                if (k / name).is_file():
                    yield k / name
                nxt.append(k)
        level = nxt


def print_check(rep: dict, log=print) -> None:
    log(f"check: {rep['dir']}")
    log(f"  found: {', '.join(rep['found']) or 'nothing'}" + (f" (kit type: {rep['kind']})" if rep["kind"] else ""))
    for k, v in rep["names"].items():
        log(f"  {k}: {v!r}")
    if rep.get("peft_type"):
        log(f"  adapter_config.peft_type: {rep['peft_type']!r}")
    for k, v in rep["shape"].items():
        want = [ARCH] if k == "architectures" else SHAPE[k]
        log(f"  config.{k}: {v!r} (expected {'contains ' + ARCH if k == 'architectures' else want})")
    if "safetensors_bytes" in rep:
        log(f"  *.safetensors total: {rep['safetensors_bytes']} bytes")
    if rep["ok"]:
        why = "base name contains '" + BASE_NAME + "'" + (" and the config shape is Qwen2.5 1.5B" if rep["shape"] else "")
        log(f"PASS: {why}")
    else:
        for r in rep["reasons"]:
            log(f"FAIL: {r}")


def classify(path: Path, with_gguf: bool):
    """Return (True, None) to copy, or (False, reason) to skip."""
    name = path.name
    low = name.lower()
    if path.is_symlink():
        return False, "symlink (not followed)"
    if path.is_dir():
        return False, "folder (only top-level model files are packed)"
    if not path.is_file():
        return False, "not a regular file"
    if low.endswith(".gguf"):
        return (True, None) if with_gguf else (False, "GGUF (add --with-gguf to include)")
    for pat, why in DENY:
        if fnmatch.fnmatchcase(low, pat) and low not in ALLOW_EXACT:
            return False, why
    if low in ALLOW_EXACT or low.endswith(".safetensors"):
        return True, None
    if low.startswith("license"):
        return True, None
    return False, "not in the model-file allowlist"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_hash(src: Path, dst: Path) -> str:
    h = hashlib.sha256()
    with src.open("rb") as fi, dst.open("xb") as fo:
        for chunk in iter(lambda: fi.read(1 << 20), b""):
            h.update(chunk)
            fo.write(chunk)
    return h.hexdigest()


def notice_text(base: str, license_files: list) -> str:
    lic = (f"The upstream license is included in this kit: {', '.join(license_files)}."
           if license_files else
           "WARNING: the upstream LICENSE file was not in the source folder when this kit was packed.\n"
           "Do not share this kit until it is re-packed with the Apache License 2.0 LICENSE file from\n"
           "the Qwen2.5-Coder-1.5B model repository.")
    return (
        "NOTICE\n\n"
        "This model kit is a fine-tuned derivative built on Qwen2.5-Coder-1.5B\n"
        "by the Qwen team, Alibaba Cloud, licensed under the Apache License, Version 2.0.\n"
        f"Base model recorded in the training files: {base}\n\n"
        f"{lic}\n\n"
        "The fine-tuning was done by the LCA (Local Code Assistant) operator. The kit contains model\n"
        "weights, configuration and tokenizer files only: no training data.\n"
    )


def readme_th(kind: str, base: str, tested: dict = None) -> str:
    tested = tested or {}
    rows = "\n".join(f"| {label} | {tested.get(key) or '(tested by operator: ____ )'} |" for key, label in TESTED_ROWS)
    base_hint = (f"`{base}` (ชื่อที่บันทึกไว้ใน adapter_config.json)" if base and not _looks_local(base)
                 else f"`{HF_BASE}`")
    if kind == "adapter":
        load = f"""```python
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from peft import PeftModel

KIT = "lca-kit"                       # โฟลเดอร์ชุดนี้ (มี adapter_config.json)
BASE = "{HF_BASE}"   # หรือ base ที่ระบุใน adapter_config.json

tokenizer = AutoTokenizer.from_pretrained(BASE)
base = AutoModelForCausalLM.from_pretrained(BASE, torch_dtype=torch.bfloat16)
model = PeftModel.from_pretrained(base, KIT, is_trainable=True)   # เทรน LoRA ต่อจากชุดนี้
model.print_trainable_parameters()
```"""
    else:
        load = """```python
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from peft import LoraConfig, get_peft_model

KIT = "lca-kit"                       # โฟลเดอร์ชุดนี้ (โมเดลเต็ม มี config.json)
tokenizer = AutoTokenizer.from_pretrained(KIT)
base = AutoModelForCausalLM.from_pretrained(KIT, torch_dtype=torch.bfloat16)
cfg = LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, task_type="CAUSAL_LM",
                 target_modules=["q_proj", "k_proj", "v_proj", "o_proj"])
model = get_peft_model(base, cfg)     # เพิ่ม LoRA ใหม่บนโมเดลชุดนี้
model.print_trainable_parameters()
```"""
    return f"""# LCA model kit — เทรนต่อด้วยข้อมูลของคุณเอง

ชุดนี้คือโมเดลที่ LCA fine-tune แล้ว (ชนิด: **{'LoRA adapter' if kind == 'adapter' else 'โมเดลเต็ม (merged)'}**)
สร้างบน **Qwen2.5-Coder-1.5B** ของทีม Qwen, Alibaba Cloud (Apache License 2.0 — ดู `NOTICE.txt`)
base ที่ใช้: {base_hint}

> ไม่มีข้อมูลเทรนของ LCA อยู่ในชุดนี้ มีแค่ weight, config และ tokenizer
> ตรวจว่าไฟล์ไม่ถูกแก้: เทียบ sha256 ของแต่ละไฟล์กับ `MANIFEST.json`
> (Linux/WSL: `sha256sum *` · Windows: `certutil -hashfile ชื่อไฟล์ SHA256`)

## เวอร์ชันที่ผู้ให้บริการทดสอบแล้ว
| แพ็กเกจ | เวอร์ชัน |
|---|---|
{rows}

```bash
pip install torch transformers peft datasets
```
ต้องมี GPU (CUDA) ถึงจะเทรนได้เร็ว; บน CPU อย่างเดียวช้ามาก

## 1. โหลดชุดนี้
{load}

## 2. เตรียมข้อมูลของคุณ (`my_data.jsonl`)
หนึ่งบรรทัดต่อหนึ่งตัวอย่าง รูปแบบ chat:
```json
{{"messages": [{{"role": "user", "content": "เขียน for loop"}}, {{"role": "assistant", "content": "for i in range(10): ..."}}]}}
```

## 3. เทรน
```python
from datasets import load_dataset
from transformers import Trainer, TrainingArguments, DataCollatorForLanguageModeling

ds = load_dataset("json", data_files="my_data.jsonl", split="train")

def tok(ex):
    text = tokenizer.apply_chat_template(ex["messages"], tokenize=False)
    return tokenizer(text, truncation=True, max_length=1024)

ds = ds.map(tok, remove_columns=ds.column_names)
args = TrainingArguments(output_dir="out", per_device_train_batch_size=1,
                         gradient_accumulation_steps=8, num_train_epochs=1,
                         learning_rate=2e-4, logging_steps=10, save_strategy="epoch")
trainer = Trainer(model=model, args=args, train_dataset=ds,
                  data_collator=DataCollatorForLanguageModeling(tokenizer, mlm=False))
trainer.train()
model.save_pretrained("my-adapter")          # เก็บ LoRA ของคุณ
```

## 4. รวม LoRA เข้ากับโมเดล (merge)
```python
merged = model.merge_and_unload()
merged.save_pretrained("my-merged")
tokenizer.save_pretrained("my-merged")
```

## 5. แปลงเป็น GGUF ด้วย llama.cpp
```bash
git clone https://github.com/ggml-org/llama.cpp
pip install -r llama.cpp/requirements.txt
python llama.cpp/convert_hf_to_gguf.py my-merged --outfile my-model.gguf --outtype q8_0
```
(`--outtype f16` ได้ไฟล์ใหญ่กว่าแต่ไม่ลดความแม่น)

## 6. ใช้กับ Ollama
ดู template ของ base ก่อน แล้วคัดบรรทัด `TEMPLATE` / `PARAMETER` ไปใส่ใน Modelfile ของคุณ:
```bash
ollama show qwen2.5-coder:1.5b --modelfile
```
`Modelfile`:
```
FROM ./my-model.gguf
# วาง TEMPLATE และ PARAMETER ที่คัดมาจากคำสั่งข้างบนตรงนี้
```
```bash
ollama create my-lca -f Modelfile
ollama run my-lca
```

## สัญญาอนุญาต
ต้องแนบ `NOTICE.txt` และไฟล์ LICENSE (Apache License 2.0) ไปด้วยทุกครั้งที่แจกต่อ
"""


def _looks_local(name: str) -> bool:
    return bool(re.match(r"^[A-Za-z]:[\\/]", name)) or name.startswith(("/", "\\", "./", "../", "~"))


def pack(src: Path, out: Path, *, apply: bool, with_gguf: bool, tested: dict = None, log=print) -> dict:
    rep = check_dir(src)
    print_check(rep, log)
    if not rep["ok"]:
        raise KitError("check failed; nothing packed")
    src_r, out_r = src.resolve(), out.resolve()
    if out_r == src_r or src_r in out_r.parents:
        raise KitError("--out must be outside the source folder")
    if out_r in src_r.parents:
        raise KitError("--out must not contain the source folder")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise KitError(f"--out {out} already exists and is not an empty folder")
    take, skipped = [], []
    for p in sorted(src.iterdir(), key=lambda x: x.name.lower()):
        if p.name in KIT_FILES:
            skipped.append((p.name, "reserved kit file name (written by this script)"))
            continue
        ok, why = classify(p, with_gguf)
        if ok:
            take.append(p)
        else:
            skipped.append((p.name + ("/" if p.is_dir() and not p.is_symlink() else ""), why))
    total = sum(p.stat().st_size for p in take)
    log(f"pack: {len(take)} file(s), {total} bytes -> {out}")
    for p in take:
        log(f"  copy  {p.name} ({p.stat().st_size} bytes)")
    for name, why in skipped:
        log(f"  skip  {name}: {why}")
    if total > MAX_KIT_BYTES:
        raise KitError(f"kit would be {total / 1024 ** 3:.2f} GiB; the limit is 4 GiB")
    if not any(p.name.lower().endswith((".safetensors", ".gguf")) for p in take):
        raise KitError("no weights to pack (*.safetensors, or *.gguf with --with-gguf)")
    licenses = [p.name for p in take if p.name.lower().startswith("license")]
    if not licenses:
        log("WARNING: no upstream LICENSE in the source folder. Before sharing, copy the LICENSE file "
            "(Apache License 2.0) from the Qwen2.5-Coder-1.5B model repository into the source folder and "
            "pack again (a file added to the kit afterwards fails verify).")
    if rep["base"] and _looks_local(rep["base"]):
        log(f"NOTE: the base name is a local path ({rep['base']!r}); README_TH.md tells customers to use {HF_BASE}.")
    result = {"ok": True, "files": [p.name for p in take], "skipped": [n for n, _ in skipped],
              "bytes": total, "base": rep["base"], "kind": rep["kind"]}
    if not apply:
        log("dry run: nothing written (add --apply to write the kit)")
        result["dry_run"] = True
        return result
    out.mkdir(parents=True, exist_ok=True)
    entries = []
    for p in take:
        digest = _copy_hash(p, out / p.name)
        entries.append({"file": p.name, "bytes": (out / p.name).stat().st_size, "sha256": digest})
    (out / "NOTICE.txt").write_text(notice_text(rep["base"], licenses), encoding="utf-8", newline="\n")
    (out / "README_TH.md").write_text(readme_th(rep["kind"], rep["base"], tested), encoding="utf-8", newline="\n")
    for extra in ("NOTICE.txt", "README_TH.md"):
        entries.append({"file": extra, "bytes": (out / extra).stat().st_size, "sha256": sha256_of(out / extra)})
    manifest = {"v": 1, "base": rep["base"], "kind": rep["kind"],
                "created": datetime.now(BKK).isoformat(timespec="seconds"), "files": entries}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8", newline="\n")
    log(f"wrote {out / 'MANIFEST.json'} ({len(entries)} files)")
    return result


def verify(out: Path, log=print) -> dict:
    mf = out / "MANIFEST.json"
    if not mf.is_file():
        raise KitError(f"no MANIFEST.json in {out}")
    m = _load_json(mf)
    files = m.get("files")
    if not isinstance(files, list) or not files:
        raise KitError("MANIFEST.json has no file list")
    bad, listed = [], set()
    for e in files:
        name = e.get("file") if isinstance(e, dict) else None
        if not isinstance(name, str) or not name or "/" in name or "\\" in name or name in (".", "..") or ":" in name:
            bad.append(f"unsafe or missing file name in manifest: {name!r}")
            continue
        listed.add(name)
        p = out / name
        if not p.is_file() or p.is_symlink():
            bad.append(f"missing: {name}")
            continue
        size, digest = p.stat().st_size, sha256_of(p)
        if size != e.get("bytes") or digest != e.get("sha256"):
            bad.append(f"changed: {name} (sha256 {digest[:12]}..., manifest {str(e.get('sha256'))[:12]}...)")
        else:
            log(f"  ok    {name}")
    for p in sorted(out.iterdir()):
        if p.name != "MANIFEST.json" and p.name not in listed:
            bad.append(f"extra (not in manifest): {p.name}")
    for b in bad:
        log(f"FAIL: {b}")
    if bad:
        raise KitError(f"{len(bad)} problem(s) in {out}")
    log(f"PASS: {len(listed)} file(s) match MANIFEST.json (base {m.get('base')!r})")
    return {"ok": True, "files": len(listed)}


def main(argv=None, log=print) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # Thai/odd file names on a cp1252/cp874 console
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0],
                                epilog="Note: the general Qwen2.5-1.5B has the same config shape as "
                                       "Qwen2.5-Coder-1.5B, so the base name check is what tells them apart.")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="is DIR a Qwen2.5-Coder-1.5B adapter/model? (name + shape)",
                       description="Pass only for Qwen2.5-Coder-1.5B (base or -Instruct). The general "
                                   "Qwen2.5-1.5B has the same shape (Qwen2ForCausalLM, 1536, 28, 151936), "
                                   "so the base name in adapter_config/config is what tells them apart.")
    c.add_argument("dir", type=Path)
    k = sub.add_parser("pack", help="copy allowlisted model files into a customer kit (dry run by default)")
    k.add_argument("dir", type=Path)
    k.add_argument("--out", type=Path, required=True)
    k.add_argument("--with-gguf", action="store_true", help="also copy *.gguf files")
    k.add_argument("--apply", action="store_true", help="really write the kit (default: print only)")
    k.add_argument("--tested", action="append", default=[], metavar="NAME=VERSION",
                   help="a version you tested, shown in README_TH.md; NAME one of "
                        + ", ".join(key for key, _ in TESTED_ROWS) + " (repeatable)")
    v = sub.add_parser("verify", help="recompute sha256 of a kit against its MANIFEST.json")
    v.add_argument("outdir", type=Path)
    a = p.parse_args(argv)
    target = a.outdir if a.cmd == "verify" else a.dir
    if not target.is_dir():
        log(f"error: not a folder: {target}")
        return 2
    try:
        if a.cmd == "check":
            rep = check_dir(a.dir)
            print_check(rep, log)
            return 0 if rep["ok"] else 1
        if a.cmd == "pack":
            tested = {}
            for item in a.tested:
                key, sep, ver = item.partition("=")
                if not sep or key not in dict(TESTED_ROWS) or not re.fullmatch(r"[0-9A-Za-z.+_-]{1,40}", ver):
                    log(f"error: --tested {item!r}: use NAME=VERSION, NAME one of "
                        + ", ".join(k for k, _ in TESTED_ROWS))
                    return 2
                tested[key] = ver
            pack(a.dir, a.out, apply=a.apply, with_gguf=a.with_gguf, tested=tested, log=log)
        else:
            verify(a.outdir, log=log)
    except KitError as exc:
        log(f"error: {exc}")
        return 1
    except OSError as exc:
        log(f"error: {type(exc).__name__}: {exc.strerror or exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

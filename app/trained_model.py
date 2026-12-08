"""The operator's own trained model ("LCA AI") as an extra chat model, without a compose change.

``scripts/model_refresh.py`` imports a GGUF into the pod's Ollama as ``lca-ai:<date>``, points
``lca-ai:latest`` at it after a smoke test, and writes ``<data>/data/models.json``:

    {"v": 1, "tag": "lca-ai:latest", "base": "qwen2.5-coder:1.5b", "sha256": "…",
     "released": "2026-12-09T15:00:00+07:00", "default": false}

The gateway reads that file (``load``) and offers the tag next to the stock models. Only a
model built on qwen2.5-coder 1.5b or 0.5b is accepted (the host limit in CLAUDE.md), so the
file cannot be used to make the i3 load something bigger. A bad or missing file means the
stock models only. Standard library only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

STOCK_MODELS = ("qwen2.5-coder:1.5b", "qwen2.5-coder:0.5b")
ALLOWED_BASES = STOCK_MODELS
TAG = re.compile(r"^lca-ai:[a-z0-9][a-z0-9._-]{0,39}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_FILE_BYTES = 4096
LABEL = "LCA AI"
STOCK_LABELS = {"qwen2.5-coder:1.5b": "Qwen2.5 Coder 1.5B", "qwen2.5-coder:0.5b": "Qwen2.5 Coder 0.5B"}
DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def models_file(project_root) -> Path:
    return Path(project_root) / "data" / "models.json"


def parse(raw: str) -> dict | None:
    """The validated record, or None."""
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or doc.get("v") != 1:
        return None
    tag, base, sha = doc.get("tag"), doc.get("base"), doc.get("sha256")
    if not (isinstance(tag, str) and TAG.match(tag)) or base not in ALLOWED_BASES:
        return None
    if not (isinstance(sha, str) and SHA256.match(sha)):
        return None
    released = doc.get("released") if isinstance(doc.get("released"), str) else None
    return {"tag": tag, "base": base, "sha256": sha, "released": released,
            "default": doc.get("default") is True}


def load(project_root) -> dict | None:
    path = models_file(project_root)
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        return parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


def chat_models(record: dict | None, stock: tuple = STOCK_MODELS) -> tuple[tuple, str]:
    """(models the gateway accepts, default model)."""
    if record is None:
        return tuple(stock), stock[0]
    models = tuple(stock) + (record["tag"],)
    return models, record["tag"] if record["default"] else stock[0]


def model_info(models, record: dict | None) -> dict:
    """Display facts per offered model for /api/whoami: label, trained, released date, base.
    Only public facts: no sha256, no paths."""
    info = {}
    for name in models:
        if record is not None and name == record["tag"]:
            m = DATE.match(record.get("released") or "")
            info[name] = {"label": LABEL, "trained": True, "released": m.group(1) if m else None,
                          "base": record["base"]}
        else:
            info[name] = {"label": STOCK_LABELS.get(name, name), "trained": False, "released": None,
                          "base": None}
    return info

"""The operator's own trained model ("LCA AI") as an extra chat model, without a compose change.

``scripts/model_refresh.py`` imports a GGUF into the pod's Ollama as ``lca-ai:<date>``, points
``lca-ai:latest`` at it after a smoke test, and writes ``<data>/data/models.json``:

    {"v": 1, "tag": "lca-ai:latest", "base": "qwen2.5-coder:1.5b", "sha256": "…",
     "released": "2026-12-09T15:00:00+07:00", "default": false}

The gateway reads that file (``load``) and offers the tag next to the stock models. Only a
model built on qwen2.5-coder 1.5b or 0.5b is accepted (the host limit in CLAUDE.md), so the
file cannot be used to make the i3 load something bigger. A bad or missing file means the
stock models only. Standard library only.

Specialized suite (same file, same release script with ``--name``): up to four more fine-tunes,
each a <=1.5B Q4 GGUF of qwen2.5-coder 1.5b (or 0.5b), released under their own name:

    {"v": 1, ...lca-ai fields (optional)...,
     "suite": {"lca-tech": {"tag": "lca-tech:latest", "base": "qwen2.5-coder:1.5b",
                            "sha256": "…", "released": "…", "default": false}, ...}}

A bad suite entry is dropped on its own; the rest of the file still counts. Only one model is
loaded at a time on the host (compose: OLLAMA_MAX_LOADED_MODELS=1; gateway: one chat slot,
LCA_CHAT_CONCURRENCY=1), so switching between suite models costs a reload, never more RAM.
``resolve`` maps a requested name to an offered model; an unreleased suite name goes to the default,
any other name outside the offered list is refused (the gateway answers 400).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

STOCK_MODELS = ("qwen2.5-coder:1.5b", "qwen2.5-coder:0.5b")
ALLOWED_BASES = STOCK_MODELS
TAG = re.compile(r"^lca-ai:[a-z0-9][a-z0-9._-]{0,39}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_FILE_BYTES = 16384   # lca-ai + four suite entries with their rollback info
LABEL = "LCA AI"
# name -> label. The order here is the order the gateway offers them in.
SUITE = {
    "lca-tech": "LCA Tech",                    # technical Q&A, explaining code and errors
    "lca-pro": "LCA Pro",                      # writing and editing code (SEARCH/REPLACE)
    "lca-core-reasoner": "LCA Core Reasoner",  # step-by-step planning and debugging
    "lca-exec": "LCA Exec",                    # shell / tool commands, short and exact
}
SUITE_NAMES = tuple(SUITE)
SUITE_TAG = re.compile(r"^(" + "|".join(re.escape(n) for n in SUITE) + r"):[a-z0-9][a-z0-9._-]{0,39}$")
STOCK_LABELS = {"qwen2.5-coder:1.5b": "Qwen2.5 Coder 1.5B", "qwen2.5-coder:0.5b": "Qwen2.5 Coder 0.5B"}
DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def models_file(project_root) -> Path:
    return Path(project_root) / "data" / "models.json"


def _entry(doc: dict, tag_re: re.Pattern) -> dict | None:
    tag, base, sha = doc.get("tag"), doc.get("base"), doc.get("sha256")
    if not (isinstance(tag, str) and tag_re.match(tag)) or base not in ALLOWED_BASES:
        return None
    if not (isinstance(sha, str) and SHA256.match(sha)):
        return None
    released = doc.get("released") if isinstance(doc.get("released"), str) else None
    return {"tag": tag, "base": base, "sha256": sha, "released": released,
            "default": doc.get("default") is True}


def _suite(raw) -> dict:
    """Valid suite entries, keyed by name; each tag must carry its own name (lca-tech:...)."""
    out = {}
    if not isinstance(raw, dict):
        return out
    for name in SUITE_NAMES:
        doc = raw.get(name)
        entry = _entry(doc, SUITE_TAG) if isinstance(doc, dict) else None
        if entry is not None and entry["tag"].split(":", 1)[0] == name:
            out[name] = entry
    return out


def parse(raw: str) -> dict | None:
    """The validated record, or None. ``tag`` is None when the file holds only suite models."""
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or doc.get("v") != 1:
        return None
    suite = _suite(doc.get("suite"))
    if "tag" in doc or not suite:
        main = _entry(doc, TAG)
        if main is None:
            return None
    else:
        main = {"tag": None, "base": None, "sha256": None, "released": None, "default": False}
    main["suite"] = suite
    return main


def load(project_root) -> dict | None:
    path = models_file(project_root)
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        return parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


def _trained(record: dict | None) -> list[dict]:
    """lca-ai first, then the suite in SUITE order."""
    if record is None:
        return []
    out = [record] if record.get("tag") else []
    return out + [record["suite"][n] for n in SUITE_NAMES if n in (record.get("suite") or {})]


def chat_models(record: dict | None, stock: tuple = STOCK_MODELS) -> tuple[tuple, str]:
    """(models the gateway accepts, default model). The first trained entry marked default wins."""
    trained = _trained(record)
    models = tuple(stock) + tuple(e["tag"] for e in trained)
    default = next((e["tag"] for e in trained if e["default"]), stock[0])
    return models, default


def bases(models, record: dict | None) -> dict:
    """model -> the stock base it was built on (a stock model is its own base). For the RAM check."""
    out = {m: m for m in models if m in STOCK_MODELS}
    for e in _trained(record):
        if e["tag"] in models:
            out[e["tag"]] = e["base"]
    return out


def resolve(requested, models, default: str) -> tuple[str | None, str | None]:
    """(model to run, fallback reason or None). ``requested`` is a non-empty name, "auto" or None.

    An offered name runs as is; a bare trained name (``lca-tech``, ``lca-ai``) means its
    ``:latest``. A suite name (``lca-pro`` or ``lca-pro:<tag>``) whose model is not released
    answers with the default and says so: ``"not_offered"``. Any other name, e.g.
    ``qwen2.5-coder:7b``, is refused: ``(None, None)``, so the gateway keeps its 400 (CLAUDE.md:
    never 7b or larger on this host)."""
    if requested in (None, "", "auto"):
        return default, None
    if requested in models:
        return requested, None
    if ":" not in requested and f"{requested}:latest" in models:
        return f"{requested}:latest", None
    if requested.split(":", 1)[0] in SUITE and SUITE_TAG.match(requested if ":" in requested
                                                              else f"{requested}:latest"):
        return default, "not_offered"
    return None, None


def model_info(models, record: dict | None) -> dict:
    """Display facts per offered model for /api/whoami: label, trained, released date, base.
    Only public facts: no sha256, no paths."""
    info = {}
    trained = {e["tag"]: e for e in _trained(record)}
    for name in models:
        if name in trained:
            e = trained[name]
            m = DATE.match(e.get("released") or "")
            label = LABEL if record.get("tag") == name else SUITE[name.split(":", 1)[0]]
            info[name] = {"label": label, "trained": True, "released": m.group(1) if m else None,
                          "base": e["base"]}
        else:
            info[name] = {"label": STOCK_LABELS.get(name, name), "trained": False, "released": None,
                          "base": None}
    return info

"""Retrieved project code for chat prompts (Layer 7 -> chat).

Before a chat turn goes to the model, ``augment`` looks up the code that best
matches the user's last message (``lca_core.rag``, BM25) and inserts it as one
extra system message, capped by a token budget. The model can then cite real
files instead of guessing.

Off by default. A chat on core.lcacode.com comes from remote Access Key holders,
and turning this on lets them see excerpts of the indexed folder. Config keys
(``config.json`` or environment):

    CHAT_RAG_ENABLED   1 / true / yes to turn it on
    CHAT_RAG_ROOT      folder to index (default: the project root)
    CHAT_RAG_BUDGET    max tokens of excerpts per turn (default 600, cap 4000)

What is never indexed: everything ``app/context_manager`` ignores (its defaults,
which cover config.json, secrets.bin, data/ ..., plus the folder's .lcaignore),
and env files, keys and certificates. Guests never get retrieved code.

The index lives in memory, one per root. It is re-scanned at most every
``REFRESH_S`` seconds, and only changed files are re-read.
"""

from __future__ import annotations

import fnmatch
import threading
import time
from pathlib import Path

from app import config_manager
from app.context_manager import load_ignore_patterns
from lca_core.rag import RagIndex, index_directory

DEFAULT_BUDGET = 600
MAX_BUDGET = 4000
CTX_SHARE = 0.15          # never more than 15% of num_ctx, so the conversation keeps its room
REFRESH_S = 30.0
CHUNK_LINES = 60
MAX_QUERY_CHARS = 2000
EXTRA_IGNORE = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.crt", "id_rsa*", "id_ed25519*",
    "*.db", "*.sqlite", "*.sqlite3", "*.log", ".lca_sessions*", "app_server.py",
    # keys, users and quota live here: never hand them to a chat
    "org.json", "org.json.*", ".org.*", "usage_quotas.json",
)
HEADER = ("Relevant code from the project, retrieved for this question. Excerpts may be partial. "
          "Cite the file path when you use one; say so if none of it applies.")

_lock = threading.Lock()
_indexes: dict[str, tuple[RagIndex, float]] = {}


def _flag(project_root: Path, key: str) -> str:
    return str(config_manager.get_key(project_root, key) or "").strip()


def enabled(project_root: Path) -> bool:
    return _flag(project_root, "CHAT_RAG_ENABLED").lower() in ("1", "true", "yes")


def budget_for(project_root: Path, num_ctx) -> int:
    try:
        configured = int(_flag(project_root, "CHAT_RAG_BUDGET") or DEFAULT_BUDGET)
    except ValueError:
        configured = DEFAULT_BUDGET
    try:
        ctx = int(num_ctx)
    except (TypeError, ValueError):
        ctx = 8192
    return max(0, min(configured, MAX_BUDGET, int(ctx * CTX_SHARE)))


def _root(project_root: Path) -> Path | None:
    raw = _flag(project_root, "CHAT_RAG_ROOT")
    root = Path(raw).expanduser() if raw else Path(project_root)
    try:
        root = root.resolve()
    except OSError:
        return None
    return root if root.is_dir() else None


def _excluder(root: Path):
    patterns = list(load_ignore_patterns(root)) + list(EXTRA_IGNORE)

    def excluded(rel: str) -> bool:
        name = rel.rsplit("/", 1)[-1]
        return any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(name, p) for p in patterns)
    return excluded


def index_for(root: Path, now: float | None = None) -> RagIndex:
    """The cached index for ``root``, refreshed if it is older than REFRESH_S."""
    now = time.monotonic() if now is None else now
    key = str(root)
    with _lock:
        idx, built = _indexes.get(key, (None, 0.0))
        if idx is None or now - built >= REFRESH_S:
            idx = index_directory(root, index=idx, chunk_lines=CHUNK_LINES, exclude=_excluder(root))
            _indexes[key] = (idx, now)
        return idx


def _last_user(messages: list) -> str:
    for m in reversed(messages):
        if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str):
            return m["content"]
    return ""


def augment(project_root: Path, ident: dict | None, messages: list, num_ctx=8192) -> list:
    """Return ``messages`` with one retrieved-code system message added, or unchanged.

    Never mutates the input and never raises: retrieval is a bonus, not a reason to
    fail a chat turn.
    """
    try:
        if not messages or not enabled(project_root):
            return messages
        if not ident or ident.get("role") == "GUEST":
            return messages
        query = _last_user(messages)[-MAX_QUERY_CHARS:]
        budget = budget_for(project_root, num_ctx)
        root = _root(project_root)
        if not query.strip() or budget <= 0 or root is None:
            return messages
        context = index_for(root).context(query, budget_tokens=budget)
    except Exception as exc:  # noqa: BLE001
        print(f"[chat_rag][warn] retrieval skipped: {type(exc).__name__}")
        return messages
    if not context:
        return messages
    at = 0
    while at < len(messages) and isinstance(messages[at], dict) and messages[at].get("role") == "system":
        at += 1
    extra = {"role": "system", "content": f"{HEADER}\n\n{context}"}
    return list(messages[:at]) + [extra] + list(messages[at:])


def reset() -> None:
    """Drop every cached index (tests, or after changing CHAT_RAG_ROOT)."""
    with _lock:
        _indexes.clear()

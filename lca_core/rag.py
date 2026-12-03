"""L7 — lexical retrieval over a codebase. Stdlib only, no vector DB, no model.

BM25 over a code-aware tokenizer: ``parseHttpRequest`` and ``parse_http_request``
both index as ``parse``, ``http``, ``request`` (plus the whole identifier), so a
question in plain words finds the identifier.

Memory: the index keeps one postings dict (term -> {doc_id: tf}), per-doc lengths,
and a capped snippet source per doc (``SNIPPET_SOURCE_CHARS``), not whole files.
On the 8GB target a few thousand source files stay in the low tens of MB.

Nothing here opens a socket, spawns a process, or follows a symlink out of root.
"""

from __future__ import annotations

import math
import os
import re
from pathlib import Path
from typing import Iterable

__all__ = [
    "DEFAULT_EXTS",
    "SKIP_DIRS",
    "RagIndex",
    "index_directory",
    "tokenize",
]

K1 = 1.2
B = 0.75
SNIPPET_SOURCE_CHARS = 4096
SNIPPET_CHARS = 240
MAX_TOKEN_LEN = 64

SKIP_DIRS = frozenset({".git", "node_modules", "dist", ".venv", "venv", "__pycache__", "build", ".mypy_cache"})
DEFAULT_EXTS = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".md", ".html", ".css",
    ".json", ".toml", ".yml", ".yaml", ".sql", ".sh", ".ps1",
})

_WORD = re.compile(r"[A-Za-z0-9]+")
_CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")


def tokenize(text: str) -> list[str]:
    """Lower-case tokens. Identifiers also emit their camelCase / snake_case parts."""
    out: list[str] = []
    for ident in re.findall(r"[A-Za-z0-9_]+", text or ""):
        if len(ident) > MAX_TOKEN_LEN:
            continue
        parts = [p for chunk in _WORD.findall(ident) for p in _CAMEL.findall(chunk)]
        whole = ident.strip("_").lower()
        if whole:
            out.append(whole)
        if len(parts) > 1 or (parts and parts[0].lower() != whole):
            out.extend(p.lower() for p in parts)
    return out


class RagIndex:
    def __init__(self) -> None:
        self._postings: dict[str, dict[str, int]] = {}
        self._lengths: dict[str, int] = {}
        self._snippets: dict[str, str] = {}
        self._total_len = 0

    def __len__(self) -> int:
        return len(self._lengths)

    def remove(self, doc_id: str) -> None:
        if doc_id not in self._lengths:
            return
        self._total_len -= self._lengths.pop(doc_id)
        self._snippets.pop(doc_id, None)
        empty = []
        for term, docs in self._postings.items():
            if docs.pop(doc_id, None) is not None and not docs:
                empty.append(term)
        for term in empty:
            del self._postings[term]

    def add(self, doc_id: str, text: str) -> None:
        """Index ``text`` under ``doc_id``. Re-adding a doc replaces it."""
        if not isinstance(doc_id, str) or not doc_id:
            raise ValueError("doc_id must be a non-empty string")
        self.remove(doc_id)
        tokens = tokenize(text)
        tf: dict[str, int] = {}
        for tok in tokens:
            tf[tok] = tf.get(tok, 0) + 1
        for term, n in tf.items():
            self._postings.setdefault(term, {})[doc_id] = n
        self._lengths[doc_id] = len(tokens)
        self._total_len += len(tokens)
        self._snippets[doc_id] = (text or "")[:SNIPPET_SOURCE_CHARS]

    def query(self, text: str, k: int = 3) -> list:
        """Top ``k`` docs by BM25: ``[{"doc_id", "score", "snippet"}]``, best first."""
        n_docs = len(self._lengths)
        if n_docs == 0 or k <= 0:
            return []
        terms = list(dict.fromkeys(tokenize(text)))
        if not terms:
            return []
        avg_len = self._total_len / n_docs or 1.0
        scores: dict[str, float] = {}
        for term in terms:
            docs = self._postings.get(term)
            if not docs:
                continue
            idf = math.log(1 + (n_docs - len(docs) + 0.5) / (len(docs) + 0.5))
            for doc_id, tf in docs.items():
                norm = K1 * (1 - B + B * self._lengths[doc_id] / avg_len)
                scores[doc_id] = scores.get(doc_id, 0.0) + idf * tf * (K1 + 1) / (tf + norm)
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
        return [
            {"doc_id": d, "score": round(s, 4), "snippet": self._snippet(d, terms)}
            for d, s in ranked
        ]

    def _snippet(self, doc_id: str, terms: list[str]) -> str:
        source = self._snippets.get(doc_id, "")
        lowered = source.lower()
        hits = [i for i in (lowered.find(t) for t in terms) if i >= 0]
        start = max(0, min(hits) - SNIPPET_CHARS // 4) if hits else 0
        return source[start:start + SNIPPET_CHARS].strip()


def _is_binary(head: bytes) -> bool:
    return b"\x00" in head


def index_directory(
    root: str | os.PathLike,
    exts: Iterable[str] = DEFAULT_EXTS,
    max_bytes: int = 256 * 1024,
    index: RagIndex | None = None,
) -> RagIndex:
    """Index text files under ``root``. Doc ids are POSIX paths relative to root.

    Skips ``SKIP_DIRS``, other extensions, files over ``max_bytes``, binary files,
    undecodable files, and any symlink (file or dir) — so nothing outside root is read.
    """
    base = Path(root).resolve()
    if not base.is_dir():
        raise NotADirectoryError(str(root))
    wanted = {e.lower() if e.startswith(".") else "." + e.lower() for e in exts}
    idx = index if index is not None else RagIndex()
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        here = Path(dirpath)
        dirnames[:] = sorted(
            d for d in dirnames if d not in SKIP_DIRS and not (here / d).is_symlink()
        )
        for name in sorted(filenames):
            path = here / name
            if path.suffix.lower() not in wanted or path.is_symlink():
                continue
            try:
                if path.stat().st_size > max_bytes:
                    continue
                raw = path.read_bytes()
            except OSError:
                continue
            if _is_binary(raw[:8192]):
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            idx.add(path.relative_to(base).as_posix(), text)
    return idx

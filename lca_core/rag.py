"""L7 — lexical retrieval over a codebase. Stdlib only, no vector DB, no model.

BM25 over a code-aware tokenizer: ``parseHttpRequest`` and ``parse_http_request``
both index as ``parse``, ``http``, ``request`` (plus the whole identifier), so a
question in plain words finds the identifier.

Memory: the index keeps one postings dict (term -> {doc_id: tf}), per-doc lengths,
and a capped snippet source per doc (``SNIPPET_SOURCE_CHARS``), not whole files.
On the 8GB target a few thousand source files stay in the low tens of MB.

Token economy:

* ``RagIndex.context(query, budget_tokens)`` packs the best hits into a block that
  fits the budget (about 4 chars per token), one excerpt per file, so agents get
  pointers instead of whole files.
* Query results are cached (LRU, ``QUERY_CACHE_SIZE``) and the cache is dropped on
  any ``add``/``remove``, so a cached answer is never stale.
* ``index_directory(..., index=idx)`` on the same root again is incremental: files
  whose (mtime, size) did not change are skipped, deleted files are removed.
* ``chunk_lines=N`` indexes long files as ``path#L<a>-<b>`` chunks, so a hit deep in
  a big file returns that part of the file, not its header.

Nothing here opens a socket, spawns a process, or follows a symlink out of root.
"""

from __future__ import annotations

import math
import os
import re
from collections import OrderedDict
from pathlib import Path
from typing import Callable, Iterable

__all__ = [
    "DEFAULT_EXTS",
    "estimate_tokens",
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
QUERY_CACHE_SIZE = 128
CHARS_PER_TOKEN = 4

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


def estimate_tokens(text: str) -> int:
    """Cheap, model-free token estimate (ceil of chars / 4). Good enough for budgets."""
    return -(-len(text or "") // CHARS_PER_TOKEN)


def _file_of(doc_id: str) -> str:
    return doc_id.split("#L", 1)[0]


class RagIndex:
    def __init__(self) -> None:
        self._postings: dict[str, dict[str, int]] = {}
        self._lengths: dict[str, int] = {}
        self._snippets: dict[str, str] = {}
        self._total_len = 0
        self._cache: OrderedDict[tuple, list] = OrderedDict()
        # (root, chunk_lines) -> {relative path: ((mtime_ns, size), [doc ids])}, for incremental re-index
        self._files: dict[str, dict[str, tuple]] = {}
        self.cache_hits = 0

    def __len__(self) -> int:
        return len(self._lengths)

    def remove(self, doc_id: str) -> None:
        if doc_id not in self._lengths:
            return
        self._cache.clear()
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
        self._cache.clear()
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
        key = (text, k)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            self.cache_hits += 1
            return [dict(r) for r in cached]
        result = self._rank(text, k, n_docs)
        self._cache[key] = result
        if len(self._cache) > QUERY_CACHE_SIZE:
            self._cache.popitem(last=False)
        return [dict(r) for r in result]

    def context(self, text: str, budget_tokens: int = 600, k: int = 8) -> str:
        """Best excerpts for ``text`` as one block that fits ``budget_tokens``.

        One excerpt per file (the best-scoring chunk), headed by its doc id. Excerpts
        that would overflow the budget are dropped, not cut mid-line. Empty string when
        nothing matches or the budget is too small for even one excerpt.
        """
        if budget_tokens <= 0:
            return ""
        parts, used, files = [], 0, set()
        for hit in self.query(text, k=k):
            f = _file_of(hit["doc_id"])
            if f in files or not hit["snippet"]:
                continue
            block = f"### {hit['doc_id']}\n{hit['snippet']}"
            cost = estimate_tokens(block) + 1
            if used + cost > budget_tokens:
                continue
            files.add(f)
            parts.append(block)
            used += cost
        return "\n\n".join(parts)

    def _rank(self, text: str, k: int, n_docs: int) -> list:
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


def _chunks(rel: str, text: str, chunk_lines: int | None) -> list[tuple[str, str]]:
    lines = text.splitlines(keepends=True)
    if not chunk_lines or len(lines) <= chunk_lines:
        return [(rel, text)]
    return [
        (f"{rel}#L{a + 1}-{min(a + chunk_lines, len(lines))}", "".join(lines[a:a + chunk_lines]))
        for a in range(0, len(lines), chunk_lines)
    ]


def index_directory(
    root: str | os.PathLike,
    exts: Iterable[str] = DEFAULT_EXTS,
    max_bytes: int = 256 * 1024,
    index: RagIndex | None = None,
    chunk_lines: int | None = None,
    exclude: Callable[[str], bool] | None = None,
) -> RagIndex:
    """Index text files under ``root``. Doc ids are POSIX paths relative to root.

    Skips ``SKIP_DIRS``, other extensions, files over ``max_bytes``, binary files,
    undecodable files, and any symlink (file or dir) — so nothing outside root is read.

    Passing back an ``index`` built from the same root re-indexes only files whose
    (mtime, size) changed, and removes files that disappeared. With ``chunk_lines``,
    files longer than that are split into ``path#L<a>-<b>`` docs. ``exclude(rel_path)``
    returning True skips that directory or file (rel_path is POSIX, relative to root).
    """
    if chunk_lines is not None and chunk_lines < 1:
        raise ValueError("chunk_lines must be >= 1")
    base = Path(root).resolve()
    if not base.is_dir():
        raise NotADirectoryError(str(root))
    wanted = {e.lower() if e.startswith(".") else "." + e.lower() for e in exts}
    idx = index if index is not None else RagIndex()
    known = idx._files.setdefault((str(base), chunk_lines), {})
    seen: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        here = Path(dirpath)
        rel_dir = here.relative_to(base).as_posix()
        prefix = "" if rel_dir == "." else rel_dir + "/"
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in SKIP_DIRS and not (here / d).is_symlink() and not (exclude and exclude(prefix + d))
        )
        for name in sorted(filenames):
            path = here / name
            if path.suffix.lower() not in wanted or path.is_symlink():
                continue
            rel = prefix + name
            if exclude and exclude(rel):
                continue
            try:
                st = path.stat()
                if st.st_size > max_bytes:
                    continue
                sig = (st.st_mtime_ns, st.st_size)
                if rel in known and known[rel][0] == sig:
                    seen.add(rel)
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
            for old in known.get(rel, (None, []))[1]:
                idx.remove(old)
            docs = _chunks(rel, text, chunk_lines)
            for doc_id, body in docs:
                idx.add(doc_id, body)
            known[rel] = (sig, [d for d, _ in docs])
            seen.add(rel)
    for rel in [r for r in known if r not in seen]:
        for old in known.pop(rel)[1]:
            idx.remove(old)
    return idx

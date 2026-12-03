"""L7 lexical retrieval (lca_core/rag.py). Temp dirs only, no network."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lca_core.rag import RagIndex, estimate_tokens, index_directory, tokenize  # noqa: E402
from lca_core.stubs import RagIndex as StubName  # noqa: E402


class TokenizeTests(unittest.TestCase):
    def test_camel_and_snake_split(self):
        self.assertEqual(tokenize("parseHttpRequest"), ["parsehttprequest", "parse", "http", "request"])
        self.assertEqual(tokenize("parse_http_request"), ["parse_http_request", "parse", "http", "request"])
        self.assertIn("xml", tokenize("XMLParser"))
        self.assertIn("parser", tokenize("XMLParser"))

    def test_plain_words_and_junk(self):
        self.assertEqual(tokenize("Hello, world!"), ["hello", "world"])
        self.assertEqual(tokenize(""), [])
        self.assertEqual(tokenize("x" * 500), [])


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.idx = RagIndex()
        self.idx.add("auth.py", "def verify_api_key(raw_key):\n    return hmac.compare_digest(a, b)")
        self.idx.add("tunnel.py", "class CloudTunnel:\n    def start(self): run cloudflared")
        self.idx.add("readme.md", "Local Code Assistant runs models through Ollama.")

    def test_stub_name_is_real_index(self):
        self.assertIs(StubName, RagIndex)

    def test_ranking_and_shape(self):
        res = self.idx.query("verify api key", k=3)
        self.assertEqual(res[0]["doc_id"], "auth.py")
        self.assertEqual(set(res[0]), {"doc_id", "score", "snippet"})
        self.assertIn("verify_api_key", res[0]["snippet"])
        self.assertGreater(res[0]["score"], 0)

    def test_camel_identifier_found_by_words(self):
        self.assertEqual(self.idx.query("cloud tunnel", k=1)[0]["doc_id"], "tunnel.py")

    def test_k_and_misses(self):
        self.assertEqual(len(self.idx.query("ollama key tunnel", k=2)), 2)
        self.assertEqual(self.idx.query("kubernetes"), [])
        self.assertEqual(self.idx.query("ollama", k=0), [])
        self.assertEqual(RagIndex().query("anything"), [])

    def test_readd_replaces_and_remove(self):
        self.idx.add("auth.py", "nothing relevant here")
        self.assertEqual(self.idx.query("hmac"), [])
        self.idx.remove("readme.md")
        self.assertEqual(self.idx.query("ollama"), [])
        self.assertEqual(len(self.idx), 2)

    def test_cache_hits_and_invalidation(self):
        first = self.idx.query("verify api key")
        first[0]["doc_id"] = "mutated"  # callers get copies
        self.assertEqual(self.idx.query("verify api key")[0]["doc_id"], "auth.py")
        self.assertEqual(self.idx.cache_hits, 1)
        self.idx.add("auth2.py", "verify api key verify api key verify api key")
        self.assertEqual(self.idx.query("verify api key")[0]["doc_id"], "auth2.py")
        self.assertEqual(self.idx.cache_hits, 1)

    def test_context_fits_budget_one_excerpt_per_file(self):
        idx = RagIndex()
        idx.add("big.py#L1-60", "access key " * 50)
        idx.add("big.py#L61-120", "access key " * 40)
        idx.add("small.py", "def access_key(): pass")
        ctx = idx.context("access key", budget_tokens=200)
        self.assertEqual(ctx.count("### big.py"), 1)
        self.assertIn("### small.py", ctx)
        self.assertLessEqual(estimate_tokens(ctx), 200)
        self.assertEqual(idx.context("access key", budget_tokens=3), "")
        self.assertEqual(idx.context("kubernetes"), "")

    def test_rejects_bad_doc_id(self):
        with self.assertRaises(ValueError):
            self.idx.add("", "x")


class DirectoryTests(unittest.TestCase):
    def test_skips_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src" / "gate.py").write_text("def check_access_key(): pass", encoding="utf-8")
            (root / "node_modules").mkdir()
            (root / "node_modules" / "dep.js").write_text("check access key", encoding="utf-8")
            (root / ".git").mkdir()
            (root / ".git" / "x.md").write_text("check access key", encoding="utf-8")
            (root / "big.py").write_text("access " * 1000, encoding="utf-8")
            (root / "bin.py").write_bytes(b"access\x00key")
            (root / "latin.py").write_bytes(b"access \xff\xfe key")
            (root / "image.png").write_text("access key", encoding="utf-8")
            secret = Path(outside) / "secret.py"
            secret.write_text("check access key secret", encoding="utf-8")
            linked = True
            try:
                os.symlink(secret, root / "link.py")
                os.symlink(outside, root / "linkdir", target_is_directory=True)
            except (OSError, NotImplementedError):
                linked = False

            idx = index_directory(root, max_bytes=1024)
            ids = {r["doc_id"] for r in idx.query("check access key", k=20)}
            self.assertEqual(ids, {"src/gate.py"})
            self.assertEqual(len(idx), 1)
            if not linked:
                self.skipTest("symlinks not permitted on this host; other checks ran")

    def test_incremental_reindex_and_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            long = root / "long.py"
            long.write_text("".join(f"x{i} = {i}\n" for i in range(130)) + "def deep_needle(): pass\n",
                            encoding="utf-8")
            (root / "gone.py").write_text("def vanish(): pass", encoding="utf-8")
            idx = index_directory(root, chunk_lines=60)
            self.assertEqual(idx.query("deep needle", k=1)[0]["doc_id"], "long.py#L121-131")
            self.assertEqual(len(idx), 4)

            (root / "gone.py").unlink()
            calls = []
            orig = idx.add
            idx.add = lambda d, t: (calls.append(d), orig(d, t))
            index_directory(root, index=idx, chunk_lines=60)
            self.assertEqual(calls, [])  # long.py unchanged: not re-read
            self.assertEqual(idx.query("vanish"), [])

            long.write_text("def fresh_needle(): pass\n", encoding="utf-8")
            os.utime(long, ns=(1, 1))
            index_directory(root, index=idx, chunk_lines=60)
            self.assertEqual(calls, ["long.py"])
            self.assertEqual(idx.query("deep"), [])
            self.assertEqual(len(idx), 1)
            with self.assertRaises(ValueError):
                index_directory(root, chunk_lines=0)

    def test_not_a_directory(self):
        with self.assertRaises(NotADirectoryError):
            index_directory("/definitely/not/here")

    def test_indexes_this_repo_lca_core(self):
        idx = index_directory(Path(__file__).resolve().parent.parent / "lca_core", exts={"py"})
        self.assertEqual(idx.query("access key bearer", k=1)[0]["doc_id"], "access_gate.py")


if __name__ == "__main__":
    unittest.main()

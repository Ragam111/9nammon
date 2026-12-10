"""scripts/build_backend_bundle.py: local-only backend.zip, built from a temp Git repo (no network)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "build_backend_bundle.py"
_spec = importlib.util.spec_from_file_location("build_backend_bundle", SCRIPT)
bb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bb)

HAVE_GIT = shutil.which("git") is not None
# Key-shaped fixtures are built at run time so this file itself passes scan_secrets.py.
FAKE_GH = "ghp_" + "A1b2C3d4" * 5
FAKE_PEM = "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIB\n"


@unittest.skipUnless(HAVE_GIT, "git not installed")
class BundleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
                        GIT_AUTHOR_DATE="2026-01-01T00:00:00Z", GIT_COMMITTER_DATE="2026-01-01T00:00:00Z")
        self.git("init", "-q")
        for d in bb.REQUIRED_DIRS:
            self.write(d + "keep.txt", f"stub for {d}\n")
        for f in bb.REQUIRED_FILES:
            self.write(f, f"# stub {f}\n")
        self.write("deploy/core/.env.example", "TUNNEL_TOKEN=\n")
        self.write("deploy/core/wslconfig.example", "[wsl2]\nmemory=5GB\n")
        self.write("README.md", "# readme\n")
        self.write("apps/site/index.html", "<html></html>\n")  # stands in for Domain A
        self.write("tests/test_x.py", "pass\n")
        # The real builder and scanner, so the scan is the repo's own.
        shutil.copy(SCRIPT, self.repo / "scripts" / "build_backend_bundle.py")
        shutil.copy(ROOT / "scripts" / "scan_secrets.py", self.repo / "scripts" / "scan_secrets.py")
        # Planted files that must never ship, even though they are tracked by mistake.
        self.planted = {
            "deploy/core/.env": "TUNNEL_TOKEN=dummy\n",
            ".env": "X=1\n",
            "app/prod.env": "X=1\n",
            "deploy/core/data/lca.db": "sqlite",
            "app/data/org.json": "{}",
            "app/fake.key": FAKE_PEM,
            "deploy/gateway/id_ed25519": FAKE_PEM,
            "tools/agent-dashboard/state/queue.json": "[]",
            "tools/agent-dashboard/__pycache__/server.cpython-312.pyc": "x",
            "app/run.log": "log\n",
            "deploy/core/.wslconfig": "[wsl2]\n",
            "app/client_secret.json": "{}",
            "lca_core/store.sqlite3": "x",
        }
        for p, text in self.planted.items():
            self.write(p, text)
        self.git("add", "-A", "-f")
        self.git("commit", "-q", "-m", "fixture commit")
        # Untracked files are never candidates.
        self.write("deploy/gateway/untracked.py", "x = 1\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))  # exact bytes: write_text turns \n into \r\n on Windows

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, env=self.env, capture_output=True)

    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(self.repo / "scripts" / "build_backend_bundle.py"), *args],
                              capture_output=True, text=True, env=self.env)

    def build(self, name="out.zip", *extra):
        out = Path(self.tmp.name) / name
        r = self.run_tool("--out", str(out), *extra)
        return r, out

    def test_excluded_files_never_included(self):
        r, out = self.build()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        names = set(zipfile.ZipFile(out).namelist())
        for p in self.planted:
            self.assertNotIn(p, names)
            if p != ".env":  # the top-level .env is not under any included path at all
                self.assertIn(f"SKIP {p}", r.stdout)
        self.assertNotIn("deploy/gateway/untracked.py", names)
        self.assertFalse(any(n.startswith(("apps/", "tests/")) for n in names))
        for keep in ("deploy/core/.env.example", "deploy/core/wslconfig.example", "README.md",
                     "scripts/scan_secrets.py", "MANIFEST.json", "BUNDLE_README.md"):
            self.assertIn(keep, names)
        self.assertEqual(bb.verify(str(out)), 0)

    def test_planted_secret_blocks_build(self):
        self.write("app/config_x.py", f'TOKEN = "{FAKE_GH}"\n')
        self.git("add", "app/config_x.py")
        self.git("commit", "-q", "-m", "oops")
        r, out = self.build()
        self.assertEqual(r.returncode, 1)
        self.assertIn("app/config_x.py:1: GitHub token", r.stderr)
        self.assertNotIn(FAKE_GH, r.stdout + r.stderr)
        self.assertFalse(out.exists())

    def test_manifest_hashes_verify(self):
        r, out = self.build()
        self.assertEqual(r.returncode, 0, r.stderr)
        zf = zipfile.ZipFile(out)
        m = json.loads(zf.read("MANIFEST.json"))
        self.assertEqual(m["git_subject"], "fixture commit")
        self.assertEqual(len(m["git_sha"]), 40)
        self.assertEqual(m["commit_date_utc"], "2026-01-01T00:00:00Z")
        self.assertEqual({f["path"] for f in m["files"]}, set(zf.namelist()) - {"MANIFEST.json"})
        v = self.run_tool("verify", str(out))
        self.assertEqual(v.returncode, 0, v.stderr)
        self.assertIn("verify: OK", v.stdout)

    def _rewrite(self, src, dst, change):
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
            items = {n: zin.read(n) for n in zin.namelist()}
            change(items)
            for n, data in items.items():
                zout.writestr(n, data)

    def test_verify_detects_tampering(self):
        r, out = self.build()
        self.assertEqual(r.returncode, 0, r.stderr)
        cases = {
            "changed": lambda it: it.__setitem__("CLAUDE.md", b"tampered\n"),
            "missing": lambda it: it.pop("CLAUDE.md"),
            "extra": lambda it: it.__setitem__("app/evil.py", b"x\n"),
        }
        for word, change in cases.items():
            bad = Path(self.tmp.name) / f"bad-{word}.zip"
            self._rewrite(out, bad, change)
            v = self.run_tool("verify", str(bad))
            self.assertEqual(v.returncode, 1, word)
            self.assertIn(f"{word}:", v.stderr)

    def test_deterministic(self):
        r1, a = self.build("a.zip")
        r2, b = self.build("b.zip")
        self.assertEqual((r1.returncode, r2.returncode), (0, 0))
        self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_dry_run_writes_nothing(self):
        r = self.run_tool("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dry run: nothing written", r.stdout)
        self.assertIn("deploy/core/.env.example", r.stdout)
        self.assertFalse((self.repo / "dist").exists())

    def test_dirty_tree_refused_unless_allowed(self):
        self.write("CLAUDE.md", "edited\n")
        r, out = self.build()
        self.assertEqual(r.returncode, 1)
        self.assertIn("CLAUDE.md", r.stderr)
        self.assertFalse(out.exists())
        r, out = self.build("dirty.zip", "--allow-dirty")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(zipfile.ZipFile(out).read("CLAUDE.md"), b"edited\n")
        self.assertTrue(json.loads(zipfile.ZipFile(out).read("MANIFEST.json"))["dirty"])


class RulesTest(unittest.TestCase):
    def test_excluded_reason(self):
        for p in ("deploy/core/.env", "x.env", ".env.local", "a/b.db", "a.sqlite3", "k.pem", "k.key",
                  "id_rsa", "org.json", "data/x.txt", "tools/agent-dashboard/state/a.json", "a.log",
                  ".wslconfig", "backups/x.tar", "x.bak", "secrets.bin", "a/__pycache__/m.pyc"):
            self.assertIsNotNone(bb.excluded_reason(p), p)
        for p in ("deploy/core/.env.example", "x.env.example", "deploy/core/wslconfig.example",
                  "app/secret_store.py", "scripts/scan_secrets.py", "app/backup.py"):
            self.assertIsNone(bb.excluded_reason(p), p)

    def test_excluded_reason_hardened(self):
        for p in ("app/Data/x.txt", "app/STATE/y.json", "a/__PYCACHE__/m.py", "Backups/x",
                  "prod.ENV", "x.env.local", "deploy/core/.Env.prod", ".envrc", "a/.NPMRC",
                  ".netrc", ".pypirc", "Credentials.json", "app/credentials-prod.json"):
            self.assertIsNotNone(bb.excluded_reason(p), p)
        self.assertIsNotNone(bb.excluded_reason("x.env.prod.example"))
        for p in ("deploy/core/.ENV.EXAMPLE", "app/credentials.py",
                  "app/database.py", "app/statement.py"):
            self.assertIsNone(bb.excluded_reason(p), p)


class ImageCoverageTest(unittest.TestCase):
    def test_every_copy_source_of_the_core_image_is_bundled(self):
        """deploy/core/Dockerfile COPY sources must be in the bundle, or the unzipped folder cannot build."""
        wanted = set(bb.REQUIRED_FILES) | set(bb.REQUIRED_DIRS)
        sources = []
        for line in (ROOT / "deploy" / "core" / "Dockerfile").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if parts[:1] == ["COPY"] and not any(p.startswith("--") for p in parts[1:]):
                sources += parts[1:-1]
        self.assertTrue(sources)
        for src in sources:
            covered = src in wanted or f"{src.rstrip('/')}/" in wanted or any(
                src.startswith(d) for d in bb.REQUIRED_DIRS)
            self.assertTrue(covered, f"{src} is COPY'd by deploy/core/Dockerfile but not bundled")
        if HAVE_GIT:  # and the real tree has all of them, so `select` finds no missing path
            self.assertEqual(bb.select(bb.tracked(ROOT))[2], [])


class VerifyMalformedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def _zip(self, manifest_bytes, extra):
        path = os.path.join(self.tmp.name, "m.zip")
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("MANIFEST.json", manifest_bytes)
            for n, b in extra.items():
                zf.writestr(n, b)
        return path

    def test_malformed_manifest_clean_fail(self):
        cases = [b"not json{", b"\xff\xfe", b"[]", b"{}", b'{"files": 3}', b'{"files": [1]}',
                 b'{"files": [{"size": 1, "sha256": "x"}]}', b'{"files": [{"path": "a"}]}',
                 b'{"files": [{"path": "a", "size": "1", "sha256": "x"}]}',
                 b'{"files": [{"path": "a", "size": 1, "sha256": 5}]}',
                 b"[" * 100000,
                 b'{"files": [{"path": "a", "size": 1, "sha256": "x"}, {"path": "a", "size": 1, "sha256": "x"}]}',
                 b'{"files": [{"path": "../a", "size": 1, "sha256": "x"}]}',
                 b'{"files": [{"path": "/etc/a", "size": 1, "sha256": "x"}]}']
        for raw in cases:
            path = self._zip(raw, {"a": b"x"})
            r = subprocess.run([sys.executable, str(SCRIPT), "verify", path], capture_output=True)
            self.assertNotEqual(r.returncode, 0, raw)
            self.assertIn(b"FAIL", r.stderr, raw)
            self.assertNotIn(b"Traceback", r.stderr, raw)

    def _fails_cleanly(self, path):
        r = subprocess.run([sys.executable, str(SCRIPT), "verify", path], capture_output=True)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn(b"FAIL", r.stderr)
        self.assertNotIn(b"Traceback", r.stderr)
        return r

    def test_not_a_zip_and_missing_file(self):
        junk = os.path.join(self.tmp.name, "junk.zip")
        with open(junk, "wb") as fh:
            fh.write(b"this is not a zip")
        self.assertIn(b"BadZipFile", self._fails_cleanly(junk).stderr)
        self._fails_cleanly(os.path.join(self.tmp.name, "nope.zip"))

    def test_corrupt_deflate(self):
        data = os.urandom(64) * 64  # compressible, so the deflate stream is real
        m = {"files": [{"path": "a.bin", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}]}
        path = os.path.join(self.tmp.name, "corrupt.zip")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("MANIFEST.json", json.dumps(m))
            zf.writestr("a.bin", data)
        with zipfile.ZipFile(path) as zf:
            info = zf.getinfo("a.bin")
        with open(path, "rb") as fh:
            raw = bytearray(fh.read())
        start = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
        for i in range(start, start + info.compress_size):
            raw[i] ^= 0xA5
        with open(path, "wb") as fh:
            fh.write(bytes(raw))
        self._fails_cleanly(path)

    def test_unsafe_zip_entry_rejected(self):
        data = b"x"
        m = {"files": [{"path": "a.txt", "size": 1, "sha256": hashlib.sha256(data).hexdigest()}]}
        path = self._zip(json.dumps(m).encode("utf-8"), {"a.txt": data, "../evil.txt": data})
        self.assertIn(b"unsafe path", self._fails_cleanly(path).stderr)

    def test_subject_on_cp1252_console(self):
        data = b"hi\n"
        m = {"git_sha": "abcdef0123", "git_subject": "\u0e17\u0e14\u0e2a\u0e2d\u0e1a \u2014 ok",
             "files": [{"path": "a.txt", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}]}
        path = self._zip(json.dumps(m).encode("utf-8"), {"a.txt": data})
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        r = subprocess.run([sys.executable, str(SCRIPT), "verify", path], capture_output=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"verify: OK", r.stdout)
        self.assertNotIn(b"Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()

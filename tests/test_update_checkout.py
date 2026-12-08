"""scripts/update_checkout.py against real git repositories in a temp folder (no network)."""

import importlib.util
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("update_checkout", ROOT / "scripts" / "update_checkout.py")
uc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(uc)

OK = (["-c", "pass"],)
# Fails where a.txt says "bad" (the new version) or where an untracked FAILHERE marker exists.
GUARD = (["-c", "import pathlib, sys; sys.exit('bad' in pathlib.Path('a.txt').read_text())"],)
HERE = (["-c", "import pathlib, sys; sys.exit(pathlib.Path('FAILHERE').exists())"],)
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_NOSYSTEM": "1"}


def sh(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True, text=True).stdout.strip()


class UpdateCheckoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.origin, self.dev, self.box = t / "origin.git", t / "dev", t / "box"
        sh(t, "init", "-q", "--bare", "-b", "main", str(self.origin))
        sh(t, "clone", "-q", str(self.origin), str(self.dev))
        (self.dev / "a.txt").write_text("v1\n")
        sh(self.dev, "add", ".")
        sh(self.dev, "commit", "-qm", "v1")
        sh(self.dev, "push", "-q", "origin", "HEAD:main")
        sh(t, "clone", "-q", str(self.origin), str(self.box))
        self.lines = []

    def tearDown(self):
        self.tmp.cleanup()

    def push(self, files, msg="next"):
        for name, text in files.items():
            (self.dev / name).write_text(text)
        sh(self.dev, "add", ".")
        sh(self.dev, "commit", "-qm", msg)
        sh(self.dev, "push", "-q", "origin", "HEAD:main")
        return sh(self.dev, "rev-parse", "HEAD")

    def run_uc(self, *argv, checks=OK, quick=OK):
        return uc.main(list(argv), root=self.box, checks=checks, quick=quick, log=self.lines.append)

    def head(self):
        return sh(self.box, "rev-parse", "HEAD")

    def worktrees(self):
        return sh(self.box, "worktree", "list").count("\n") + 1

    def test_nothing_new(self):
        self.assertEqual(self.run_uc(), 0)
        self.assertIn('"status": "unchanged"', self.lines[-1])

    def test_rehearsal_alone_changes_nothing(self):
        before = self.head()
        self.push({"a.txt": "v2\n", "b.txt": "new\n"})
        self.assertEqual(self.run_uc(), 0)
        self.assertEqual(self.head(), before)
        self.assertEqual((self.box / "a.txt").read_text(), "v1\n")
        self.assertFalse((self.box / "b.txt").exists())
        self.assertIn('"status": "rehearsed"', self.lines[-1])
        self.assertTrue(any(line.strip() == "A b.txt" for line in self.lines))
        self.assertEqual(self.worktrees(), 1)  # the temporary worktree is gone

    def test_apply_updates_in_place_and_keeps_local_files(self):
        (self.box / ".env").write_text("LOCAL=1\n")  # untracked local file stays
        (self.box / "b.txt").write_text("mine\n")    # untracked file where a new file lands
        new = self.push({"a.txt": "v2\n", "b.txt": "theirs\n"})
        self.assertEqual(self.run_uc("--apply"), 0, self.lines)
        self.assertEqual(self.head(), new)
        self.assertEqual((self.box / "a.txt").read_text(), "v2\n")
        self.assertEqual((self.box / "b.txt").read_text(), "theirs\n")
        self.assertEqual((self.box / ".env").read_text(), "LOCAL=1\n")
        saved = list((self.box / "backups").glob("update-*/b.txt"))
        self.assertEqual([p.read_text() for p in saved], ["mine\n"])
        self.assertIn('"status": "updated"', self.lines[-1])

    def test_uncommitted_tracked_change_is_refused(self):
        before = self.head()
        (self.box / "a.txt").write_text("edited here\n")
        self.push({"a.txt": "v2\n"})
        self.assertEqual(self.run_uc("--apply"), 2)
        self.assertEqual(self.head(), before)
        self.assertEqual((self.box / "a.txt").read_text(), "edited here\n")
        self.assertIn("a.txt", self.lines[-1])

    def test_failed_rehearsal_leaves_checkout_alone(self):
        before = self.head()
        self.push({"a.txt": "bad\n"})
        self.assertEqual(self.run_uc("--apply", checks=GUARD), 1)
        self.assertEqual(self.head(), before)
        self.assertEqual((self.box / "a.txt").read_text(), "v1\n")
        self.assertEqual(self.worktrees(), 1)

    def test_failed_check_after_update_goes_back(self):
        before = self.head()
        (self.box / "FAILHERE").write_text("")
        self.push({"a.txt": "v2\n"})
        self.assertEqual(self.run_uc("--apply", quick=HERE), 1)
        self.assertEqual(self.head(), before)
        self.assertEqual((self.box / "a.txt").read_text(), "v1\n")
        self.assertTrue((self.box / "FAILHERE").exists())

    def test_rollback(self):
        before = self.head()
        self.push({"a.txt": "v2\n"})
        self.assertEqual(self.run_uc("--apply"), 0)
        self.assertEqual(self.run_uc("--rollback"), 0)
        self.assertEqual(self.head(), before)
        self.assertEqual((self.box / "a.txt").read_text(), "v1\n")

    def test_rollback_without_update_is_refused(self):
        self.assertEqual(self.run_uc("--rollback"), 2)

    def test_local_commit_is_not_a_fast_forward(self):
        (self.box / "c.txt").write_text("local\n")
        sh(self.box, "add", ".")
        sh(self.box, "commit", "-qm", "local")
        before = self.head()
        self.push({"a.txt": "v2\n"})
        self.assertEqual(self.run_uc("--apply"), 2)
        self.assertEqual(self.head(), before)
        self.assertIn("fast-forward", self.lines[-1])


class WindowsBehaviourTests(unittest.TestCase):
    """What breaks on the operator's Windows checkout, simulated on any OS."""

    def test_remove_tree_clears_read_only_files_like_windows_needs(self):
        # Windows refuses to delete a read-only file (git marks .git/objects/pack/* read-only).
        # Simulate that refusal here, then check the handler clears the bit and the tree goes.
        real_unlink = os.unlink

        def windows_unlink(path, *, dir_fd=None):
            if not os.stat(path, dir_fd=dir_fd).st_mode & stat.S_IWRITE:
                raise PermissionError(13, "Access is denied", path)
            real_unlink(path, dir_fd=dir_fd)

        with tempfile.TemporaryDirectory() as d:
            tree = Path(d) / "lca-rehearse-x"
            pack = tree / "tree" / ".git" / "objects" / "pack"
            pack.mkdir(parents=True)
            for name in ("pack-1.pack", "pack-1.idx"):
                (pack / name).write_bytes(b"x")
                os.chmod(pack / name, stat.S_IREAD)
            with mock.patch.object(os, "unlink", windows_unlink):
                with self.assertRaises(PermissionError):  # what ignore_errors=True used to swallow
                    windows_unlink(pack / "pack-1.idx")
                uc.remove_tree(tree)
            self.assertFalse(tree.exists())

    def test_remove_tree_never_raises(self):
        with tempfile.TemporaryDirectory() as d:
            uc.remove_tree(Path(d) / "missing")  # nothing there: no error
            tree = Path(d) / "t"
            tree.mkdir()
            (tree / "f").write_text("x", encoding="utf-8")
            with mock.patch.object(os, "unlink", side_effect=PermissionError(13, "in use")):
                uc.remove_tree(tree)  # a file another process holds open is left, not raised

    def test_checks_get_a_utf8_pipe_and_a_spaced_interpreter_path_stays_one_argument(self):
        seen = {}

        def fake_run(argv, **kw):
            seen.update(argv=argv, **kw)
            return subprocess.CompletedProcess(argv, 0, "", "")

        spaced = r"C:\Program Files\Python312\python.exe"
        with mock.patch.object(uc.subprocess, "run", fake_run), mock.patch.object(uc.sys, "executable", spaced):
            uc.run_checks(Path("."), (["-m", "unittest"],), lambda _m: None)
        self.assertEqual(seen["argv"], [spaced, "-m", "unittest"])
        self.assertNotIn("shell", seen)
        self.assertEqual(seen["env"]["PYTHONIOENCODING"], "utf-8")
        self.assertEqual((seen["encoding"], seen["errors"]), ("utf-8", "replace"))

    def test_failing_check_with_thai_output_reports_its_tail(self):
        # The child writes UTF-8 (PYTHONIOENCODING) and we decode UTF-8, whatever the code page.
        argv = ["-c", "import sys; print('\\u0e17\\u0e14\\u0e2a\\u0e2d\\u0e1a \\u2192 fail'); sys.exit(1)"]
        with self.assertRaises(uc.Failed) as cm:
            uc.run_checks(Path("."), (argv,), lambda _m: None)
        self.assertIn("\u0e17\u0e14\u0e2a\u0e2d\u0e1a \u2192 fail", str(cm.exception))

    def test_check_failure_with_crlf_output_keeps_clean_lines(self):
        argv = ["-c", "import sys; sys.stdout.buffer.write(b'one\\r\\ntwo\\r\\n'); sys.exit(1)"]
        with self.assertRaises(uc.Failed) as cm:
            uc.run_checks(Path("."), (argv,), lambda _m: None)
        self.assertNotIn("\r", str(cm.exception))
        self.assertTrue(str(cm.exception).endswith("one\ntwo"))


if __name__ == "__main__":
    unittest.main()

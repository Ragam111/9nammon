"""PR A: encrypted data backups (app/backup.py), the dependency audit, and the secret scan."""

from __future__ import annotations

import datetime as dt
import importlib.util
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import backup

PASS = "correct horse battery staple"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _store(path: Path, rows: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t(v) VALUES (?)", [(f"row{i}",) for i in range(rows)])
    conn.commit()
    conn.close()


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        _store(self.root / "data" / "lca.db", 50)
        _store(self.root / "data" / "dev.db", 3)
        self.out = self.root / "backups"

    def tearDown(self):
        self.tmp.cleanup()

    def test_round_trip_restores_both_stores(self):
        path = backup.create(self.root, self.out, PASS)
        self.assertTrue(path.name.startswith("lca-backup-") and path.suffix == ".lcabak")
        if os.name != "nt":  # POSIX file mode; Windows has no 0600 (the rest still runs there)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        blob = path.read_bytes()
        self.assertTrue(blob.startswith(backup.MAGIC))
        self.assertNotIn(b"row1", blob)  # encrypted, not just zipped
        self.assertNotIn(b"SQLite format", blob)

        manifest = backup.verify(path, PASS, self.root / "work")
        self.assertEqual([f["path"] for f in manifest["files"]], ["data/lca.db", "data/dev.db"])

        written = backup.restore(path, PASS, self.root / "restored")
        self.assertEqual(sorted(p.name for p in written), ["dev.db", "lca.db"])
        conn = sqlite3.connect(self.root / "restored" / "lca.db")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM t").fetchone()[0], 50)
        conn.close()

    def test_snapshot_includes_uncheckpointed_wal_writes(self):
        live = sqlite3.connect(self.root / "data" / "lca.db")
        live.execute("PRAGMA wal_autocheckpoint=0")
        live.execute("INSERT INTO t(v) VALUES ('only-in-wal')")
        live.commit()  # connection stays open: the row is still only in the -wal file
        try:
            path = backup.create(self.root, self.out, PASS)
        finally:
            live.close()
        backup.restore(path, PASS, self.root / "r")
        conn = sqlite3.connect(self.root / "r" / "lca.db")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM t WHERE v='only-in-wal'").fetchone()[0], 1)
        conn.close()

    def test_wrong_passphrase_and_tampering_are_refused(self):
        path = backup.create(self.root, self.out, PASS)
        with self.assertRaisesRegex(backup.BackupError, "wrong passphrase"):
            backup.verify(path, PASS + "x", self.root / "w")
        blob = bytearray(path.read_bytes())
        blob[-5] ^= 1
        path.write_bytes(bytes(blob))
        with self.assertRaisesRegex(backup.BackupError, "wrong passphrase, or the file was changed"):
            backup.verify(path, PASS, self.root / "w")
        with self.assertRaisesRegex(backup.BackupError, "not an LCA backup"):
            backup.decrypt(b"hello", PASS)

    def test_restore_never_writes_into_live_data_or_a_full_folder(self):
        path = backup.create(self.root, self.out, PASS)
        with self.assertRaisesRegex(backup.BackupError, "live data"):
            backup.restore(path, PASS, self.root / "data", project_root=self.root)
        busy = self.root / "busy"
        busy.mkdir()
        (busy / "x").write_text("keep me")
        with self.assertRaisesRegex(backup.BackupError, "not empty"):
            backup.restore(path, PASS, busy)
        self.assertEqual((busy / "x").read_text(), "keep me")

    def test_keep_prunes_oldest_and_dev_db_is_optional(self):
        (self.root / "data" / "dev.db").unlink()
        t0 = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
        for i in range(4):
            backup.create(self.root, self.out, PASS, keep=2, now=t0 + dt.timedelta(hours=i))
        names = sorted(p.name for p in self.out.glob("*.lcabak"))
        self.assertEqual(names, ["lca-backup-20261201-020000.lcabak", "lca-backup-20261201-030000.lcabak"])
        manifest = backup.verify(self.out / names[-1], PASS, self.root / "w")
        self.assertEqual([f["path"] for f in manifest["files"]], ["data/lca.db"])

    def test_nothing_to_back_up(self):
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaisesRegex(backup.BackupError, "no store found"):
            backup.create(empty, self.out, PASS)

    def test_backup_while_another_thread_writes(self):
        stop = threading.Event()

        def writer():
            conn = sqlite3.connect(self.root / "data" / "lca.db", timeout=10)
            while not stop.is_set():
                conn.execute("INSERT INTO t(v) VALUES ('w')")
                conn.commit()
            conn.close()

        th = threading.Thread(target=writer)
        th.start()
        try:
            path = backup.create(self.root, self.out, PASS)
        finally:
            stop.set()
            th.join()
        self.assertTrue(backup.verify(path, PASS, self.root / "w")["files"])

    def test_cli_short_passphrase_and_env(self):
        import os
        old = os.environ.get("LCA_TEST_PASS")
        os.environ["LCA_TEST_PASS"] = "short"
        try:
            rc = backup.main(["--project-dir", str(self.root), "--passphrase-env", "LCA_TEST_PASS", "create"])
            self.assertEqual(rc, 1)
            os.environ["LCA_TEST_PASS"] = PASS
            rc = backup.main(["--project-dir", str(self.root), "--passphrase-env", "LCA_TEST_PASS", "create"])
            self.assertEqual(rc, 0)
            self.assertEqual(len(list((self.root / "backups").glob("*.lcabak"))), 1)
        finally:
            if old is None:
                os.environ.pop("LCA_TEST_PASS", None)
            else:
                os.environ["LCA_TEST_PASS"] = old


class ScriptTests(unittest.TestCase):
    def test_backup_script_refuses_public_folders_and_has_valid_syntax(self):
        script = (ROOT / "scripts" / "backup_data.sh").read_text(encoding="utf-8")
        if os.name != "nt":  # a Linux cron script; on Windows `bash` may be WSL's, which cannot take a C:\ path
            subprocess.run(["bash", "-n", str(ROOT / "scripts" / "backup_data.sh")], check=True)
        self.assertIn("*/httpdocs/*", script)
        self.assertIn("private/lca-backups", script)
        self.assertIn("-e LCA_BACKUP_PASSPHRASE)", script)  # the name is passed, never the value
        self.assertNotIn("echo \"$LCA_BACKUP_PASSPHRASE", script)
        self.assertIn("--ssl-reqd", script)
        self.assertIn("-K \"$CURLCFG\"", script)  # login in a 600 file, not argv
        self.assertNotIn("lftp", script)

    def test_audit_compares_pins(self):
        audit = _load("audit_deps")
        with tempfile.TemporaryDirectory() as d:
            req = Path(d) / "requirements.txt"
            req.write_text("Foo_Bar==1.0\nbaz[x]==2.0  # c\n-r other.txt\nqux>=3\n")
            pins = audit.requirement_pins(req)
        self.assertEqual(pins, {"foo-bar": "1.0", "baz": "2.0"})
        rows = audit.python_rows(pins, installed={"foo-bar": "1.0", "baz": "2.1"})
        self.assertEqual([r[3] for r in rows], ["differs", "ok"])
        self.assertEqual(audit.python_rows({"nope": "1"}, installed={})[0][3], "missing")
        text, _ = audit.report()
        self.assertIn("## Tools", text)
        self.assertNotIn("LCA_BACKUP_PASSPHRASE", text)

    def test_secret_scan(self):
        scan = _load("scan_secrets")
        key = "lca_f_" + "A" * 40
        self.assertEqual(scan.scan_text("x.py", f'k = "{key}"'), ["x.py:1: LCA Access Key"])
        self.assertEqual(scan.scan_text("x.py", f'k = "{key}"  # secret-scan: allow'), [])
        self.assertTrue(scan.scan_text("a", "-----BEGIN " + "PRIVATE KEY-----"))
        self.assertTrue(scan.scan_text("a", "ghp_" + "a" * 36))
        self.assertEqual(scan.scan_text("a", "lca_f_short"), [])
        self.assertTrue(scan.FORBIDDEN.search("deploy/core/.env"))
        self.assertTrue(scan.FORBIDDEN.search("data/lca.db"))
        self.assertTrue(scan.FORBIDDEN.search("x/lca-backup-1.lcabak"))
        self.assertFalse(scan.FORBIDDEN.search("app/db.py"))
        self.assertTrue(scan.FORBIDDEN_OK.search("deploy/core/.env.example"))
        out = scan.scan([str(p.relative_to(ROOT)) for p in [ROOT / "scripts" / "scan_secrets.py"]])
        self.assertEqual(out, [])

    def test_repo_is_clean(self):
        scan = _load("scan_secrets")
        self.assertEqual(scan.scan(scan.tracked()), [])


if __name__ == "__main__":
    unittest.main()

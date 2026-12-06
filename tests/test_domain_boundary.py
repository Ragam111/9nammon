"""Domain A / Domain B split stays intact (scripts/check_domain_boundary.py)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import check_domain_boundary as cdb  # noqa: E402


class BoundaryTests(unittest.TestCase):
    def test_repo_is_clean(self):
        self.assertEqual(cdb.run(), [])

    def test_detects_core_reference_and_escaping_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp)
            (a / "src").mkdir()
            (a / "src" / "bad.ts").write_text(
                'import x from "../../../lca_core/routes";\n'
                'fetch("http://127.0.0.1:8421/api/cluster/status");\n',
                encoding="utf-8",
            )
            with mock.patch.object(cdb, "DOMAIN_A", a):
                errs = cdb.check_domain_a()
        self.assertTrue(any(e.startswith("A1") for e in errs), errs)
        self.assertTrue(any("core host:port" in e for e in errs), errs)

    def test_detects_proxy_in_nginx(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp)
            (a / "nginx.conf").write_text("location /x/ {\n    proxy_pass http://api;\n}\n", encoding="utf-8")
            with mock.patch.object(cdb, "DOMAIN_A", a):
                errs = cdb.check_domain_a()
        self.assertTrue(any("reverse proxy" in e for e in errs), errs)

    def test_detects_secrets_without_echoing_them(self):
        key = "lca_p_" + "A" * 40
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp)
            (a / "src").mkdir()
            (a / "src" / "leak.ts").write_text(
                f'const k = "{key}";\n'
                'const db = "postgres://u:p@db/x";\n'
                'const node = "http://192.168.1.10/";\n'
                'const pem = "-----BEGIN OPENSSH PRIVATE KEY-----";\n',  # fake fixture  secret-scan: allow
                encoding="utf-8",
            )
            (a / ".env.production").write_text("VITE_STRIPE_SECRET=sk\n", encoding="utf-8")
            with mock.patch.object(cdb, "DOMAIN_A", a):
                errs = cdb.check_domain_a()
        labels = " ".join(errs)
        for label in ("literal Access Key", "DSN", "private IP", "private key", "secret-named VITE_"):
            self.assertIn(label, labels)
        self.assertTrue(all(e.startswith("A3") for e in errs), errs)
        self.assertNotIn(key, labels)
        self.assertNotIn("u:p@", labels)

    def test_public_values_are_not_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp)
            (a / "src").mkdir()
            (a / "src" / "ok.ts").write_text(
                'const v = "1.10.0.1-beta"; const u = import.meta.env.VITE_CORE_APP_URL;\n'
                'const h = "https://core.lcacode.com"; const n = "10.5";\n',
                encoding="utf-8",
            )
            (a / ".env.example").write_text("VITE_SUBSCRIPTION_API_URL=\n", encoding="utf-8")
            with mock.patch.object(cdb, "DOMAIN_A", a):
                self.assertEqual(cdb.check_domain_a(), [])

    def test_only_the_core_bridge_may_call_api_and_never_with_cookies(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp)
            (a / "src" / "lib").mkdir(parents=True)
            (a / "src" / "lib" / "coreApi.ts").write_text(
                'const r = new Request(`${base}/api/chat`, { credentials: "omit" });\n', encoding="utf-8")
            (a / "src" / "other.ts").write_text(
                'fetch(`${base}/api/chat`);\nfetch(u, { credentials: "include" });\ndocument.cookie = "x";\n',
                encoding="utf-8")
            with mock.patch.object(cdb, "DOMAIN_A", a):
                errs = cdb.check_domain_a()
                self.assertEqual(len(errs), 3, errs)
                self.assertTrue(all(e.startswith("A4 apps/public-hub/src/other.ts") for e in errs), errs)
                (a / "src" / "other.ts").unlink()
                (a / "src" / "lib" / "coreApi.ts").write_text(
                    'const k = localStorage.getItem("k"); fetch(`${b}/api/x`);\n', encoding="utf-8")
                errs = cdb.check_domain_a()
        self.assertEqual(len(errs), 2, errs)
        self.assertTrue(any("credentials" in e for e in errs) and any("browser storage" in e for e in errs), errs)

    def test_detects_catalog_drift(self):
        src = cdb.DOMAIN_A / "src" / "lib" / "catalog.ts"
        with tempfile.TemporaryDirectory() as tmp:
            a = Path(tmp)
            (a / "src" / "lib").mkdir(parents=True)
            (a / "src" / "lib" / "catalog.ts").write_text(
                src.read_text(encoding="utf-8").replace("dailyLimit: 100", "dailyLimit: 500"), encoding="utf-8"
            )
            with mock.patch.object(cdb, "DOMAIN_A", a):
                errs = cdb.check_catalog()
        self.assertTrue(any("dailyLimit 500" in e for e in errs), errs)

if __name__ == "__main__":
    unittest.main()

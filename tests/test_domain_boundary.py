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

"""lca_gateway.handle: Access Key barrier in front of lca_core.routes.dispatch. No sockets."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import lca_gateway  # noqa: E402
import org_store  # noqa: E402
from lca_core.routes import GatewayContext  # noqa: E402

ORIGIN = "http://localhost:8421"


def _probe(host, port, timeout):
    return {"ok": True, "latency_ms": 1}


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        org_store.create_user(self.root, "boss", "pw-123456789", "CEO")
        org_store.create_user(self.root, "dev", "pw-123456789", "USER", created_by_role="CEO")
        self.key = org_store.create_api_key(self.root, "dev", "free", actor_role="CEO")["key"]
        self.ctx = GatewayContext(audit_path=self.root / "audit.log", probe=_probe)

    def tearDown(self):
        self._tmp.cleanup()

    def call(self, path, headers=None, method="GET", query=None):
        return lca_gateway.handle(method, path, headers or {}, query, self.ctx, self.root)

    def test_no_key_is_401_and_dispatch_not_called(self):
        with mock.patch.object(lca_gateway, "dispatch") as d:
            r = self.call("/api/cluster/status")
        d.assert_not_called()
        self.assertEqual(r["status"], 401)
        self.assertEqual(r["body"], {"error": "access_key_required"})
        self.assertIn("WWW-Authenticate", r["headers"])

    def test_unknown_key_is_403(self):
        fake = "lca_f_" + "Z" * 43
        r = self.call("/api/cluster/status", {"Authorization": f"Bearer {fake}"})
        self.assertEqual(r["status"], 403)
        self.assertNotIn(fake, str(r))

    def test_malformed_key_is_401(self):
        r = self.call("/api/cluster/status", {"Authorization": "Bearer junk"})
        self.assertEqual(r["status"], 401)

    def test_valid_key_reaches_dispatch_with_identity(self):
        r = self.call("/api/cluster/status", {"Authorization": f"Bearer {self.key}"})
        self.assertEqual(r["status"], 200)
        self.assertIn("nodes", r["body"])
        self.assertEqual(self.ctx.session["access"]["username"], "dev")
        self.assertNotIn("key_hash", self.ctx.session["access"])

    def test_auth_google_needs_no_key(self):
        r = self.call("/auth/google", query={"mode": "status"})
        self.assertEqual(r["status"], 200)
        self.assertEqual(r["body"], {"authenticated": False})

    def test_preflight_skips_gate(self):
        r = self.call("/api/cluster/status", {"Origin": ORIGIN}, method="OPTIONS")
        self.assertEqual(r["status"], 204)

    def test_refusal_carries_cors_for_allowed_origin(self):
        r = self.call("/api/logs/stream", {"Origin": ORIGIN})
        self.assertEqual(r["status"], 401)
        self.assertEqual(r["headers"].get("Access-Control-Allow-Origin"), ORIGIN)

    def test_revoked_key_is_refused(self):
        key_id = org_store.list_api_keys(self.root)[0]["key_id"]
        org_store.revoke_api_key(self.root, key_id, actor_role="CEO")
        r = self.call("/api/cluster/status", {"Authorization": f"Bearer {self.key}"})
        self.assertEqual(r["status"], 403)


if __name__ == "__main__":
    unittest.main()

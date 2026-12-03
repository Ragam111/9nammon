"""L2 Access Key barrier (lca_core/access_gate.py). No sockets, temp key store only."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import org_store  # noqa: E402
from lca_core.access_gate import (  # noqa: E402
    AccessGate,
    extract_access_key,
    looks_like_access_key,
)

GOOD = "lca_f_" + "A" * 43


class ExtractTests(unittest.TestCase):
    def test_bearer_wins_over_custom_header(self):
        h = {"authorization": f"Bearer {GOOD}", "X-LCA-Access-Key": "other"}
        self.assertEqual(extract_access_key(h), GOOD)

    def test_custom_header_fallback(self):
        self.assertEqual(extract_access_key({"x-lca-access-key": f" {GOOD} "}), GOOD)

    def test_missing_or_other_scheme(self):
        self.assertIsNone(extract_access_key({}))
        self.assertIsNone(extract_access_key({"Authorization": f"Basic {GOOD}"}))

    def test_oversized_header_ignored(self):
        self.assertIsNone(extract_access_key({"Authorization": "Bearer " + "x" * 5000}))

    def test_shape(self):
        self.assertTrue(looks_like_access_key(GOOD))
        self.assertTrue(looks_like_access_key("lca_p_" + "b-_9" * 11))
        self.assertFalse(looks_like_access_key("lca_x_" + "A" * 43))
        self.assertFalse(looks_like_access_key("sk-" + "A" * 43))
        self.assertFalse(looks_like_access_key("lca_f_short"))


class GateTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def gate(self, result=None, exc=None):
        def verify(raw):
            self.calls.append(raw)
            if exc:
                raise exc
            return result
        return AccessGate(verify)

    def test_public_path_needs_no_key(self):
        d = self.gate().check({}, "/auth/google?code=x")
        self.assertTrue(d.allowed)
        self.assertEqual(self.calls, [])

    def test_missing_key_is_401_with_challenge(self):
        d = self.gate().check({}, "/api/cluster/status")
        self.assertEqual((d.allowed, d.status, d.reason), (False, 401, "access_key_required"))
        r = d.response()
        self.assertEqual(r["status"], 401)
        self.assertIn("WWW-Authenticate", r["headers"])
        self.assertEqual(json.loads(r["body"]), {"error": "access_key_required"})

    def test_malformed_key_never_reaches_verifier(self):
        d = self.gate().check({"Authorization": "Bearer nope"}, "/api/logs/stream")
        self.assertEqual(d.status, 401)
        self.assertEqual(self.calls, [])

    def test_unknown_key_is_403(self):
        d = self.gate(result=None).check({"Authorization": f"Bearer {GOOD}"}, "/api/x")
        self.assertEqual((d.allowed, d.status), (False, 403))
        self.assertNotIn(GOOD, d.response()["body"].decode())

    def test_verifier_crash_fails_closed(self):
        d = self.gate(exc=OSError("disk")).check({"Authorization": f"Bearer {GOOD}"}, "/api/x")
        self.assertEqual((d.allowed, d.status), (False, 503))

    def test_identity_is_filtered(self):
        rec = {"key_id": "k1", "username": "u", "role": "USER", "tier": "free", "key_hash": "h", "extra": 1}
        d = self.gate(result=rec).check({"Authorization": f"Bearer {GOOD}"}, "/api/x")
        self.assertTrue(d.allowed)
        self.assertEqual(d.identity, {"key_id": "k1", "username": "u", "role": "USER", "tier": "free"})


class OrgStoreIntegrationTests(unittest.TestCase):
    """Keys issued by org_store pass the gate; revoked keys do not."""

    def test_issue_verify_revoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            org_store.create_user(root, "boss", "pw-123456789", "CEO")
            org_store.create_user(root, "dev", "pw-123456789", "USER", created_by_role="CEO")
            issued = org_store.create_api_key(root, "dev", "free", actor_role="CEO")
            gate = AccessGate(lambda raw: org_store.verify_api_key(root, raw))
            headers = {"Authorization": f"Bearer {issued['key']}"}

            ok = gate.check(headers, "/api/cluster/status")
            self.assertTrue(ok.allowed)
            self.assertEqual(ok.identity["username"], "dev")

            org_store.revoke_api_key(root, issued["key_id"], actor_role="CEO")
            self.assertEqual(gate.check(headers, "/api/cluster/status").status, 403)


if __name__ == "__main__":
    unittest.main()

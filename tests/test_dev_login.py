"""F5: developer login with hardware keys / passkeys (WebAuthn), stored in data/dev.db.

A software authenticator (``SoftKey``) plays the browser + security key: it builds the same
clientDataJSON, attestationObject and assertion signatures a Titan key or a passkey sends.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sqlite3
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa  # noqa: E402

import org_store  # noqa: E402
from app import db, dev_store, webauthn  # noqa: E402
from app.webauthn import WebAuthnError, b64url, b64url_decode  # noqa: E402
from test_backend_hardening import Base  # noqa: E402

RP_ID = "lcacode.com"
ORIGIN = "https://lcacode.com"
ORIGINS = frozenset({ORIGIN})


def cbor(v) -> bytes:
    """Minimal CBOR encoder for the test authenticator."""
    def head(major, n):
        if n < 24:
            return bytes([(major << 5) | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([(major << 5) | info]) + n.to_bytes(size, "big")
        raise ValueError(n)
    if isinstance(v, bool):
        return bytes([0xF5 if v else 0xF4])
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes):
        return head(2, len(v)) + v
    if isinstance(v, str):
        b = v.encode()
        return head(3, len(b)) + b
    if isinstance(v, list):
        return head(4, len(v)) + b"".join(cbor(x) for x in v)
    if isinstance(v, dict):
        return head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())
    raise TypeError(v)


class SoftKey:
    def __init__(self, alg=webauthn.ES256, rp_id=RP_ID, origin=ORIGIN):
        self.alg, self.rp_id, self.origin, self.count = alg, rp_id, origin, 0
        self.cred_id = hashlib.sha256(repr(id(self)).encode()).digest()
        if alg == webauthn.ES256:
            self.key = ec.generate_private_key(ec.SECP256R1())
            n = self.key.public_key().public_numbers()
            self.cose = {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
        elif alg == webauthn.EDDSA:
            self.key = ed25519.Ed25519PrivateKey.generate()
            raw = self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
            self.cose = {1: 1, 3: -8, -1: 6, -2: raw}
        else:
            self.key = rsa.generate_private_key(65537, 2048)
            n = self.key.public_key().public_numbers()
            self.cose = {1: 3, 3: -257, -1: n.n.to_bytes(256, "big"), -2: n.e.to_bytes(3, "big")}

    def _sign(self, data: bytes) -> bytes:
        if self.alg == webauthn.ES256:
            return self.key.sign(data, ec.ECDSA(hashes.SHA256()))
        if self.alg == webauthn.EDDSA:
            return self.key.sign(data)
        return self.key.sign(data, padding.PKCS1v15(), hashes.SHA256())

    def _client(self, kind, challenge, origin=None) -> bytes:
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin or self.origin,
                           "crossOrigin": False}).encode()

    def _auth(self, flags, attested: bool) -> bytes:
        out = hashlib.sha256(self.rp_id.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count)
        if attested:
            out += b"\0" * 16 + struct.pack(">H", len(self.cred_id)) + self.cred_id + cbor(self.cose)
        return out

    def create(self, options: dict, *, flags=0x45, origin=None, kind="webauthn.create") -> dict:
        cd = self._client(kind, options["publicKey"]["challenge"], origin)
        att = cbor({"fmt": "none", "attStmt": {}, "authData": self._auth(flags, True)})
        return {"id": b64url(self.cred_id), "rawId": b64url(self.cred_id), "type": "public-key",
                "response": {"clientDataJSON": b64url(cd), "attestationObject": b64url(att)}}

    def get(self, options: dict, *, flags=0x05, step=1, origin=None, handle=None) -> dict:
        self.count += step
        cd = self._client("webauthn.get", options["publicKey"]["challenge"], origin)
        auth = self._auth(flags, False)
        sig = self._sign(auth + hashlib.sha256(cd).digest())
        resp = {"clientDataJSON": b64url(cd), "authenticatorData": b64url(auth), "signature": b64url(sig)}
        if handle is not None:
            resp["userHandle"] = b64url(handle)
        return {"id": b64url(self.cred_id), "rawId": b64url(self.cred_id), "type": "public-key", "response": resp}


def _opts(challenge: bytes) -> dict:
    return {"publicKey": {"challenge": b64url(challenge)}}


class WebAuthnTests(unittest.TestCase):
    CH = b"c" * 32

    def register(self, key, **kw):
        c = key.create(_opts(self.CH), **kw)["response"]
        return webauthn.verify_registration(
            client_data_json=b64url_decode(c["clientDataJSON"]),
            attestation_object=b64url_decode(c["attestationObject"]),
            challenge=self.CH, rp_id=RP_ID, origins=ORIGINS)

    def assertion(self, key, stored, sign_count=0, **kw):
        a = key.get(_opts(self.CH), **kw)["response"]
        return webauthn.verify_assertion(
            client_data_json=b64url_decode(a["clientDataJSON"]),
            authenticator_data=b64url_decode(a["authenticatorData"]),
            signature=b64url_decode(a["signature"]), challenge=self.CH, rp_id=RP_ID,
            origins=ORIGINS, public_key=stored["public_key"], sign_count=sign_count)

    def test_register_and_sign_in_with_each_algorithm(self):
        for alg in webauthn.SUPPORTED_ALGS:
            with self.subTest(alg=alg):
                key = SoftKey(alg)
                stored = self.register(key)
                self.assertEqual((stored["alg"], stored["credential_id"]), (alg, b64url(key.cred_id)))
                self.assertTrue(stored["uv"])
                self.assertEqual(self.assertion(key, stored)["sign_count"], 1)

    def test_registration_is_bound_to_challenge_origin_rp_and_touch(self):
        key = SoftKey()
        bad = [
            dict(origin="https://evil.example"),
            dict(kind="webauthn.get"),
            dict(flags=0x40),  # attested but nobody touched the key
        ]
        for kw in bad:
            with self.subTest(**kw), self.assertRaises(WebAuthnError):
                self.register(key, **kw)
        with self.assertRaises(WebAuthnError):
            self.register(SoftKey(rp_id="evil.example"))
        c = key.create(_opts(b"x" * 32))["response"]
        with self.assertRaises(WebAuthnError):
            webauthn.verify_registration(client_data_json=b64url_decode(c["clientDataJSON"]),
                                         attestation_object=b64url_decode(c["attestationObject"]),
                                         challenge=self.CH, rp_id=RP_ID, origins=ORIGINS)

    def test_assertion_rejects_wrong_key_bad_signature_and_old_counter(self):
        key, other = SoftKey(), SoftKey()
        stored = self.register(key)
        with self.assertRaises(WebAuthnError):
            self.assertion(other, stored)  # signed by a different key
        with self.assertRaises(WebAuthnError):
            self.assertion(key, stored, sign_count=5)  # counter 1 after 5: a clone
        with self.assertRaises(WebAuthnError):
            self.assertion(key, stored, flags=0x04)  # not touched
        with self.assertRaises(WebAuthnError):
            self.assertion(key, stored, origin="https://lcacode.com.evil.example")

    def test_counter_zero_is_allowed_when_the_key_never_counts(self):
        key = SoftKey(webauthn.EDDSA)
        stored = self.register(key)
        self.assertEqual(self.assertion(key, stored, step=0)["sign_count"], 0)

    def test_cbor_reader_refuses_odd_input(self):
        for raw in (b"\x9f\xff", b"\xbf\xff", b"\x5a\xff\xff\xff\xff", b"\xc0\x00", b"\x01\x02"):
            with self.subTest(raw=raw), self.assertRaises(WebAuthnError):
                webauthn.cbor_decode(raw)
        deep = b"\x81" * 20 + b"\x00"
        with self.assertRaises(WebAuthnError):
            webauthn.cbor_decode(deep)

    def test_unsupported_algorithm(self):
        with self.assertRaises(WebAuthnError):
            webauthn.load_public_key({1: 2, 3: -35, -1: 2, -2: b"x" * 48, -3: b"y" * 48})
        with self.assertRaises(WebAuthnError):  # not a point on P-256
            webauthn.load_public_key({1: 2, 3: -7, -1: 1, -2: b"\1" * 32, -3: b"\2" * 32})


class StoreTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cred = {"credential_id": "cred-a", "public_key": b"k", "alg": -7, "sign_count": 0, "uv": True}

    def tearDown(self):
        self.tmp.cleanup()

    def test_separate_database_file(self):
        org_store.list_users(self.root)  # lca.db
        dev_store.issue_enroll_code(self.root, "dev")
        self.assertTrue(dev_store.db_path(self.root).is_file())
        self.assertNotEqual(dev_store.db_path(self.root), db.db_path(self.root))
        conn = sqlite3.connect(db.db_path(self.root))
        try:
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
        self.assertFalse({n for n in names if n.startswith("dev_")})

    def test_enroll_code_is_one_use_per_user_and_stored_hashed(self):
        code = dev_store.issue_enroll_code(self.root, "dev")["code"]
        self.assertIsNone(dev_store.enroll_code_hash(self.root, "boss", code))
        h = dev_store.enroll_code_hash(self.root, "dev", code.lower().replace("-", " "))
        self.assertIsNotNone(h)
        raw = dev_store.db_path(self.root).read_bytes()
        self.assertNotIn(code.replace("-", "").encode(), raw)
        dev_store.add_credential(self.root, "dev", self.cred, "titan", code_hash=h)
        with self.assertRaises(dev_store.DevStoreError):
            dev_store.add_credential(self.root, "dev", {**self.cred, "credential_id": "b"}, code_hash=h)
        self.assertIsNone(dev_store.enroll_code_hash(self.root, "dev", code))

    def test_expired_code_and_new_code_replaces_old(self):
        old = dev_store.issue_enroll_code(self.root, "dev")["code"]
        new = dev_store.issue_enroll_code(self.root, "dev")["code"]
        self.assertIsNone(dev_store.enroll_code_hash(self.root, "dev", old))
        self.assertIsNotNone(dev_store.enroll_code_hash(self.root, "dev", new))
        gone = dev_store.issue_enroll_code(self.root, "dev", ttl_ms=-1)["code"]
        self.assertIsNone(dev_store.enroll_code_hash(self.root, "dev", gone))

    def test_challenge_is_single_use_and_typed(self):
        cid, ch = dev_store.new_challenge(self.root, "login", "dev")
        self.assertIsNone(dev_store.take_challenge(self.root, cid, "enroll"))
        cid, ch = dev_store.new_challenge(self.root, "login", "dev")
        self.assertEqual(dev_store.take_challenge(self.root, cid, "login")["challenge"], ch)
        self.assertIsNone(dev_store.take_challenge(self.root, cid, "login"))

    def test_sessions_hashed_expire_and_end_with_their_key(self):
        dev_store.add_credential(self.root, "dev", self.cred)
        dev_store.add_credential(self.root, "dev", {**self.cred, "credential_id": "cred-b"})
        s = dev_store.create_session(self.root, "dev", "cred-b")
        self.assertTrue(s["token"].startswith("lca_dev_"))
        self.assertNotIn(s["token"].encode(), dev_store.db_path(self.root).read_bytes())
        self.assertEqual(dev_store.session(self.root, s["token"])["username"], "dev")
        dev_store.revoke_credential(self.root, "dev", "cred-b")
        self.assertIsNone(dev_store.session(self.root, s["token"]))
        with self.assertRaises(dev_store.DevStoreError):  # the last key stays
            dev_store.revoke_credential(self.root, "dev", "cred-a")
        with self.assertRaises(dev_store.DevStoreError):  # not someone else's
            dev_store.revoke_credential(self.root, "boss", "cred-a")
        s2 = dev_store.create_session(self.root, "dev", "cred-a")
        self.assertTrue(dev_store.end_session(self.root, s2["token"]))
        self.assertIsNone(dev_store.session(self.root, s2["token"]))
        self.assertIsNone(dev_store.session(self.root, "lca_f_" + "x" * 43))

    def test_cli_issues_codes_only_for_active_users(self):
        org_store.create_user(self.root, "boss", "pw-123456789", "CEO")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(dev_store.main(["--project-dir", str(self.root), "enroll-code", "nobody"]), 1)
            self.assertEqual(dev_store.main(["--project-dir", str(self.root), "enroll-code", "boss"]), 0)
        code = out.getvalue().split(": ", 1)[1].split()[0]
        self.assertIsNotNone(dev_store.enroll_code_hash(self.root, "boss", code))


class GatewayDevLoginTests(Base):
    HUB = {"Origin": ORIGIN, "Content-Type": "application/json"}

    def post(self, route, body, token=None):
        headers = dict(self.HUB)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        status, _, data = self.req("POST", "/api/dev/" + route, json.dumps(body), headers)
        return status, json.loads(data or b"{}")

    def me(self, token):
        status, _, data = self.req("GET", "/api/dev/me", headers={"Origin": ORIGIN, "Authorization": f"Bearer {token}"})
        return status, json.loads(data or b"{}")

    def enroll(self, key=None, code=None, password="pw-123456789"):
        key = key or SoftKey()
        code = code or dev_store.issue_enroll_code(self.project, "dev")["code"]
        status, opts = self.post("enroll/options", {"username": "dev", "password": password, "code": code})
        self.assertEqual(status, 200, opts)
        status, body = self.post("enroll/finish", {"challenge_id": opts["challenge_id"], "label": "titan",
                                                   "credential": key.create(opts)})
        return key, status, body, opts

    def login(self, key, username="dev", **kw):
        status, opts = self.post("login/options", {"username": username})
        self.assertEqual(status, 200)
        return self.post("login/finish", {"challenge_id": opts["challenge_id"], "credential": key.get(opts, **kw)})

    def test_enroll_sign_in_me_logout(self):
        key, status, body, opts = self.enroll()
        self.assertEqual(status, 201, body)
        self.assertEqual(opts["publicKey"]["rp"]["id"], RP_ID)
        self.assertEqual(opts["publicKey"]["attestation"], "none")
        self.assertTrue(body["token"].startswith("lca_dev_"))
        status, body = self.login(key)
        self.assertEqual((status, body["username"], body["role"]), (200, "dev", "USER"))
        token = body["token"]
        status, me = self.me(token)
        self.assertEqual((status, me["username"], [k["label"] for k in me["keys"]]), (200, "dev", ["titan"]))
        self.assertEqual(self.post("logout", {}, token)[0], 200)
        self.assertEqual(self.me(token)[0], 401)

    def test_enrolment_needs_password_and_live_code(self):
        code = dev_store.issue_enroll_code(self.project, "dev")["code"]
        for body in ({"username": "dev", "password": "wrong-password", "code": code},
                     {"username": "dev", "password": "pw-123456789", "code": "AAAA-BBBB-CCCC"},
                     {"username": "boss", "password": "pw-123456789", "code": code},
                     {"username": "ghost", "password": "pw-123456789", "code": code}):
            with self.subTest(user=body["username"]):
                self.assertEqual(self.post("enroll/options", body), (403, {"error": "enroll_refused"}))
        _, status, _, _ = self.enroll(code=code)
        self.assertEqual(status, 201)
        status, body = self.post("enroll/options", {"username": "dev", "password": "pw-123456789", "code": code})
        self.assertEqual((status, body), (403, {"error": "enroll_refused"}))  # used up

    def test_access_key_is_not_a_developer_login(self):
        self.assertEqual(self.me(self.key)[0], 401)
        self.assertEqual(self.post("enroll/options", {}, self.key)[0], 400)  # no session: needs password + code

    def test_wrong_key_counter_rollback_and_other_origin_are_refused(self):
        key, *_ = self.enroll()
        self.assertEqual(self.login(SoftKey())[0], 401)               # a key never enrolled
        self.assertEqual(self.login(key)[0], 200)
        self.assertEqual(self.login(key, step=0)[0], 401)             # counter did not move: clone
        self.assertEqual(self.login(key, origin="https://evil.example")[0], 401)
        self.assertEqual(self.login(key, handle=b"someone else")[0], 401)
        self.assertEqual(self.login(key, username="boss")[0], 401)    # dev's key for boss's account
        self.assertEqual(self.login(key, handle=dev_store.user_handle("dev"))[0], 200)

    def test_challenge_cannot_be_replayed(self):
        key, *_ = self.enroll()
        status, opts = self.post("login/options", {"username": "dev"})
        cred = key.get(opts)
        self.assertEqual(self.post("login/finish", {"challenge_id": opts["challenge_id"], "credential": cred})[0], 200)
        self.assertEqual(self.post("login/finish", {"challenge_id": opts["challenge_id"], "credential": cred}),
                         (400, {"error": "challenge_expired"}))

    def test_signed_in_developer_adds_and_removes_a_second_key(self):
        key, _, body, _ = self.enroll()
        token = body["token"]
        second = SoftKey(webauthn.EDDSA)
        status, opts = self.post("enroll/options", {}, token)
        self.assertEqual(status, 200)
        self.assertEqual([c["id"] for c in opts["publicKey"]["excludeCredentials"]], [b64url(key.cred_id)])
        status, _ = self.post("enroll/finish", {"challenge_id": opts["challenge_id"], "label": "phone",
                                                "credential": second.create(opts)})  # no session: refused
        self.assertEqual(status, 401)
        status, opts = self.post("enroll/options", {}, token)
        status, added = self.post("enroll/finish", {"challenge_id": opts["challenge_id"], "label": "phone",
                                                    "credential": second.create(opts)}, token)
        self.assertEqual(status, 201)
        self.assertNotIn("token", added)
        self.assertEqual(self.login(second)[0], 200)
        self.assertEqual(self.post("keys/remove", {"id": b64url(second.cred_id)}, token), (200, {"ok": True}))
        self.assertEqual(self.post("keys/remove", {"id": b64url(key.cred_id)}, token)[0], 409)  # last key
        self.assertEqual(self.login(second)[0], 401)

    def test_inactive_user_loses_access(self):
        key, _, body, _ = self.enroll()
        org_store.set_user_active(self.project, "dev", False, "CEO")
        self.assertEqual(self.me(body["token"])[0], 401)
        self.assertEqual(self.login(key)[0], 401)

    def test_attempts_are_limited_and_cors_is_the_hub_only(self):
        status, _, _ = self.req("OPTIONS", "/api/dev/login/options",
                                headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
        self.assertEqual(status, 403)
        codes = [self.post("login/options", {"username": "dev"})[0] for _ in range(25)]
        self.assertIn(429, codes)
        self.assertEqual(codes[0], 200)

    def test_no_dev_tables_in_lca_db_and_methods(self):
        self.enroll()
        names = {r["name"] for r in org_store._read(self.project, "SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertFalse({n for n in names if n.startswith("dev_")})
        self.assertEqual(self.req("GET", "/api/dev/login/options", headers={"Origin": ORIGIN})[0], 405)
        self.assertEqual(self.post("nope", {})[0], 404)


if __name__ == "__main__":
    unittest.main()

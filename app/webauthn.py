"""WebAuthn checks for the developer login (F5): hardware security keys and passkeys.

The browser does the ceremony (``navigator.credentials.create`` / ``.get``); this module checks
what it sends back, the way the WebAuthn Level 2 spec says a relying party must:

  registration  clientDataJSON (type, challenge, origin) + attestationObject -> authData
                (RP ID hash, user present, attested credential) -> the credential's COSE public key
  login         clientDataJSON + authenticatorData + signature over authData || SHA-256(clientDataJSON),
                checked with the stored public key; the signature counter must move forward

Attestation is requested as "none" and not trusted: the enrolment code and the account password
decide who may add a key, not the key's maker. Algorithms: ES256 (-7, Titan and most passkeys),
EdDSA (-8) and RS256 (-257). Signatures are checked with the ``cryptography`` package; the small
CBOR reader below only accepts the definite-length subset authenticators send.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import struct

ES256, EDDSA, RS256 = -7, -8, -257
SUPPORTED_ALGS = (ES256, EDDSA, RS256)

FLAG_UP = 0x01   # user present (touched the key)
FLAG_UV = 0x04   # user verified (PIN / biometric)
FLAG_AT = 0x40   # attested credential data included
FLAG_ED = 0x80   # extension data included

MAX_CBOR_DEPTH = 8


class WebAuthnError(ValueError):
    """The browser's answer does not prove what it claims. The message is safe to log."""


# ---------- base64url ----------

def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text) -> bytes:
    if not isinstance(text, str) or len(text) > 65536:
        raise WebAuthnError("expected base64url text")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError) as exc:
        raise WebAuthnError("bad base64url") from exc


# ---------- CBOR (definite lengths only) ----------

def _cbor_item(data: bytes, pos: int, depth: int):
    if depth > MAX_CBOR_DEPTH:
        raise WebAuthnError("CBOR nested too deep")
    if pos >= len(data):
        raise WebAuthnError("CBOR truncated")
    head = data[pos]
    major, info = head >> 5, head & 0x1F
    pos += 1
    if info < 24:
        value = info
    elif info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        if pos + size > len(data):
            raise WebAuthnError("CBOR truncated")
        value = int.from_bytes(data[pos:pos + size], "big")
        pos += size
    else:
        raise WebAuthnError("CBOR indefinite lengths are not accepted")
    if major == 0:
        return value, pos
    if major == 1:
        return -1 - value, pos
    if major in (2, 3):
        if pos + value > len(data):
            raise WebAuthnError("CBOR truncated")
        raw = data[pos:pos + value]
        pos += value
        if major == 2:
            return bytes(raw), pos
        try:
            return raw.decode("utf-8"), pos
        except UnicodeDecodeError as exc:
            raise WebAuthnError("CBOR text is not UTF-8") from exc
    if major == 4:
        items = []
        for _ in range(value):
            item, pos = _cbor_item(data, pos, depth + 1)
            items.append(item)
        return items, pos
    if major == 5:
        out = {}
        for _ in range(value):
            key, pos = _cbor_item(data, pos, depth + 1)
            if not isinstance(key, (int, str)):
                raise WebAuthnError("CBOR map key must be an int or text")
            item, pos = _cbor_item(data, pos, depth + 1)
            out[key] = item
        return out, pos
    if major == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], pos
    raise WebAuthnError("CBOR type not accepted")


def cbor_decode(data: bytes, *, allow_rest: bool = False):
    """Decode one CBOR item. Returns the item, or (item, bytes left) when ``allow_rest``."""
    item, pos = _cbor_item(bytes(data), 0, 0)
    if allow_rest:
        return item, bytes(data[pos:])
    if pos != len(data):
        raise WebAuthnError("trailing bytes after CBOR")
    return item


# ---------- authenticator data ----------

def parse_auth_data(auth: bytes) -> dict:
    if len(auth) < 37:
        raise WebAuthnError("authenticator data too short")
    out = {"rp_id_hash": auth[:32], "flags": auth[32], "sign_count": struct.unpack(">I", auth[33:37])[0]}
    rest = auth[37:]
    if out["flags"] & FLAG_AT:
        if len(rest) < 18:
            raise WebAuthnError("attested credential data too short")
        cred_len = struct.unpack(">H", rest[16:18])[0]
        if cred_len == 0 or cred_len > 1023 or len(rest) < 18 + cred_len:
            raise WebAuthnError("bad credential id length")
        out["aaguid"] = rest[:16]
        out["credential_id"] = rest[18:18 + cred_len]
        key, rest = cbor_decode(rest[18 + cred_len:], allow_rest=True)
        if not isinstance(key, dict):
            raise WebAuthnError("credential public key is not a COSE map")
        out["cose_key"] = key
    if out["flags"] & FLAG_ED:
        _, rest = cbor_decode(rest, allow_rest=True)
    if rest:
        raise WebAuthnError("trailing bytes in authenticator data")
    return out


# ---------- COSE public keys ----------

def _cose_encode_int(major: int, value: int) -> bytes:
    if value < 24:
        return bytes([(major << 5) | value])
    for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
        if value < 1 << (8 * size):
            return bytes([(major << 5) | info]) + value.to_bytes(size, "big")
    raise WebAuthnError("CBOR integer too large")


def cose_encode(key: dict) -> bytes:
    """Canonical CBOR for a COSE key map (int keys, int/bytes values): what we store."""
    out = _cose_encode_int(5, len(key))
    for k in sorted(key, key=lambda x: (x < 0, abs(x))):
        for v in (k, key[k]):
            if isinstance(v, bool) or not isinstance(v, (int, bytes)):
                raise WebAuthnError("COSE key holds an unexpected value")
            if isinstance(v, bytes):
                out += _cose_encode_int(2, len(v)) + v
            elif v >= 0:
                out += _cose_encode_int(0, v)
            else:
                out += _cose_encode_int(1, -1 - v)
    return out


def load_public_key(cose: dict):
    """(alg, key object) for a supported COSE key, or WebAuthnError."""
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

    alg, kty = cose.get(3), cose.get(1)
    try:
        if alg == ES256 and kty == 2 and cose.get(-1) == 1:
            x, y = cose.get(-2), cose.get(-3)
            if not (isinstance(x, bytes) and isinstance(y, bytes) and len(x) == 32 and len(y) == 32):
                raise WebAuthnError("bad P-256 point")
            nums = ec.EllipticCurvePublicNumbers(int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1())
            return alg, nums.public_key()
        if alg == EDDSA and kty == 1 and cose.get(-1) == 6:
            x = cose.get(-2)
            if not isinstance(x, bytes) or len(x) != 32:
                raise WebAuthnError("bad Ed25519 key")
            return alg, ed25519.Ed25519PublicKey.from_public_bytes(x)
        if alg == RS256 and kty == 3:
            n, e = cose.get(-1), cose.get(-2)
            if not (isinstance(n, bytes) and isinstance(e, bytes)) or len(n) < 256:
                raise WebAuthnError("RSA key must be 2048 bits or more")
            return alg, rsa.RSAPublicNumbers(int.from_bytes(e, "big"), int.from_bytes(n, "big")).public_key()
    except ValueError as exc:  # point not on the curve, bad numbers
        raise WebAuthnError("public key does not load") from exc
    raise WebAuthnError("key type or algorithm not supported (use ES256, EdDSA or RS256)")


def verify_signature(alg: int, key, signature: bytes, data: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, padding

    try:
        if alg == ES256:
            key.verify(signature, data, ec.ECDSA(hashes.SHA256()))
        elif alg == EDDSA:
            key.verify(signature, data)
        elif alg == RS256:
            key.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
        else:
            return False
    except (InvalidSignature, ValueError):
        return False
    return True


# ---------- ceremonies ----------

def _client_data(raw: bytes, kind: str, challenge: bytes, origins) -> dict:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise WebAuthnError("clientDataJSON is not JSON") from exc
    if not isinstance(data, dict) or data.get("type") != kind:
        raise WebAuthnError(f"clientDataJSON type is not {kind}")
    got = data.get("challenge")
    if not isinstance(got, str) or not hmac.compare_digest(got.encode(), b64url(challenge).encode()):
        raise WebAuthnError("challenge does not match")
    if data.get("origin") not in origins:
        raise WebAuthnError("origin not allowed")
    if data.get("crossOrigin") is True:
        raise WebAuthnError("cross-origin iframe not allowed")
    return data


def _check_rp(auth: dict, rp_id: str) -> None:
    if not hmac.compare_digest(auth["rp_id_hash"], hashlib.sha256(rp_id.encode()).digest()):
        raise WebAuthnError("RP ID does not match")
    if not auth["flags"] & FLAG_UP:
        raise WebAuthnError("the user did not touch the key")


def verify_registration(*, client_data_json: bytes, attestation_object: bytes, challenge: bytes,
                        rp_id: str, origins) -> dict:
    """Check a navigator.credentials.create() answer. Returns the credential to store."""
    _client_data(client_data_json, "webauthn.create", challenge, origins)
    att = cbor_decode(attestation_object)
    if not isinstance(att, dict) or not isinstance(att.get("authData"), bytes) or not isinstance(att.get("fmt"), str):
        raise WebAuthnError("bad attestation object")
    auth = parse_auth_data(att["authData"])
    _check_rp(auth, rp_id)
    if "credential_id" not in auth:
        raise WebAuthnError("no credential in the attestation")
    alg, _ = load_public_key(auth["cose_key"])
    return {"credential_id": b64url(auth["credential_id"]), "public_key": cose_encode(auth["cose_key"]),
            "alg": alg, "sign_count": auth["sign_count"], "uv": bool(auth["flags"] & FLAG_UV)}


def verify_assertion(*, client_data_json: bytes, authenticator_data: bytes, signature: bytes,
                     challenge: bytes, rp_id: str, origins, public_key: bytes, sign_count: int) -> dict:
    """Check a navigator.credentials.get() answer against the stored key. Returns the new counter."""
    _client_data(client_data_json, "webauthn.get", challenge, origins)
    auth = parse_auth_data(authenticator_data)
    _check_rp(auth, rp_id)
    alg, key = load_public_key(cbor_decode(public_key))
    signed = authenticator_data + hashlib.sha256(client_data_json).digest()
    if not verify_signature(alg, key, signature, signed):
        raise WebAuthnError("signature does not verify")
    new = auth["sign_count"]
    if (new or sign_count) and new <= sign_count:
        raise WebAuthnError("signature counter went backwards (a cloned key?)")
    return {"sign_count": new, "uv": bool(auth["flags"] & FLAG_UV)}

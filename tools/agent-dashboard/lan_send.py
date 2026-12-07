#!/usr/bin/env python3
"""Send the Data Center Unit's status payload to the LAN receiver on the i5-7400 (outbound only).

    python3 tools/agent-dashboard/lan_send.py --dry-run   # show what would be sent
    python3 tools/agent-dashboard/lan_send.py             # sign and send

Run by the dashboard only after you approve the queued "LAN sync" action.

- The payload is data (system and department status). The receiver writes it to a folder and
  never executes anything from it.
- Settings come from environment variables, or from tools/agent-dashboard/state/lan.env
  (git-ignored): LCA_LAN_RECEIVER_URL, LCA_LAN_HMAC_KEY, LCA_LAN_NODE_ID. The key is never
  printed.
- The receiver URL must be http://<private IPv4>:<port>/lca/... : a public address, a hostname
  or 0.0.0.0 is refused.
- Signature: hex HMAC-SHA256(key, "<ts>\\n<nonce>\\n" + body), sent as X-LCA-Signature: v1=<hex>
  with X-LCA-Timestamp and X-LCA-Nonce. deploy/lan/receiver.ps1 checks the same string.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = Path(os.environ.get("AGENT_DASH_STATE", HERE / "state"))
MAX_BYTES = 65536
MAX_AGE_S = 600
MIN_KEY_LEN = 32
NODE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")


def load_settings(state: Path = STATE, environ: dict | None = None) -> dict:
    env = dict(os.environ if environ is None else environ)
    file = state / "lan.env"
    if file.is_file():
        for line in file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip().strip("'\""))
    return {"url": env.get("LCA_LAN_RECEIVER_URL", ""), "key": env.get("LCA_LAN_HMAC_KEY", ""),
            "node": env.get("LCA_LAN_NODE_ID", "") or "laptop"}


def check_url(url: str, allow_loopback: bool = False) -> str:
    u = urllib.parse.urlparse(url)
    if u.scheme != "http" or not u.hostname or not u.port:
        raise ValueError("LCA_LAN_RECEIVER_URL must look like http://192.168.1.20:8445/lca/")
    try:
        ip = ipaddress.IPv4Address(u.hostname)
    except ValueError:
        raise ValueError("the receiver must be an IPv4 address, not a hostname") from None
    if ip.is_unspecified:
        raise ValueError("0.0.0.0 is not a receiver address")
    if ip.is_loopback and not allow_loopback:
        raise ValueError("loopback is only allowed in tests")
    if not (ip.is_private or ip.is_loopback) or ip.is_link_local:
        raise ValueError(f"{ip} is not a private LAN address")
    if not (u.path or "/").startswith("/lca/"):
        raise ValueError("the receiver path must start with /lca/")
    return f"http://{ip}:{u.port}/lca/v1/payload"


def sign(key: str, ts: str, nonce: str, body: bytes) -> str:
    return hmac.new(key.encode(), f"{ts}\n{nonce}\n".encode() + body, hashlib.sha256).hexdigest()


def build(state: Path, node: str) -> bytes:
    path = state / "hq" / "dcu" / "outbox" / "latest.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("no payload yet: dispatch 'lan_payload' to the Data Center Unit first") from None
    if time.time() - payload.get("ts", 0) > MAX_AGE_S:
        raise ValueError("the payload is older than 10 minutes: dispatch 'lan_payload' again")
    if payload.get("kind") != "status":
        raise ValueError("only status payloads are sent")
    if not NODE_RE.fullmatch(node):
        raise ValueError("LCA_LAN_NODE_ID: letters, digits, - and _ only")
    payload["node"] = node
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    if len(body) > MAX_BYTES:
        raise ValueError("payload too large")
    return body


def send(state: Path = STATE, dry_run: bool = False, allow_loopback: bool = False,
         environ: dict | None = None) -> dict:
    cfg = load_settings(state, environ)
    target = check_url(cfg["url"], allow_loopback) if cfg["url"] else None
    body = build(state, cfg["node"])
    report = {"target": target, "bytes": len(body), "node": cfg["node"],
              "key": "set" if cfg["key"] else "missing", "dry_run": dry_run}
    if dry_run:
        return {**report, "ok": True, "payload": json.loads(body)}
    if not target:
        raise ValueError("LCA_LAN_RECEIVER_URL is not set")
    if len(cfg["key"]) < MIN_KEY_LEN:
        raise ValueError(f"LCA_LAN_HMAC_KEY is missing or shorter than {MIN_KEY_LEN} characters")
    ts, nonce = str(int(time.time())), secrets.token_hex(16)
    req = urllib.request.Request(target, body, method="POST", headers={
        "Content-Type": "application/json", "X-LCA-Timestamp": ts, "X-LCA-Nonce": nonce,
        "X-LCA-Signature": "v1=" + sign(cfg["key"], ts, nonce, body)})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # LAN: never via a proxy
    try:
        with opener.open(req, timeout=10) as r:
            return {**report, "ok": 200 <= r.status < 300, "status": r.status}
    except urllib.error.HTTPError as exc:
        return {**report, "ok": False, "status": exc.code}
    except OSError as exc:
        return {**report, "ok": False, "error": type(exc).__name__}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Send the HQ status payload to the LAN receiver")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    try:
        result = send(dry_run=args.dry_run)
    except ValueError as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

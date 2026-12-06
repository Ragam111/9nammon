#!/usr/bin/env python3
"""Fail if a real-looking secret, or a file that should never be committed, is in Git.

    python3 scripts/scan_secrets.py            # scans `git ls-files` (what CI and GitHub see)
    python3 scripts/scan_secrets.py FILE...    # scans just these files

Looks for LCA Access Keys and developer session tokens, private keys, GitHub / AWS / Slack /
Cloudflare tokens, and committed .env, .db, .pem and .key files. Findings are printed as
file:line and the pattern name; the matched text itself is never printed. Test fixtures that
need a key-shaped string build it at run time (``"lca_f_" + "A" * 40``) instead of spelling it.
A line that must hold one anyway can end with the marker ``secret-scan: allow``.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOW = "secret-scan: allow"
MAX_BYTES = 2_000_000

PATTERNS = [
    ("LCA Access Key", re.compile(r"\blca_[fp]_[A-Za-z0-9_-]{32,64}\b")),
    ("LCA developer session", re.compile(r"\blca_dev_[A-Za-z0-9_-]{30,80}\b")),
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("Cloudflare tunnel token", re.compile(r"TUNNEL_TOKEN\s*[=:]\s*['\"]?eyJ[A-Za-z0-9_-]{20,}")),
    ("Anthropic/OpenAI key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{32,}")),
]

# Files that must never be tracked, whatever they contain.
FORBIDDEN = re.compile(
    r"(?:^|/)(?:\.env(?:\.[^/]*)?|[^/]*\.(?:db|sqlite3?|pem|key|p12|pfx|lcabak)|org\.json|id_(?:rsa|ed25519|ecdsa))$"
)
FORBIDDEN_OK = re.compile(r"(?:^|/)[^/]*\.env\.example$|(?:^|/)\.env\.example$|(?:^|/)_\.env\.example$")


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)
    return [p for p in out.stdout.decode("utf-8", "replace").split("\0") if p]


def scan_text(rel: str, text: str) -> list[str]:
    found = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if ALLOW in line:
            continue
        for name, rx in PATTERNS:
            if rx.search(line):
                found.append(f"{rel}:{lineno}: {name}")
    return found


def scan(paths: list[str]) -> list[str]:
    findings = []
    for rel in paths:
        if FORBIDDEN.search(rel) and not FORBIDDEN_OK.search(rel):
            findings.append(f"{rel}: file type that must not be committed")
            continue
        path = ROOT / rel
        try:
            if not path.is_file() or path.stat().st_size > MAX_BYTES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\0" in data[:4096]:  # binary
            continue
        findings += scan_text(rel, data.decode("utf-8", "replace"))
    return findings


def main(argv: list[str]) -> int:
    paths = argv or tracked()
    findings = scan(paths)
    for f in findings:
        print(f"SECRET? {f}")
    if findings:
        print(f"\n{len(findings)} finding(s). Remove the value (and rotate it if it was real), "
              f"or mark a deliberate fixture with '{ALLOW}'.", file=sys.stderr)
        return 1
    print(f"secret scan: OK ({len(paths)} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

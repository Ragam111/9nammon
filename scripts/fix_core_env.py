#!/usr/bin/env python3
"""Check and repair deploy/core/.env without ever printing a secret value.

    python3 scripts/fix_core_env.py            # report only (exit 1 if something needs fixing)
    python3 scripts/fix_core_env.py --fix      # repair in place (keeps a .env.bak, mode 600)

What it repairs:
- CRLF line endings and a UTF-8 BOM (Windows editors).
- TUNNEL_TOKEN pasted with <angle brackets>, quotes, spaces, a trailing \\r, or with the whole
  "docker run ... --token <value>" / "cloudflared service install <value>" command around it.
- Duplicate keys (the last one wins in docker compose; the earlier ones are dropped).
- LCA_ISSUANCE_SECRET that is empty, a placeholder or shorter than 32 characters: replaced with
  a fresh 64-char hex value (this turns /api/keys/issue on; it is still HMAC-gated).
- The data folder (LCA_DATA_DIR, default ./data): created if missing; ownership is checked
  against LCA_UID:LCA_GID and fixed when run with enough rights (else the exact command is shown).

What it prints: key names, lengths, yes/no checks and the tunnel id (which identifies the
tunnel in the dashboard and is not a credential). Never a token, secret or password.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import shlex
import sys
from pathlib import Path

CORE = Path(__file__).resolve().parent.parent / "deploy" / "core"
PLACEHOLDERS = {"", "changeme", "change-me", "xxx", "todo", "secret", "your-secret", "placeholder"}
JWT_LIKE = re.compile(r"eyJ[A-Za-z0-9_\-+/=]{20,}")


def clean_token(raw: str) -> str:
    """Pull the tunnel token out of whatever was pasted around it."""
    v = raw.replace("\r", "").strip().strip("\"'").strip()
    v = v.strip("<>").strip()
    m = JWT_LIKE.search(v)  # "docker run ... --token eyJ..." or "service install eyJ..."
    return m.group(0) if m else v


def token_info(token: str) -> dict:
    """Shape checks only. The token is base64 JSON {"a": account, "t": tunnel id, "s": secret}."""
    info = {"length": len(token), "starts_eyJ": token.startswith("eyJ"), "decodes": False, "tunnel_id": None}
    try:
        pad = "=" * (-len(token) % 4)
        data = json.loads(base64.b64decode(token + pad, altchars=b"-_" if "-" in token or "_" in token else None))
        if isinstance(data, dict) and {"a", "t", "s"} <= data.keys():
            info["decodes"] = True
            info["tunnel_id"] = str(data["t"])
    except (ValueError, TypeError):
        pass
    return info


def parse(text: str) -> list[tuple[str | None, str]]:
    """Lines as (key, value) for assignments, (None, line) for comments and blanks."""
    out: list[tuple[str | None, str]] = []
    for line in text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", line)
        out.append((m.group(1), m.group(2)) if m else (None, line))
    while out and out[-1] == (None, ""):
        out.pop()
    return out


def repair(text: str) -> tuple[str, list[str]]:
    """Return (new text, list of changes made). Pure: no I/O, no secret values in messages."""
    notes: list[str] = []
    if "\r" in text:
        notes.append("converted CRLF line endings to LF")
    if text.startswith("﻿"):
        notes.append("removed the UTF-8 BOM")
    rows = parse(text)

    last = {}
    for i, (k, _) in enumerate(rows):
        if k:
            last[k] = i
    kept = []
    for i, (k, v) in enumerate(rows):
        if k and last[k] != i:
            notes.append(f"dropped an earlier duplicate {k}= line (the last one was kept)")
            continue
        kept.append((k, v))

    fixed = []
    for k, v in kept:
        if k == "TUNNEL_TOKEN":
            clean = clean_token(v)
            if clean != v:
                notes.append("cleaned TUNNEL_TOKEN (brackets/quotes/spaces/command text removed)")
            v = clean
        elif k == "LCA_ISSUANCE_SECRET":
            plain = v.strip().strip("\"'").strip()
            if plain.lower() in PLACEHOLDERS or len(plain) < 32:
                v = secrets.token_hex(32)
                notes.append("generated a new 64-char LCA_ISSUANCE_SECRET (was empty, a placeholder or too short)")
        elif v != v.strip() and not v.lstrip().startswith("#"):
            notes.append(f"trimmed spaces around {k}")
            v = v.strip()
        fixed.append((k, v))

    if not any(k == "LCA_ISSUANCE_SECRET" for k, _ in fixed):
        fixed.append(("LCA_ISSUANCE_SECRET", secrets.token_hex(32)))
        notes.append("added a 64-char LCA_ISSUANCE_SECRET (it was missing)")

    body = "\n".join(f"{k}={v}" if k else v for k, v in fixed) + "\n"
    return body, notes


def values(text: str) -> dict[str, str]:
    return {k: v for k, v in parse(text) if k}


def check_data_dir(env: dict[str, str], fix: bool) -> list[str]:
    problems = []
    data = Path(env.get("LCA_DATA_DIR") or "./data")
    data = data if data.is_absolute() else (CORE / data).resolve()
    uid, gid = int(env.get("LCA_UID") or 1000), int(env.get("LCA_GID") or 1000)
    if not data.exists():
        if fix:
            data.mkdir(parents=True, mode=0o750)
            print(f"created {data}")
        else:
            problems.append(f"data folder {data} does not exist")
            return problems
    wrong = []
    for p in [data, *data.rglob("*")]:
        try:
            st = p.lstat()
        except OSError:
            continue
        if (st.st_uid, st.st_gid) != (uid, gid):
            wrong.append(p)
    if wrong:
        if fix and os.geteuid() == 0:
            for p in wrong:
                os.lchown(p, uid, gid)
            print(f"set owner {uid}:{gid} on {len(wrong)} path(s) under {data}")
        else:
            problems.append(f"{len(wrong)} path(s) under {data} are not owned by {uid}:{gid}; run: "
                            f"sudo chown -R {uid}:{gid} {shlex.quote(str(data))}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--fix", action="store_true", help="write the repaired .env (keeps .env.bak)")
    ap.add_argument("--env", type=Path, default=CORE / ".env")
    args = ap.parse_args(argv)

    if not args.env.exists():
        print(f"missing {args.env}: cp {CORE / '.env.example'} {args.env}  (then add TUNNEL_TOKEN)")
        return 1
    text = args.env.read_text(encoding="utf-8", errors="replace")
    new, notes = repair(text)
    env = values(new)

    tok = env.get("TUNNEL_TOKEN", "")
    info = token_info(tok)
    print(f"TUNNEL_TOKEN   : length={info['length']} starts_eyJ={info['starts_eyJ']} "
          f"decodes={info['decodes']} tunnel_id={info['tunnel_id'] or '-'}")
    print(f"ISSUANCE_SECRET: length={len(env.get('LCA_ISSUANCE_SECRET', ''))}")
    for n in notes:
        print(("fixed: " if args.fix else "would fix: ") + n)

    problems = []
    if not info["decodes"]:
        problems.append("TUNNEL_TOKEN is not a valid tunnel token: copy it again from Zero Trust > Networks > "
                        "Tunnels > your tunnel > Configure > Docker (only the eyJ... part)")

    if args.fix and notes:
        bak = args.env.with_name(args.env.name + ".bak")
        bak.write_text(text, encoding="utf-8")
        os.chmod(bak, 0o600)
        tmp = args.env.with_name(args.env.name + ".tmp")
        tmp.write_text(new, encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, args.env)
        print(f"wrote {args.env} (previous copy: {bak.name}); restart with: "
              "cd deploy/core && docker compose up -d --force-recreate")
    elif notes:
        problems.append("run again with --fix to apply the changes above")

    problems += check_data_dir(env, args.fix)
    for p in problems:
        print("TODO: " + p)
    if not problems:
        print("deploy/core/.env looks good")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

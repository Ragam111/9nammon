"""Enforce the Domain A / Domain B split. Exit 1 on any violation.

Domain A = apps/public-hub (public overview + subscription hub).
Domain B = everything else that runs LCA: server.py, lca_core/, app/, org_store.py ...

Rules:
  A1  Domain A source imports only files inside apps/public-hub or npm packages.
  A2  Domain A never names a core host, port or module (no localhost gateway, no Ollama,
      no lca_core, no relative /api/ calls, no nginx proxy_pass). Its only backend is the external
      subscription service.
  A3  Domain A holds no secret material or private address: no private keys, no
      database DSNs, no RFC 1918 IPs, no literal Access Keys, and no VITE_* variable named
      like a secret (VITE_* values are baked into the public bundle).
  A4  The only bridge to Domain B is src/lib/coreApi.ts (the workspace calls the gated
      gateway at VITE_CORE_API_URL with the key in a header). No other Domain A file may
      contain an /api/ path, and no Domain A file may send cookies (credentials:
      "include") or touch document.cookie. coreApi.ts must send credentials: "omit".
  B1  No Domain B Python file references Domain A.
  C1  The tier numbers Domain A shows match what the core enforces
      (org_store.TIER_DAILY_LIMIT, TIER_TOKEN_LIMITS, app/usage_store.TIER_UNIT_PRICE).

Usage: python scripts/check_domain_boundary.py
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOMAIN_A = ROOT / "apps" / "public-hub"
A_SOURCES = ("src", "index.html", "vite.config.ts", "nginx.conf", "Dockerfile")
A_EXTS = {".ts", ".tsx", ".js", ".jsx", ".css", ".html"}
A_ENV_GLOB = ".env*"  # .env, .env.example, .env.production ... all end up in the build

IMPORT_RE = re.compile(r"""(?:import|export)\s[^'"]*?from\s*['"]([^'"]+)['"]|import\s*\(\s*['"]([^'"]+)['"]\s*\)|@import\s+['"]([^'"]+)['"]""")
FORBIDDEN_A = [
    (re.compile(r"(?:127\.0\.0\.1|localhost|0\.0\.0\.0):(?:84\d\d|11434|8000|8001|8010)\b"), "core host:port"),
    (re.compile(r"\blca_core\b"), "lca_core module"),
    (re.compile(r"\b(?:server|org_store|lca_app|local_coder)\.py\b"), "core Python file"),
    (re.compile(r"""fetch\(\s*['"`]/api/"""), "same-origin /api call"),
    (re.compile(r"""['"`]/api/"""), "core /api path"),
    (re.compile(r"^\s*proxy_pass\b"), "reverse proxy (Domain A serves static files only)"),
]
SECRETS_A = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "private key"),
    (re.compile(r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|rediss?|amqps?|mssql|sqlserver)://", re.I),
     "database/queue DSN"),
    (re.compile(r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.])"),
     "private IP address"),
    (re.compile(r"\blca_[fp]_[A-Za-z0-9_-]{32,}"), "literal Access Key"),
    (re.compile(r"\bVITE_\w*(?:SECRET|PRIVATE|PASSWORD|PASSWD|TOKEN|DSN|API_KEY)\w*", re.I),
     "secret-named VITE_ variable (VITE_ values are public)"),
]
CORE_BRIDGE = Path("src/lib/coreApi.ts")
API_PATH = re.compile(r"/api/")
COOKIE_USE = [
    (re.compile(r"""credentials\s*:\s*['"`]include['"`]"""), "sends cookies (credentials: include)"),
    (re.compile(r"\bdocument\.cookie\b"), "touches document.cookie"),
]
SKIP_DIRS = {".git", ".claude", "node_modules", "dist", ".venv", "__pycache__", "public-hub"}
# Files that name Domain A only to keep agents out of it. Keep this list short.
# Operator tools that run on the PC and may launch Domain A's build script. They are not
# Domain B code: nothing in the core imports them and they are not in any image.
OPERATOR_TOOLS = {"tools/agent-dashboard/server.py"}
BOUNDARY_ENFORCERS = {
    "scripts/check_domain_boundary.py",
    "tests/test_domain_boundary.py",
    "swarm_telemetry/loop.py",
    "tests/test_swarm_loop.py",
}


def _a_files():
    for name in A_SOURCES:
        p = DOMAIN_A / name
        if p.is_file():
            yield p
        elif p.is_dir():
            yield from (f for f in p.rglob("*") if f.is_file() and f.suffix in A_EXTS)
    yield from sorted(f for f in DOMAIN_A.glob(A_ENV_GLOB) if f.is_file())


def check_domain_a() -> list[str]:
    errors = []
    root = DOMAIN_A.resolve()
    for f in _a_files():
        text = f.read_text(encoding="utf-8")
        rel = (Path("apps/public-hub") / f.relative_to(DOMAIN_A)).as_posix()  # same report on Windows
        for m in IMPORT_RE.finditer(text):
            spec = next(g for g in m.groups() if g)
            if spec.startswith("."):
                target = (f.parent / spec).resolve()
                if root not in target.parents and target != root:
                    errors.append(f"A1 {rel}: import '{spec}' leaves apps/public-hub")
            elif spec.startswith("/"):
                errors.append(f"A1 {rel}: absolute import '{spec}'")
        for lineno, line in enumerate(text.splitlines(), 1):
            for pattern, label in FORBIDDEN_A:
                if pattern.search(line):
                    errors.append(f"A2 {rel}:{lineno}: {label}: {line.strip()[:100]}")
            in_bridge = f.relative_to(DOMAIN_A) == CORE_BRIDGE
            if not in_bridge and API_PATH.search(line) and f.suffix in A_EXTS:
                errors.append(f"A4 {rel}:{lineno}: /api/ path outside {CORE_BRIDGE.as_posix()}")
            for pattern, label in COOKIE_USE:
                if pattern.search(line):
                    errors.append(f"A4 {rel}:{lineno}: {label}")
            for pattern, label in SECRETS_A:
                if pattern.search(line):
                    # never echo the matched line: it may be the secret itself
                    errors.append(f"A3 {rel}:{lineno}: {label}")
    bridge = DOMAIN_A / CORE_BRIDGE
    if bridge.is_file():
        text = bridge.read_text(encoding="utf-8")
        if not re.search(r"""credentials\s*:\s*['"]omit['"]""", text):
            errors.append(f"A4 apps/public-hub/{CORE_BRIDGE.as_posix()}: must send credentials: \"omit\"")
        if re.search(r"\b(?:localStorage|sessionStorage)\b", text):
            errors.append(f"A4 apps/public-hub/{CORE_BRIDGE.as_posix()}: the bridge must not read browser storage")
    return errors


def check_domain_b() -> list[str]:
    errors = []
    needle = re.compile(r"public[-_]hub")
    for f in ROOT.rglob("*.py"):
        if SKIP_DIRS.intersection(f.relative_to(ROOT).parts):
            continue
        if f.relative_to(ROOT).as_posix() in BOUNDARY_ENFORCERS | OPERATOR_TOOLS:
            continue
        for lineno, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if needle.search(line):
                errors.append(f"B1 {f.relative_to(ROOT).as_posix()}:{lineno}: references Domain A")
    return errors


def _py_dict(path: Path, name: str) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise LookupError(f"{name} not found in {path}")


def _ts_tier(text: str, tier: str, field: str) -> float | None:
    block = re.search(r'id:\s*"%s"(.*?)\n\s*\}' % re.escape(tier), text, re.S)
    if not block:
        return None
    m = re.search(r"%s:\s*([0-9.]+)" % field, block.group(1))
    return float(m.group(1)) if m else None


def check_catalog() -> list[str]:
    errors = []
    limits = _py_dict(ROOT / "org_store.py", "TIER_DAILY_LIMIT")
    prices = _py_dict(ROOT / "app" / "usage_store.py", "TIER_UNIT_PRICE")
    catalog = (DOMAIN_A / "src" / "lib" / "catalog.ts").read_text(encoding="utf-8")
    for tier in sorted(set(limits) | set(prices)):
        shown_limit = _ts_tier(catalog, tier, "dailyLimit")
        shown_price = _ts_tier(catalog, tier, "unitPriceThb")
        if shown_limit is None or shown_price is None:
            errors.append(f"C1 catalog.ts has no complete entry for tier '{tier}'")
            continue
        if shown_limit != limits.get(tier):
            errors.append(f"C1 tier '{tier}' dailyLimit {shown_limit:g} != org_store {limits.get(tier)}")
        if abs(shown_price - prices.get(tier, -1)) > 1e-9:
            errors.append(f"C1 tier '{tier}' unitPriceThb {shown_price:g} != usage_store {prices.get(tier)}")
    tokens = _py_dict(ROOT / "org_store.py", "TIER_TOKEN_LIMITS")
    for tier in sorted(tokens):
        for window, field in (("burst", "burstTokens"), ("monthly", "monthlyTokens")):
            shown = _ts_tier(catalog, tier, field)
            if shown is None:
                errors.append(f"C1 catalog.ts tier '{tier}' has no {field}")
            elif shown != tokens[tier][window]:
                errors.append(f"C1 tier '{tier}' {field} {shown:g} != org_store {tokens[tier][window]}")
    return errors


def run() -> list[str]:
    return check_domain_a() + check_domain_b() + check_catalog()


def main() -> int:
    errors = run()
    for e in errors:
        print(e)
    print("domain boundary: OK" if not errors else f"domain boundary: {len(errors)} violation(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

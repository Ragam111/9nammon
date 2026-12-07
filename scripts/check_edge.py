#!/usr/bin/env python3
"""Check the live lcacode.com edge against deploy/cloudflare/ZERO_TRUST.md.

    python3 scripts/check_edge.py                 # lcacode.com / core.lcacode.com
    python3 scripts/check_edge.py --site example.com --core core.example.com
    python3 scripts/check_edge.py --only hub      # just the Plesk site (used after a deploy)

Read-only: it sends no key, no cookie and no login, only plain GET and OPTIONS requests,
and never follows redirects. Each line says ok, FAIL or skip; the exit status is 1 if any
check failed. A backend that is switched off is fine: the gateway checks then accept the
tunnel's 502/503/530 and say so.
"""

from __future__ import annotations

import argparse
import http.client
import socket
import ssl
import sys
from dataclasses import dataclass
from typing import Callable

TIMEOUT_S = 10
BACKEND_DOWN = {502, 503, 504, 530}


@dataclass
class Reply:
    status: int | None  # None: no answer (DNS failure, refused, timeout)
    headers: dict[str, str]
    body: bytes
    error: str = ""


def fetch(host: str, path: str, method: str = "GET", headers: dict[str, str] | None = None) -> Reply:
    conn = http.client.HTTPSConnection(host, timeout=TIMEOUT_S, context=ssl.create_default_context())
    try:
        conn.request(method, path, headers={"User-Agent": "lca-check-edge/1", **(headers or {})})
        res = conn.getresponse()
        body = res.read(64 * 1024)
        return Reply(res.status, {k.lower(): v for k, v in res.getheaders()}, body)
    except (OSError, socket.gaierror, http.client.HTTPException, ssl.SSLError) as exc:
        return Reply(None, {}, b"", type(exc).__name__)
    finally:
        conn.close()


@dataclass
class Check:
    name: str
    host: str
    path: str
    judge: Callable[[Reply], tuple[str, str]]  # -> (ok | FAIL | skip, detail)
    method: str = "GET"
    headers: dict[str, str] | None = None


def _status(r: Reply) -> str:
    return str(r.status) if r.status is not None else f"no answer ({r.error})"


def hub_page(r: Reply):
    if r.status == 200 and b'<div id="root">' in r.body and b"/assets/" in r.body:
        return "ok", "200, hub index.html"
    if r.status == 200:
        return "FAIL", "200 but not the hub's index.html (old site still uploaded?)"
    return "FAIL", _status(r)


def redirect_to(fragment: str):
    def judge(r: Reply):
        loc = r.headers.get("location", "")
        if r.status in (301, 302, 307, 308) and loc.endswith(fragment):
            return "ok", f"{r.status} -> {loc}"
        if r.status == 404:
            return "FAIL", "404: the .htaccess redirect rules are missing or mod_rewrite is off"
        return "FAIL", f"{_status(r)} {loc}".strip()
    return judge


def hidden(r: Reply):
    if r.status in (403, 404):
        return "ok", str(r.status)
    return "FAIL", f"{_status(r)}: this file is reachable"


def gateway_needs_key(r: Reply):
    if r.status == 401:
        return "ok", "401, the gateway wants a key"
    if r.status in BACKEND_DOWN:
        return "ok", f"{r.status}, backend off (the hub shows 'Gateway offline')"
    if r.status in (302, 403) and "cloudflareaccess.com" in r.headers.get("location", ""):
        return "FAIL", "Access login in front of /api/whoami: add the Bypass application (6.1)"
    return "FAIL", _status(r)


def dev_login_public(r: Reply):
    if r.status == 401:
        return "ok", "401, the gateway wants a hardware-key session"
    if r.status in BACKEND_DOWN:
        return "ok", f"{r.status}, backend off (the developer page shows 'offline')"
    if r.status in (302, 403) and "cloudflareaccess.com" in r.headers.get("location", ""):
        return "FAIL", "Access login in front of /api/dev/*: add it to the Bypass application (6.1)"
    return "FAIL", _status(r)


def public_health(r: Reply):
    if r.status in (200, 503) and r.body.lstrip().startswith(b"{"):
        return "ok", f"{r.status}, the hub can show node status"
    if r.status in BACKEND_DOWN:
        return "ok", f"{r.status}, backend off (the hub shows 'offline')"
    if r.status in (302, 403) and "cloudflareaccess.com" in r.headers.get("location", ""):
        return "FAIL", "Access login in front of /api/health: add it to the Bypass application (6.1)"
    return "FAIL", _status(r)


def account_config_public(r: Reply):
    if r.status == 200 and b'"google"' in r.body:
        on = b"true" in r.body
        return "ok", "200, Google sign-in " + ("on" if on else "off (GOOGLE_* not set in deploy/core/.env)")
    if r.status in BACKEND_DOWN:
        return "ok", f"{r.status}, backend off"
    if r.status in (302, 403) and "cloudflareaccess.com" in r.headers.get("location", ""):
        return "FAIL", "Access login in front of /api/account/*: add it to the Bypass application (6.1)"
    return "FAIL", _status(r)


def google_start_public(r: Reply):
    loc = r.headers.get("location", "")
    if r.status == 302 and loc.startswith("https://accounts.google.com/"):
        return "ok", "302 to Google"
    if r.status == 302 and "#/signin?" in loc:
        return "ok", "302 back to the hub: Google sign-in is off"
    if r.status in BACKEND_DOWN:
        return "ok", f"{r.status}, backend off"
    if "cloudflareaccess.com" in loc:
        return "FAIL", "Access login in front of /auth/google/*: add it to the Bypass application (6.1)"
    return "FAIL", _status(r)


def preflight_allowed(origin: str):
    def judge(r: Reply):
        if r.status in BACKEND_DOWN:
            return "skip", f"{r.status}, backend off"
        allowed = r.headers.get("access-control-allow-origin", "")
        if r.status in (200, 204) and allowed == origin:
            return "ok", f"{r.status}, {origin} allowed"
        if "cloudflareaccess.com" in r.headers.get("location", ""):
            return "FAIL", "Access intercepts preflight: turn on 'Bypass OPTIONS requests to origin'"
        return "FAIL", f"{_status(r)}, allow-origin={allowed or 'none'}"
    return judge


def preflight_refused(r: Reply):
    allowed = r.headers.get("access-control-allow-origin", "")
    if allowed in ("*", "https://evil.example"):
        return "FAIL", f"another site is allowed (allow-origin={allowed})"
    if r.status == 403:
        return "ok", "403"
    if r.status in BACKEND_DOWN:
        return "ok", f"{r.status}, backend off (no CORS grant)"
    return "ok", f"{_status(r)}, no CORS grant"


def behind_access(r: Reply):
    loc = r.headers.get("location", "")
    if r.status in (302, 303) and "cloudflareaccess.com" in loc:
        return "ok", "Access login"
    if r.status == 403:
        return "ok", "403"
    if r.status in BACKEND_DOWN:
        return "FAIL", f"{r.status}: reached the tunnel without Access; add the admin application (6.2)"
    return "FAIL", f"{_status(r)}: not behind Access"


def waf_blocked(r: Reply):
    if r.status == 403:
        return "ok", "403"
    return "FAIL", f"{_status(r)}: add WAF rule 4.1"


def retired(r: Reply):
    if r.status is None or r.status == 404:
        return "ok", _status(r)
    return "FAIL", f"{_status(r)}: still published"


def checks(site: str, core: str) -> list[Check]:
    hub_origin = f"https://{site}"
    cors = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"}
    parent = core.split(".", 1)[1] if "." in core else site
    return [
        Check("hub home page", site, "/", hub_page),
        Check("hub /download redirect", site, "/download", redirect_to("/#/download")),
        Check("hub /access redirect", site, "/access", redirect_to("/#/access")),
        Check("hub hides .htaccess", site, "/.htaccess", hidden),
        Check("hub hides .env", site, "/.env", hidden),
        Check("core /api/whoami without a key", core, "/api/whoami", gateway_needs_key),
        Check("core /api/health is public", core, "/api/health", public_health),
        Check("core /api/dev/me without a session", core, "/api/dev/me", dev_login_public),
        Check("core /api/account/config is public", core, "/api/account/config", account_config_public),
        Check("core /auth/google/start is public", core, "/auth/google/start", google_start_public),
        Check("core preflight from the hub", core, "/api/chat", preflight_allowed(hub_origin), "OPTIONS",
              {"Origin": hub_origin, **cors}),
        Check("core preflight from another site", core, "/api/chat", preflight_refused, "OPTIONS",
              {"Origin": "https://evil.example", **cors}),
        Check("core admin behind Access", core, "/", behind_access),
        Check("core WAF blocks /.env", core, "/.env", waf_blocked),
        Check("chat. retired", f"chat.{parent}", "/", retired),
        Check("node. retired", f"node.{parent}", "/", retired),
    ]


def run(items: list[Check], fetcher=fetch, out=print) -> int:
    failed = 0
    for c in items:
        reply = fetcher(c.host, c.path, c.method, c.headers)
        if reply.status is None and c.judge is not retired:
            # Nothing answered: say so, rather than let a judge guess what it means.
            verdict, detail = "FAIL", f"no answer ({reply.error}): DNS, network or TLS problem"
        else:
            verdict, detail = c.judge(reply)
        failed += verdict == "FAIL"
        out(f"{verdict:<4}  {c.name:<34} https://{c.host}{c.path}  {detail}")
    out(f"\n{len(items) - failed}/{len(items)} passed" if failed else f"\nall {len(items)} checks passed")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--site", default="lcacode.com")
    ap.add_argument("--core", default="core.lcacode.com")
    ap.add_argument("--only", choices=("all", "hub", "core"), default="all",
                    help="hub: only the static site; core: only core. and the retired hosts")
    args = ap.parse_args(argv)
    return run(select(checks(args.site, args.core), args.only, args.site))


def select(items: list[Check], only: str, site: str) -> list[Check]:
    if only == "hub":
        return [c for c in items if c.host == site]
    if only == "core":
        return [c for c in items if c.host != site]
    return items


if __name__ == "__main__":
    sys.exit(main())

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import check_edge as ce  # noqa: E402

HUB = b'<!doctype html><script src="/assets/index-x.js"></script><div id="root"></div>'
ACCESS = {"location": "https://lca.cloudflareaccess.com/cdn-cgi/access/login/core.lcacode.com"}


def R(status, headers=None, body=b""):
    return ce.Reply(status, headers or {}, body)


def healthy(host, path, method="GET", headers=None):
    """An edge set up exactly as ZERO_TRUST.md says, backend on."""
    if host in ("chat.lcacode.com", "node.lcacode.com"):
        return ce.Reply(None, {}, b"", "gaierror")
    if host == "lcacode.com":
        if path == "/":
            return R(200, body=HUB)
        if path in ("/download", "/access"):
            return R(302, {"location": f"https://lcacode.com/#{path}"})
        return R(403)
    if path == "/.env":
        return R(403)
    if path == "/":
        return R(302, ACCESS)
    if path == "/api/health":
        return R(200, body=b'{"status": "ok"}')
    if path == "/api/account/config":
        return R(200, body=b'{"google": true}')
    if path == "/auth/google/start":
        return R(302, {"location": "https://accounts.google.com/o/oauth2/v2/auth?client_id=x"})
    if method == "OPTIONS":
        origin = headers["Origin"]
        if origin == "https://lcacode.com":
            return R(204, {"access-control-allow-origin": origin})
        return R(403)
    return R(401)


class EdgeCheckTests(unittest.TestCase):
    def verdicts(self, fetcher):
        lines: list[str] = []
        code = ce.run(ce.checks("lcacode.com", "core.lcacode.com"), fetcher, lines.append)
        return code, lines

    def test_correct_setup_passes(self):
        code, lines = self.verdicts(healthy)
        self.assertEqual(code, 0, "\n".join(lines))
        self.assertTrue(lines[-1].endswith("checks passed"))

    def test_backend_off_still_passes(self):
        def down(host, path, method="GET", headers=None):
            if host == "core.lcacode.com" and path not in ("/", "/.env"):
                return R(530)
            return healthy(host, path, method, headers)

        code, lines = self.verdicts(down)
        self.assertEqual(code, 0, "\n".join(lines))
        self.assertTrue(any(line.startswith("skip") for line in lines))

    def test_old_site_and_missing_redirects_fail(self):
        def old(host, path, method="GET", headers=None):
            if host == "lcacode.com" and path == "/":
                return R(200, body=b"<html>old pricing page</html>")
            if host == "lcacode.com" and path in ("/download", "/access"):
                return R(404)
            return healthy(host, path, method, headers)

        code, lines = self.verdicts(old)
        self.assertEqual(code, 1)
        self.assertEqual(sum(line.startswith("FAIL") for line in lines), 3)

    def test_access_in_front_of_workspace_api_fails(self):
        def blocked(host, path, method="GET", headers=None):
            if host == "core.lcacode.com" and path.startswith("/api/"):
                return R(302, ACCESS)
            return healthy(host, path, method, headers)

        _, lines = self.verdicts(blocked)
        joined = "\n".join(lines)
        self.assertIn("Bypass application", joined)
        self.assertIn("Bypass OPTIONS", joined)

    def test_access_in_front_of_public_health_fails(self):
        def gated(host, path, method="GET", headers=None):
            if host == "core.lcacode.com" and path == "/api/health":
                return R(302, ACCESS)
            return healthy(host, path, method, headers)

        code, lines = self.verdicts(gated)
        self.assertEqual(code, 1)
        self.assertTrue(any("/api/health" in line and "6.1" in line for line in lines))

    def test_open_admin_and_wildcard_cors_fail(self):
        def open_(host, path, method="GET", headers=None):
            if host == "core.lcacode.com" and path == "/":
                return R(200, body=b"<h1>dash</h1>")
            if host == "core.lcacode.com" and method == "OPTIONS":
                return R(204, {"access-control-allow-origin": "*"})
            return healthy(host, path, method, headers)

        _, lines = self.verdicts(open_)
        fails = [line for line in lines if line.startswith("FAIL")]
        self.assertTrue(any("not behind Access" in f for f in fails))
        self.assertTrue(any("another site is allowed" in f for f in fails))

    def test_exposed_files_and_live_retired_hosts_fail(self):
        def leaky(host, path, method="GET", headers=None):
            if host == "lcacode.com" and path in ("/.htaccess", "/.env"):
                return R(200, body=b"secret")
            if host == "node.lcacode.com":
                return R(401)
            return healthy(host, path, method, headers)

        _, lines = self.verdicts(leaky)
        self.assertEqual(sum(line.startswith("FAIL") for line in lines), 3)


    def test_no_answer_is_reported_as_such(self):
        def offline(host, path, method="GET", headers=None):
            return ce.Reply(None, {}, b"", "gaierror")

        code, lines = self.verdicts(offline)
        self.assertEqual(code, 1)
        self.assertFalse(any("reachable" in line for line in lines))
        self.assertTrue(all(line.startswith("ok") for line in lines if "retired" in line))

    def test_only_hub_and_only_core(self):
        items = ce.checks("lcacode.com", "core.lcacode.com")
        hub = ce.select(items, "hub", "lcacode.com")
        core = ce.select(items, "core", "lcacode.com")
        self.assertTrue(hub and all(c.host == "lcacode.com" for c in hub))
        self.assertTrue(core and not any(c.host == "lcacode.com" for c in core))
        self.assertEqual(len(hub) + len(core), len(items))
        self.assertEqual(ce.select(items, "all", "lcacode.com"), items)


if __name__ == "__main__":
    unittest.main()


class AccountEdgeTests(unittest.TestCase):
    def test_google_sign_in_routes_must_bypass_access(self):
        self.assertEqual(ce.account_config_public(R(200, body=b'{"google": false}'))[0], "ok")
        self.assertEqual(ce.account_config_public(R(302, ACCESS))[0], "FAIL")
        self.assertEqual(ce.google_start_public(R(302, {"location": "https://lcacode.com/#/signin?error=x"}))[0], "ok")
        self.assertEqual(ce.google_start_public(R(302, ACCESS))[0], "FAIL")
        self.assertEqual(ce.google_start_public(R(530))[0], "ok")

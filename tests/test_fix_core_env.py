"""scripts/fix_core_env.py: repairs deploy/core/.env and never prints a secret."""
import base64
import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import fix_core_env as fce  # noqa: E402

TOKEN = base64.b64encode(json.dumps({"a": "acct123", "t": "1111-2222", "s": "c2VjcmV0c2VjcmV0"}).encode()).decode()


class Repair(unittest.TestCase):
    def test_token_pasted_badly_is_cleaned(self):
        for pasted in (f"<{TOKEN}>", f'"{TOKEN}"', f"  {TOKEN}  ", f"{TOKEN}\r",
                       f"docker run cloudflare/cloudflared:latest tunnel --no-autoupdate run --token {TOKEN}",
                       f"sudo cloudflared service install {TOKEN}"):
            text, notes = fce.repair(f"TUNNEL_TOKEN={pasted}\nLCA_ISSUANCE_SECRET={'a' * 64}\n")
            self.assertEqual(fce.values(text)["TUNNEL_TOKEN"], TOKEN, pasted[:20])
            self.assertTrue(notes, pasted[:20])

    def test_crlf_bom_and_duplicates(self):
        text, notes = fce.repair(f"﻿TUNNEL_TOKEN=old\r\nLCA_UID=1000\r\nTUNNEL_TOKEN={TOKEN}\r\n")
        self.assertNotIn("\r", text)
        self.assertFalse(text.startswith("﻿"))
        self.assertEqual(text.count("TUNNEL_TOKEN="), 1)
        self.assertEqual(fce.values(text)["TUNNEL_TOKEN"], TOKEN)
        self.assertTrue(any("duplicate" in n for n in notes))

    def test_issuance_secret_generated_only_when_weak(self):
        for weak in ("", "changeme", "short"):
            text, _ = fce.repair(f"TUNNEL_TOKEN={TOKEN}\nLCA_ISSUANCE_SECRET={weak}\n")
            new = fce.values(text)["LCA_ISSUANCE_SECRET"]
            self.assertEqual(len(new), 64)
            int(new, 16)
        good = "b" * 40
        text, notes = fce.repair(f"TUNNEL_TOKEN={TOKEN}\nLCA_ISSUANCE_SECRET={good}\n")
        self.assertEqual(fce.values(text)["LCA_ISSUANCE_SECRET"], good)
        self.assertEqual(notes, [])
        text, _ = fce.repair(f"TUNNEL_TOKEN={TOKEN}\n")
        self.assertEqual(len(fce.values(text)["LCA_ISSUANCE_SECRET"]), 64)

    def test_comments_kept(self):
        text, _ = fce.repair(f"# hello\nTUNNEL_TOKEN={TOKEN}\n\n# COMPOSE_PROFILES=ollama\nLCA_ISSUANCE_SECRET={'c' * 64}\n")
        self.assertIn("# hello\n", text)
        self.assertIn("# COMPOSE_PROFILES=ollama\n", text)

    def test_token_info(self):
        info = fce.token_info(TOKEN)
        self.assertTrue(info["decodes"] and info["starts_eyJ"])
        self.assertEqual(info["tunnel_id"], "1111-2222")
        self.assertFalse(fce.token_info("eyJnot-a-token")["decodes"])
        self.assertFalse(fce.token_info("")["decodes"])


class Cli(unittest.TestCase):
    def run_cli(self, env_text, *args):
        d = Path(tempfile.mkdtemp())
        env = d / ".env"
        env.write_text(env_text)
        (d / "data").mkdir()
        st = os.stat(d / "data")
        env_text_full = env_text + f"LCA_DATA_DIR={d / 'data'}\nLCA_UID={st.st_uid}\nLCA_GID={st.st_gid}\n"
        env.write_text(env_text_full)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fce.main(["--env", str(env), *args])
        return code, out.getvalue(), env

    def test_report_never_prints_secrets(self):
        secret = "d" * 64
        code, out, _ = self.run_cli(f"TUNNEL_TOKEN=<{TOKEN}>\r\nLCA_ISSUANCE_SECRET={secret}\r\n")
        self.assertEqual(code, 1)  # needs --fix
        self.assertNotIn(TOKEN, out)
        self.assertNotIn(secret, out)
        self.assertNotIn("c2VjcmV0", out)
        self.assertIn("tunnel_id=1111-2222", out)

    def test_fix_writes_600_and_backup(self):
        code, out, env = self.run_cli(f"TUNNEL_TOKEN=<{TOKEN}>\r\nLCA_ISSUANCE_SECRET=\r\n", "--fix")
        self.assertEqual(code, 0, out)
        self.assertEqual(fce.values(env.read_text())["TUNNEL_TOKEN"], TOKEN)
        if os.name != "nt":  # POSIX file mode; Windows has no 0600 (the rest still runs there)
            self.assertEqual(stat.S_IMODE(os.stat(env).st_mode), 0o600)
        self.assertTrue(env.with_name(".env.bak").exists())
        new_secret = fce.values(env.read_text())["LCA_ISSUANCE_SECRET"]
        self.assertNotIn(new_secret, out)
        # idempotent: a second run changes nothing
        code, out, _ = 0, "", None
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = fce.main(["--env", str(env), "--fix"])
        self.assertEqual(code, 0)
        self.assertNotIn("fixed:", buf.getvalue())

    def test_bad_token_is_a_todo(self):
        code, out, _ = self.run_cli(f"TUNNEL_TOKEN=paste-here\nLCA_ISSUANCE_SECRET={'e' * 64}\n")
        self.assertEqual(code, 1)
        self.assertIn("not a valid tunnel token", out)


if __name__ == "__main__":
    unittest.main()

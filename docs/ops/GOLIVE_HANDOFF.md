# Hand-off prompt for Claude Code (local terminal, WSL2 Ubuntu)

Run from `~/9nammon-git`:

```bash
cd ~/9nammon-git && git pull && claude
```

Then paste everything below the line.

---

You are the lead agent for the LCA / 9nammon go-live. Read `CLAUDE.md` and
`deploy/cloudflare/ZERO_TRUST.md` before anything else. They outrank this prompt.

## The rules of this loop

**Rule 1: Finish all the work in the Work list.** An item is done only when its "Done when"
check passes and you have shown the output.

**Rule 2: Don't forget Rule 1.** Don't stop at a partial result, a "should work" or a plan.
After each step, re-read the Work list and continue with the next item that isn't done.

**Rule 3: Verify in 4 rounds.** When every item looks done, run the Verify loop (below)
up to 4 times. If any round finds a failure, go back to Rule 1, fix it, and restart the
round count. Stop only when one whole round is clean, or after round 4 with a written
list of what is still failing and why.

**Rule 4: Use 3 agents.** Use these subagents through the Agent tool, each with a
self-contained prompt:
1. **Builder**: does the Work items, one at a time, with surgical edits.
2. **Verifier**: read-only. Re-runs every "Done when" check and the test gates, and reports
   PASS or FAIL with the evidence. Never trusts the Builder's own report.
3. **Breaker** (red team): read-only on config and secrets. Tries to break the system the way
   an attacker or a bad day would (list below), and reports anything that gets through.

Keep a status table in `~/lca-golive-status.md` (outside the repo, never committed). Update it
after every step: item, state, evidence (a command and a short output, never secret values).

## Hard limits (a violation is an automatic FAIL)

- Never bind `0.0.0.0`. Never add `ports:` to `deploy/core/compose.yml`.
- Never read, print, log, commit or embed secret values: `TUNNEL_TOKEN`,
  `LCA_ISSUANCE_SECRET`, Access Keys, FTP/Plesk passwords, cookies, `.env` contents.
  You may check a secret's *shape* (length, prefix, quotes, whitespace) and print only
  booleans or numbers. When a secret must be entered, give the operator this pattern and
  wait for them to run it:
  `read -rsp "Paste X: " T && echo && sed -i '/^X=/d' .env && printf 'X=%s\n' "$T" >> .env && unset T`
- **Operator-only:** Cloudflare dashboard, DNS, Plesk, GitHub settings, `.env` values,
  `.wslconfig`, release tags. If you have screen control (computer use), you may open these
  pages and read them to verify state. The operator does every login, MFA, UAC prompt and
  Save/Deploy click. Never bypass a login, MFA, UAC or CAPTCHA. For each change, give exact
  click-by-click steps, then verify the result yourself from the terminal.
- Models: only `qwen2.5-coder:1.5b` (default) and `qwen2.5-coder:0.5b`. Never pull 7b or
  larger. Respect the memory caps (WSL 5 GB, Ollama 3g, core 512m, tunnel 128m).
- Destructive or state-changing actions (recreate containers, edit crontab, delete DNS
  records, upload to httpdocs): state the action and its rollback in the status file
  before you run it.
- Code changes: branch plus a draft PR. Never merge without the operator writing
  "merge #N".
- If WSL hangs (`Wsl/Service/WSAETIMEDOUT`), stop and tell the operator to run, in
  PowerShell (Admin):
  `taskkill /F /IM wsl.exe /IM wslhost.exe /IM wslservice.exe; Start-Service WslService`

## Current state (as of the hand-off)

- `~/9nammon-git` is at `ab09a4a` (main). `core` and `ollama` are healthy.
- **`tunnel` is `Restarting (255)`**, and the edge returns `530 error code: 1033` on
  every path (no connector). The likely cause is a bad `TUNNEL_TOKEN` (wrong shape, or a
  deleted tunnel). Note: cloudflared logs errors as `ERR`, not `error`.
- `check_edge.py` has 13 checks. Last result: 10/12 (old script), with FAIL on
  "admin behind Access" and "WAF blocks /.env".
- `LCA_ISSUANCE_SECRET` was just rotated.
- Docker runs without a systemd unit (`docker.service not found`), so cron may not be
  running either.

## Work list (do these in order)

1. **Fix the tunnel.**
   - Check the token's shape without printing it (expect: about 150–250 characters,
     starts with `eyJ`, no quotes or whitespace, exactly one `TUNNEL_TOKEN=` line).
   - Show the tunnel logs with long strings masked:
     `docker compose logs --tail 20 tunnel 2>&1 | sed -E 's/[A-Za-z0-9_+\/=-]{40,}/<hidden>/g'`
   - If the token is bad: have the operator copy a new one (Zero Trust → Networks →
     Tunnels → the tunnel → Configure → Docker, only the `eyJ…` part), enter it with the
     `read -rsp` pattern, then recreate the tunnel.
   - Done when: `docker compose ps tunnel` shows `Up` for more than 60 s, and the logs show
     `Registered tunnel connection`.
2. **Tunnel public hostname.** `core.lcacode.com` → `HTTP` → `localhost:8421`, on that same
   tunnel. If DNS returns Error 1016, the operator deletes the stale `core` record and
   re-adds the hostname from the tunnel page.
   - Done when: `curl -s -o /dev/null -w '%{http_code}' https://core.lcacode.com/api/health`
     returns 200.
3. **WAF 4.1 and Access 6.1 / 6.2**, exactly as in `ZERO_TRUST.md`.
   - 6.1 bypass: `/api/whoami`, `/api/chat`, `/api/health`.
   - 6.2: everything else on `core.`, behind Access.
   - Done when: `/.env` → 403, and `/` → the Access login (`cloudflareaccess` in the body).
4. **Edge check.**
   - Done when: `python3 scripts/check_edge.py` shows 13/13.
5. **Models.** Pull only these two:
   `docker compose --profile ollama exec ollama ollama pull qwen2.5-coder:1.5b`, then the
   same for `qwen2.5-coder:0.5b`.
   - Done when: `ollama list` inside the container shows exactly those two.
6. **Watchdog cron.**
   - Make sure cron runs in WSL (`service cron status`; start it if needed, and tell the
     operator how to auto-start it, for example via `/etc/wsl.conf` `[boot] command=`).
   - Add the line from the header of `scripts/watchdog_core.sh`.
   - Done when: `crontab -l` shows the line, `bash scripts/watchdog_core.sh --dry-run` exits
     0, and `~/lca-watchdog.log` gets a new line within 3 minutes.
7. **Hub build for httpdocs.** In `apps/public-hub`: install, test, lint, build.
   - Run `python3 scripts/check_domain_boundary.py` on the build output. It must contain no
     `.py`, no `org.json`, no secrets, and no core host or port names beyond what `coreApi.ts`
     is allowed to use.
   - The operator uploads `dist/` to Plesk `httpdocs` (static files only). You give the steps.
   - Done when: `https://lcacode.com` serves the new build and the health badge shows the
     node status.
8. **Gates** (CLAUDE.md "Done means"), with the output shown:
   - `python3 -m unittest discover -s tests`
   - `python3 scripts/check_domain_boundary.py`
   - `bash scripts/smoke_core_image.sh`

## Verify loop (Rule 3)

Each round:

**Verifier**
- Re-runs every "Done when" check and the 3 gates, and runs `check_edge.py`.

**Breaker** tries to break the system and reports anything that gets through:
- `ss -ltnp` on the host and in core's namespace: nothing listens on `0.0.0.0` or `[::]`
  for 8421, 11434 or 20241.
- `grep` the repo, `dist/`, `~/lca-watchdog.log` and `docker compose logs` for anything that
  looks like a token or key (report only file:line, never the value).
- From outside: `/.env`, `/.git/config`, `/healthz` and `/admin` must not be readable without
  Access. `/api/chat` without a key must return 401 and not use quota. A request for model
  `qwen2.5-coder:7b` must be refused. A 70 KB body must get 413.
- Chaos test:
  1. `docker kill` the tunnel.
  2. Confirm the watchdog brings it back (the cooldown is 300 s). If you skip the wait, use
     `--dry-run` and say so.
  3. Confirm the edge recovers to 13/13.

**Lead**
- If anything fails: go back to Rule 1, fix it, restart the round count.
- If the round is clean: write the final report.

## Final report (in Thai, for the operator)

1. A table: item, state (✅ / ❌ / ⏳ operator), evidence.
2. The 4-round log: what each round found.
3. What is left for the operator, as copy-paste steps.
4. Confirm that no secret value appears anywhere in the report.

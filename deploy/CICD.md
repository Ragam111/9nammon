# CI/CD (Layer 3)

```
push / PR ──> CI (ci.yml)                          every branch
               ├─ Test & Lint, domain boundary, unit tests
               ├─ Backend-frontend, Domain A public hub
               └─ Domain B core image: build + smoke test (loopback only, keys, CORS)

merge to main ──> Deploy public hub (deploy-hub.yml)
               ├─ build: hub zip as a run artifact (always)
               └─ deploy: FTPS mirror to Plesk httpdocs   (opt-in, waits for your approval)
                    └─ check_edge.py --only hub against the live site

tag vX.Y.Z ──> Build desktop apps (build-exe.yml) ──> GitHub Release

home PC ──> bash scripts/deploy_core.sh   (pull-based: GitHub never reaches into the PC)
               fast-forward ─> build ─> smoke test ─> restart ─> healthcheck ─> roll back if bad
```

Nothing deploys without a person: the hub waits for an approval on the `production`
environment, the core pod waits for you to run the script (it asks before it changes
anything), and releases wait for you to push a tag.

## Domain A: the hub on Plesk

Without setup, every hub change on `main` still builds `lcacode-public-hub-v<VERSION>.zip`
and attaches it to the run (Actions > Deploy public hub > the run > Artifacts). Download it
and upload it in Plesk by hand, as before.

To let the workflow publish it after you approve:

1. Plesk > Websites & Domains > lcacode.com > **FTP Access**: note the FTP user (or add one
   whose home is the domain folder). Plesk serves FTP over TLS (FTPS) on port 21.
2. GitHub > Settings > **Environments** > New environment `production`:
   - **Required reviewers**: yourself. Every deploy now waits for your click.
   - **Deployment branches**: Selected branches > `main`.
   - Environment secrets: `PLESK_FTP_HOST` (the Plesk server name, as on its certificate),
     `PLESK_FTP_USER`, `PLESK_FTP_PASSWORD`.
3. Settings > Secrets and variables > Actions > **Variables**: `HUB_DEPLOY` = `ftps`.
   Optional `PLESK_FTP_DIR` if the web root is not `httpdocs` under the FTP home; it must
   end in `httpdocs`, because the mirror deletes files that are not in the build.

The mirror uploads new `assets/` first, then `index.html` and `.htaccess`, then deletes old
files. It never touches `.well-known/` (Let's Encrypt) or anything outside the web root.
If the FTP certificate does not match `PLESK_FTP_HOST`, the deploy stops instead of
sending the password unencrypted; use the host name the certificate is for.

Roll back: Actions > Deploy public hub > an older successful run > **Re-run all jobs**.

## Domain B: the core pod on the home PC

After CI is green on `main`:

```bash
bash scripts/deploy_core.sh
```

It shows the commits it will deploy and asks first. It builds the image and runs
`scripts/smoke_core_image.sh` on it before the running pod is touched. Then it restarts
the pod and waits for the healthcheck. If the new gateway is unhealthy, it puts the
previous image (`lca-core:previous`) back. Ollama is included when `deploy/core/.env` has
`COMPOSE_PROFILES=ollama`. Then check the edge with `python3 scripts/check_edge.py --only core`.

### Self-healing (watchdog)

The core healthcheck calls `GET /healthz`. It answers 503 when the key store
(`data/lca.db`) cannot be read, or when a chat has held the model slot for more than
150 s. It also reports whether Ollama is reachable and whether the tunnel is connected,
but those two never make core unhealthy. Docker only *marks* a container unhealthy; it
does not restart it. `scripts/watchdog_core.sh` closes that gap:

- core unhealthy or stopped: restart core, then recreate `tunnel` (and `ollama`), which
  lose their network when core restarts;
- core healthy but the tunnel not ready: recreate `tunnel`;
- at most one repair every 5 minutes (`LCA_WATCHDOG_COOLDOWN_S`); `--dry-run` only prints.

Run it every 2 minutes from cron inside WSL (`crontab -e`; with systemd off, start cron
with `sudo service cron start`):

```bash
*/2 * * * * cd ~/9nammon-git && bash scripts/watchdog_core.sh >> ~/lca-watchdog.log 2>&1
```

Chat limits that keep one answer inside Cloudflare's 100 s window: answers stop at 600
tokens, every tier uses `num_ctx` 8192, only `qwen2.5-coder:1.5b` (default) and
`qwen2.5-coder:0.5b` are accepted, and the model call times out at 95 s
(`LCA_OLLAMA_TIMEOUT_S`). Quota is reserved first and refunded when no answer is delivered.

### Weekly quota rollover (Wednesday 15:00 Asia/Bangkok)

Quota is the Hybrid Dual-Window Quota (`docs/USAGE_BILLING.md`). Windows reset by the
clock, so nothing breaks if this job is missed; it records last week's per-key totals in
`quota_weeks` and cleans up. Add it next to the watchdog in `crontab -e`. If `date` in WSL
prints `+07`:

```bash
5 15 * * 3 cd ~/9nammon-git && python3 scripts/quota_rollover.py >> ~/lca-quota.log 2>&1
```

If WSL runs on UTC, use `5 8 * * 3` (08:05 UTC = 15:05 Bangkok). It reads
`deploy/core/data` by default; pass `--data-dir` when `LCA_DATA_DIR` points elsewhere.

## Desktop releases

Unchanged: wait until the release commit is on `main`, check `git log --oneline -1`, then
push a new tag `vX.Y.Z` from your PC. The workflow stamps that version into the apps.

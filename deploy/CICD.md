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

## Desktop releases

Unchanged: wait until the release commit is on `main`, check `git log --oneline -1`, then
push a new tag `vX.Y.Z` from your PC. The workflow stamps that version into the apps.

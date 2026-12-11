# Deploy templates

Templates only. Nothing here deploys itself, and nothing here holds a secret.

| Path | Domain | What it is |
|---|---|---|
| `../apps/public-hub/Dockerfile` + `nginx.conf` | A | Static public hub on unprivileged nginx, port 8080. No proxy to anything. |
| `gateway/app_server.example.py` | B | The PC gateway on `127.0.0.1:8421` with the Access Key barrier. Copy to `app_server.py` at the project root. |
| `cloudflared/config.example.yml` | B | Tunnel: `core.lcacode.com` → the gated gateway on `127.0.0.1:8421`. Nothing else; the hub is on Plesk, not in the tunnel. |
| `cloudflare/ZERO_TRUST.md` | A + B | Cloudflare dashboard setup: DNS, tunnel hostname, TLS, WAF, rate limit, Access. Check the result with `python3 scripts/check_edge.py`. |
| `core/` (`compose.yml`, `Dockerfile`) | B | Layer 2: the gateway, the tunnel and (optionally) Ollama as one loopback-only container pod. No published ports. |
| `CICD.md` | A + B | Layer 3: what CI checks, the approved FTPS deploy of the hub to Plesk, and `scripts/deploy_core.sh` for the pod. |

## Update this folder in place

`scripts/update_checkout.py` updates an existing checkout (e.g. `E:\9nammon-git`) over its old files. It needs only git and Python, installs nothing and needs no admin rights. It rehearses first: the new version is checked out into a temporary folder and the checks run there (domain boundary, secret scan, Python unit tests). Your folder changes only with `--apply` and only after the rehearsal passed.

1. Rehearse (changes nothing; lists the new commits and files):

   ```bash
   python scripts/update_checkout.py
   ```

2. Update this folder:

   ```bash
   python scripts/update_checkout.py --apply
   ```

3. Undo the last update:

   ```bash
   python scripts/update_checkout.py --rollback
   ```

| Situation | Result |
|---|---|
| A tracked file has uncommitted changes | Refused before anything runs; the files are listed. Commit or `git stash` them. |
| An untracked file is where the update adds a file | Moved to `backups/update-<time>/`, not deleted |
| `.env`, `data/` and other untracked files | Left as they are |
| The rehearsal fails | Exit 1; this folder is not touched |
| The quick checks fail after the update | Goes back to the old commit, exit 1 |
| Local commits that are not on origin | Refused (not a fast-forward) |
| The full unit tests are too slow or not for this machine | `--skip-tests` rehearses with the quick checks only |

The pod is updated separately with `bash scripts/deploy_core.sh`, which also builds and smoke-tests the image.

## Local backend bundle (`backend.zip`)

`scripts/build_backend_bundle.py` packs the core pod (`deploy/core`, `deploy/gateway`, what the
core Dockerfile copies), the operator scripts and Agent HQ (`tools/agent-dashboard`) into one zip
for copying onto the operator's PC. Local only: it is not built by CI or attached to releases.

```bash
python3 scripts/build_backend_bundle.py --dry-run     # file list, sizes, skipped files; writes nothing
python3 scripts/build_backend_bundle.py               # dist/backend-<shortsha>.zip + its sha256
python3 scripts/build_backend_bundle.py verify dist/backend-<shortsha>.zip
```

- Only `git ls-files` are candidates; uncommitted edits to bundled files are refused unless `--allow-dirty`.
- `.env` (not `.env.example`), `*.db`, `*.sqlite*`, keys, `org.json`, `data/`, `state/`, logs, `.wslconfig`
  and backups are always skipped and listed. `apps/` (Domain A) and `tests/` are not included.
- The files go through `scripts/scan_secrets.py` first; any finding stops the build (file:line and rule only).
- The zip holds `MANIFEST.json` (git sha, subject, sha256 and size per file) and `BUNDLE_README.md`
  (Thai + English install steps). The same commit gives the same zip sha256.
- `scripts/deploy_core.sh` needs a Git checkout; in an unzipped folder run its build, smoke-test and
  `docker compose up -d` steps by hand, as `BUNDLE_README.md` shows.

## Health check

`scripts/doctor.py` prints one checklist of this checkout and the core pod, with the next command for each problem. It is read-only (no restart, no pull, no file writes), needs only Python, and never prints a secret: `deploy/core/.env` is read only to see which names are set. Run it inside WSL for the Docker, Ollama and cron checks. On Windows without Docker (the native core from `deploy/windows/setup-native.ps1`) the pod, gateway and models rows become native checks: the `cloudflared` service and `127.0.0.1:20241/ready`, `127.0.0.1:8421/healthz`, and Ollama's `127.0.0.1:11434/api/tags`. Elsewhere without Docker those rows say `skip`.

```bash
python3 scripts/doctor.py            # checklist; exit 1 if any check says FAIL
python3 scripts/doctor.py --fetch    # also fetch origin/main to see if this folder is behind
python3 scripts/doctor.py --json     # one JSON object
```

| Result | Next command |
|---|---|
| `[WARN] git checkout: ... behind origin/main` | `python scripts/update_checkout.py --apply` |
| `[WARN] memory: ... WSL is not capped at 5 GB` | Copy `deploy\core\wslconfig.example` to `%UserProfile%\.wslconfig`, then `wsl --shutdown` |
| `[FAIL] docker: the Docker daemon does not answer` | Start Docker Desktop (or `sudo service docker start` in WSL) |
| `[FAIL] pod containers: ...` | `bash scripts/deploy_core.sh` (logs: `docker compose -f deploy/core/compose.yml logs --tail 50 core`) |
| `[FAIL] gateway /healthz: could not run the check inside the core container` | The gateway listens on 127.0.0.1:8421 inside `core` only, so doctor checks it with `docker compose exec -T core python ...`. `docker compose -f deploy/core/compose.yml ps core`, then `bash scripts/deploy_core.sh` |
| `[FAIL] gateway /healthz: HTTP 503` | `docker compose -f deploy/core/compose.yml logs --tail 50 core`, then `bash scripts/watchdog_core.sh` |
| `[WARN] ollama models: ... too big for this 8 GB host` | `docker compose -f deploy/core/compose.yml exec -T ollama ollama rm <model>` |
| `[FAIL] tunnel (cloudflared): ...` (native Windows) | `Start-Service cloudflared` in an admin PowerShell; if the service is missing, run `deploy\windows\setup-native.ps1` |
| `[WARN] tunnel (cloudflared): ... metrics ... do not answer` or `[FAIL] ... /ready answers HTTP 503` (native Windows) | `Restart-Service cloudflared` in an admin PowerShell |
| `[FAIL] gateway /healthz: nothing answers` or `HTTP 503` (native Windows) | `Start-ScheduledTask -TaskName "LCA Core"`; the log is `%USERPROFILE%\lca\core.log` |
| `[WARN] gateway /healthz: HTTP 200 status=degraded` (native Windows) | Start Ollama (Start menu, or `ollama serve`); the row names `model_backend` and `store` |
| `[FAIL] ollama models: ... no qwen2.5-coder:1.5b` (native Windows) | `ollama pull qwen2.5-coder:1.5b` |
| `[WARN] ollama models: ... too big for this 8 GB host` (native Windows) | `ollama rm <model>` |
| `[WARN] data/models.json: ... invalid` | `python3 scripts/model_refresh.py rollback --apply` |
| `[FAIL] deploy/core/.env: TUNNEL_TOKEN missing or empty` | Edit `deploy/core/.env`, then `python3 scripts/fix_core_env.py` |
| `[WARN] cron jobs: no cron line for ...` | `crontab -e` and add the line printed after `fix:` |
| `[WARN] core governor: ... not scheduled at boot and not running` | `crontab -e` and add the `@reboot` line printed after `fix:`, or register the Windows task (see "Start the governor at boot") |
| `[WARN] core governor: in cron but not running` | Start cron at WSL boot (`/etc/wsl.conf`, see "Start the governor at boot"), or register the Windows task |

## Public hub (Domain A)

```bash
docker build \
  --build-arg VITE_SUBSCRIPTION_API_URL=https://billing.example.com \
  --build-arg SUBSCRIPTION_API_ORIGIN=https://billing.example.com \
  -t lca-public-hub apps/public-hub
```

```bash
docker run -d --restart unless-stopped -p 127.0.0.1:8080:8080 lca-public-hub
```

Bind to `127.0.0.1`. This container is for local testing; the public hub is served from Plesk (next section).
"Open LCA" points at `https://core.lcacode.com` by default (`VITE_CORE_APP_URL`).

`SUBSCRIPTION_API_ORIGIN` goes into the page's CSP `connect-src`. Leave both args empty
and the access form shows "requests closed" and the CSP allows only `'self'`.

### Plesk / any static host (lcacode.com)

```bash
bash scripts/build_public_hub.sh
```

The script runs the boundary check, lint, tests and the build, then writes `dist/public_hub/`:
`index.html`, `assets/` and an `.htaccess` with the same security headers as `nginx.conf`.
Its CSP allows the gateway (`VITE_CORE_API_URL`, default `https://core.lcacode.com`) and
`https://api.github.com` (Download page). The script stops if a `.py`, `.json`, `.env` or
secret-looking file ends up in the folder.

Upload the **contents** of `dist/public_hub/`, including `.htaccess`, into `httpdocs`. Nothing
else from the repo goes there. Pages are hash routes (`/#/new`, `/#/access`, `/#/download`),
so Plesk needs no rewrite rules and the server never redirects.
In Plesk "nginx only" mode `.htaccess` is ignored: copy its headers into
Apache & nginx Settings > Additional nginx directives.

## Gateway (Domain B)

The tunnel publishes `core.lcacode.com` to port 8421, so the gateway there must check Access Keys first.

1. Stop the old gateway, then copy the reference gateway to the project root. Git ignores this copy.

   ```bash
   copy deploy\gateway\app_server.example.py app_server.py
   ```

2. Start it with the same project folder `server.py` uses, so it reads the same `org.json` keys:

   ```bash
   python app_server.py --project-dir .
   ```

3. Optional: set `GOOGLE_CLIENT_SECRET` in the environment to turn on Google sign-in. Google only accepts the allow-listed redirect URIs (`localhost:8421` / `127.0.0.1:8421`), so sign-in works locally, not through `core.lcacode.com`.

How it behaves:

| Request | Result |
|---|---|
| A browser with no key | Redirected to `/access`. The person pastes the key once. The key stays in server memory; the browser only gets a random `lca_sid` cookie. |
| A script sending `Authorization: Bearer lca_...` | Works without the `/access` page |
| `/api/*` with no key | `401` |
| A wrong or revoked key | `403`. Revocation takes effect on the next request. |
| A gateway restart | Sessions are lost, so people paste their key again |
| `POST /api/keys/issue` | For the subscription service only. Signed with `X-LCA-Signature` (HMAC of the body with `LCA_ISSUANCE_SECRET`). Returns `503` until that secret (32+ characters) is set. The issued key is never logged. |

| A long chat | The gateway fits it into `num_ctx` (8,192) itself (`app/chat_context.py`): the instructions and the newest message always stay, older turns go first, long older replies are shortened in the middle, a resend right after itself is dropped. The cut point is picked from message content, so it stays put for several turns and Ollama can reuse its cached prompt. The reply's `context` says how many messages were left out; the Workspace shows a note. Before this, Ollama cut the front (the instructions) and every sent token was still charged. |
| `GET /api/whoami`, `POST /api/chat` | The lcacode.com workspace. Bearer key only. Model parameters are checked against the key's tier, token quota per 5 hours and per week (resets Wednesday 15:00 Asia/Bangkok; a Google account has two buckets, Chat AI for web keys and API for terminal/agent keys, each shared by its keys), a token bucket per key (429 `rate_limited`), one generation at a time (`LCA_CHAT_CONCURRENCY`) shared round robin across keys, at most 32 handler threads (`LCA_MAX_WORKERS`). |
| A browser call from another site | Allowed only from `LCA_CORS_ORIGINS` (default `https://lcacode.com,https://www.lcacode.com`). Cross-site calls never use the `lca_sid` cookie, so the key has to be in the header. |

Ports `8420` (worker) and `11434` (Ollama) stay unpublished.

### Keep the i3 responsive: `scripts/core_governor.py`

On a 4-thread i3, Ollama alone can take 450% CPU. Docker then cannot even start core's
healthcheck (`timed out starting health check`), core turns `unhealthy`, and the tunnel never
starts. Run the governor beside the pod in a second WSL terminal:

```bash
python3 scripts/core_governor.py watch --dry-run   # see what it would do
python3 scripts/core_governor.py watch             # leave it running; Ctrl+C unpauses and exits
```

- **Caps.** It applies these limits with `docker update`, so they do not change `compose.yml` and they last until a container is recreated. The governor re-applies them when it sees a new container.

  | Container | CPU limit | Cores |
  |---|---|---|
  | Ollama | 1.5 CPUs | 2–3 |
  | core | 0.5 CPU | 1 |
  | tunnel | 0.25 CPU | 1 |

  Core 0 stays free for Windows, WSL and the Docker daemon.
- **Pausing.** Every 5 s it reads the 1-minute load average and the CPU busy share. It takes Ollama's own CPU (from `docker stats`) out of the busy share, so Ollama's own work never pauses Ollama. Only load from other programs does.
  - "Others busy" is how busy the CPU time that Ollama does not use is: (busy − Ollama) / (100 − the smaller of Ollama and its cap). With Ollama at its cap (1.5 of 4 CPUs), the other programs can still reach 100%. If Ollama runs over its cap (for example after a failed `docker update`), a little other work still reads as little. Less than one CPU of other work never counts as hot. On a host where the cap leaves less than two CPUs, the limit is half of what the cap leaves instead, so a large `--limit` or a 2-CPU host can still pause.
  - It runs `docker pause` on Ollama (the CPU stops; memory is kept) after 3 hot samples in a row. "Hot" means others busy is above 90%, or the load is above 4 while others busy is above 60%. Load alone does not count, because the load average cannot be split per container.
  - It unpauses when load drops below 2.4 and busy below 60%, or after 45 s at most. Either way, a 45 s cool-down follows before the next pause. 45 s stays well inside the gateway's 95 s model timeout.
  - It never pauses core or the tunnel, so `/healthz` keeps answering.
  - It never pauses Ollama in these cases:

    | When | Why |
    |---|---|
    | Docker health is `starting` or `unhealthy`, or the state cannot be read | Such a container is already short of CPU: during a model load, `ollama list` can run past its 10 s healthcheck timeout. While it is paused, `docker compose exec` fails with "container is paused". When the governor is unsure, it does not pause. |
    | It started less than 300 s ago (`--start-grace`) | Starting up and loading a model is Ollama's own load. |
    | An `ollama pull` or `ollama create` runs in it, or `docker top` fails | A frozen pull stalls the download. `docker top` works while the container is paused, so no `exec` is needed. The governor sees only the `ollama pull` / `ollama create` commands. It does not see a pull started through the API (`/api/pull`) or the automatic pull of `ollama run`. |
    | Someone else paused it | The governor leaves it alone and logs this once. It only unpauses what it paused itself. |

    The log says `not pausing lca-core-ollama-1: <reason>` once for each new reason. A container that was not safe to pause is checked again after 30 s, or sooner when its start grace runs out. The checks (`docker inspect`, `top`, `stats`) give up after 10 s.
  - It records what it paused in `${XDG_STATE_HOME:-~/.local/state}/lca/core-governor.paused`, next to the lock. If the governor is killed while Ollama is paused (SIGKILL, WSL shutdown), the next `watch` unpauses Ollama first, but only if Ollama is still paused, and logs `paused by an earlier watch`. A container that no longer exists is dropped from the record. If an unpause fails, or Docker does not answer, the governor tries again every sample until the unpause succeeds.
  - Limits on Docker Desktop + WSL2: the container cgroups are in Docker's own WSL distro, not in Ubuntu, so the governor uses `docker stats --no-stream` instead. Its CPU% is divided by the CPU count, which is the same in both distros because they share one WSL2 VM. `docker stats` samples about 1 s, and the busy share covers the whole 5 s, so the split is approximate. The governor calls `docker stats` only when the host is more than 60% busy. If `docker stats` fails, the governor assumes Ollama uses its full cap (1.5 CPUs), which leans toward not pausing.
- **Overrides.** Change the thresholds with `--high-load`, `--low-load`, `--high-busy`, `--low-busy`, `--sustain`, `--max-pause`, `--cooldown` and `--start-grace`. Change a cap with `--limit lca-core-ollama-1=1@3`. `reset` removes the caps.
- **Running one heavy command throttled.** For example:

  ```bash
  python3 scripts/core_governor.py run -- npm run build
  ```

  The command runs at nice 19 on cores 1–3 and is stopped (SIGSTOP) while the host is hot. This works only for processes on this machine. Work inside a container, such as `docker build` or `docker compose exec ollama ollama pull`, is guarded by `watch`. The governor refuses to pull any model other than `qwen2.5-coder:1.5b` or `0.5b`.
- **Effect on chat.** With Ollama capped at 1.5 CPUs, replies are a little slower. A pause slows a reply by 45 s at most. If you raise `--max-pause` above the gateway's model timeout (95 s), a long pause ends that chat with a normal error.

#### Start the governor at boot

Use one or both of the two ways below. Only one governor runs at a time: `watch` holds a lock
(`${XDG_STATE_HOME:-~/.local/state}/lca/core-governor.lock`, it holds the pid), so a second copy
prints `another watch is already running` and exits 0. A killed governor leaves no stale lock.
At boot Docker is often not up yet: `watch` waits (1 s, 2 s, 4 s ... then every 60 s) and caps
the containers when they appear. `--log FILE` keeps at most 1 MB in `FILE` plus one old
`FILE.1`.

WSL starts only when something starts it (a terminal, `wsl.exe`, or Docker Desktop's WSL
integration), and it stops a distro shortly after the last Windows-side `wsl.exe` closes, which
also ends processes cron started. The Windows task keeps its `wsl.exe` open, so it both starts
Ubuntu at log on and keeps it running. Cron alone covers the times you already have WSL open.

**A. WSL cron `@reboot`.**

1. In WSL, make cron start with the distro. Edit the file as root (`sudo nano /etc/wsl.conf`)
   and add this section (if there is already a `[boot]` section, add only the `command` line to it):

   ```ini
   [boot]
   command = service cron start
   ```

   If `[boot]` already has `systemd=true`, skip this step: systemd starts cron itself
   (check with `systemctl is-active cron`). The `[boot]` section needs the Microsoft Store
   version of WSL (Windows 10 too; `wsl --version` prints a version when you have it,
   `wsl --update` installs it). Then in PowerShell: `wsl --shutdown`, and open WSL again.
   Check: `service cron status` says cron is running. If cron is missing: `sudo apt install cron`.
2. `crontab -e` and add:

   ```bash
   @reboot cd ~/9nammon-git && python3 scripts/core_governor.py watch --log ~/lca-governor.log
   ```

   Cron's PATH is `/usr/bin:/bin`; `python3` and Docker Desktop's `docker` are in `/usr/bin`.
3. Check: `python3 scripts/doctor.py` shows `[OK  ] core governor`, and
   `tail ~/lca-governor.log` shows `watching: ...`.

**B. Windows Scheduled Task** (`deploy/windows/lca-governor-task.xml`). It runs at your log on
(after 1 minute), as you, only while you are logged on, without admin rights or a stored
password. It ignores a second start while running, has no time limit, and Task Scheduler
retries a failed start 3 times, 1 minute apart. In PowerShell, from the checkout:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File deploy\windows\install-governor-task.ps1 -Distro Ubuntu
```

```powershell
Start-ScheduledTask -TaskName "LCA Core Governor"
```

`-Distro` is the name `wsl.exe -l -v` lists (default `Ubuntu`). The task runs
`wsl.exe -d Ubuntu -- bash -lc "cd ~/9nammon-git && python3 scripts/core_governor.py watch --log ~/lca-governor.log"`;
a console window for it stays open while it runs (closing it stops the governor). Remove it:

```powershell
Unregister-ScheduledTask -TaskName "LCA Core Governor" -Confirm:$false
```

### Long jobs over large inputs: `scripts/lca_longrun.py`

The 1.5B model sees only a few thousand tokens at once. `lca_longrun.py` runs one task over a folder or corpus of any size. It cuts the input into chunks that fit `--num-ctx`, asks the model about each chunk, and then merges the answers level by level until one answer is left. Engine: `app/longrun.py`.

Run it in WSL. Ollama must answer on `127.0.0.1:11434`.

```bash
cd ~/9nammon-git
# 1. See the plan first: chunks, calls and a rough time. No model is called.
python3 scripts/lca_longrun.py run --input ~/proj --task "find bugs" --job-dir ~/lr/bugs --dry-run
# 2. Run it at low priority. Ctrl+C any time. Run the SAME command again to continue.
python3 scripts/lca_longrun.py run --input ~/proj --task "find bugs" --job-dir ~/lr/bugs --nice
# A resume can also change the settings that are not part of the job. On a resume, give
# only --job-dir and the settings to change: --timeout, --max-attempts, --ram-threshold,
# --max-down-wait, --max-consecutive-failures, --allow-fallback, --model or --port.
python3 scripts/lca_longrun.py run --job-dir ~/lr/bugs --timeout 900
# 3. From another terminal: progress, measured speed, ETA and failures.
python3 scripts/lca_longrun.py status --job-dir ~/lr/bugs
```

- **Results.** `<job-dir>/report.md` and `report.json` hold the answer and the failures. `levels/level_N.md` holds every level's outputs. `longrun.log` is the log, and `state.sqlite` holds the state.
- **Resume.** Each finished chunk is committed straight away, so after Ctrl+C, a crash or a killed process, a re-run skips it. After a power cut, SQLite (WAL) can lose the last few commits, so those few chunks run again. The file itself is not damaged.
- **Safety.** One model call runs at a time, and each call has a hard limit (`--timeout`, default 600 s). A failed call is retried with backoff, up to `--max-attempts` times (default 3). A chunk that still fails is marked failed and listed in the report, and the job goes on.
  - If Ollama is down, the job waits and uses no attempts. It stops after `--max-down-wait` seconds (default 3600) and can be resumed.
  - If 6 calls in a row fail because of Ollama or the model, across three or more chunks, the job stops with exit code 3. Examples: Ollama crashes or runs out of memory (HTTP 5xx), or Ollama stops answering. Those chunks get their attempts back, and running the same command continues. `--max-consecutive-failures 0` turns this stop off.
  - If the model is not in Ollama (HTTP 404), the job stops with exit code 3 on the first such call, even on a job of one or two chunks and even with `--max-consecutive-failures 0`. No chunk is marked failed, and that call's attempt is given back. The message names the model. To fix it, the operator runs `ollama pull qwen2.5-coder:1.5b` (or `0.5b`; never a larger model on this host), or you run the same command again with `--model qwen2.5-coder:0.5b`. `lca-ai:*` tags are created locally, not pulled.
  - A failure caused by the input itself, such as an empty answer or a timeout while Ollama is healthy, never stops the job. That chunk uses its attempts, is marked failed, and the job goes on.
  - An error reported inside the answer stream, such as "llama runner process has terminated", counts toward the stop only if Ollama stops answering afterwards.
  - An out-of-memory error counts toward the stop whether or not Ollama still answers, both inside the answer stream and in an HTTP 5xx body. The job treats an error as out of memory when its text contains one of these (any letter case, `OOM_PATTERNS` in `app/longrun.py`): `out of memory`, `failed to allocate`, `cannot allocate memory`, `insufficient memory`, `not enough memory`, `more system memory`. "llama runner process has terminated" alone is not one of them. These patterns were not checked against a real Ollama; its exact wording can differ between versions. A host that keeps running out of memory stops (exit code 3) on every run instead of failing every chunk. The stop message suggests `--model qwen2.5-coder:0.5b`, a new `--job-dir` with a smaller `--num-ctx`, or (operator) freeing RAM or raising `OLLAMA_MEM_LIMIT`.
  - `--port` must be from 1 to 65535. A new job or a resume with any other port is refused with exit code 2, and the bad port is not saved.
  - Sometimes the same parts fail again right after a stop while Ollama answers. Those parts are treated as bad input: they are marked failed, and the job goes on. A missing model (HTTP 404) or an out-of-memory error always stops the job instead.
  - If a merge fails, the job stops without a final answer (exit code 4), so no chunk's notes are lost. Running the same command retries the merge.
  - `--retry-failed` puts failed chunks back in the queue. The merges above them are redone; the map answers are kept.
  - While RAM use is at or above `--ram-threshold` (default 85%), the job pauses.
  - `--allow-fallback` lets the job use `qwen2.5-coder:0.5b` when RAM stays short for 2 minutes, or when 1.5b does not fit at the start.
  - `--nice` lowers the priority of the runner only. To keep Windows responsive, also run `core_governor.py watch`. A governor pause of up to 45 s stays well inside the 600 s call limit.
- **Inputs.** The job skips the same files as the chat context: `.git`, `node_modules`, `.env`, keys, `*.db`, `*.log` and your `.lcaignore`. It also skips binary and empty files. To include a log, name the file itself with `--input`.
  - The default ignore list also skips `data/`, `config.json`, `connections.json`, `secrets.bin`, `org.json`, certificates and `id_rsa*`. To read those, copy what you need to another folder first. Never point a job at secrets.
  - The job plans the input once, on its first run. A file added after that is not read. A file that changes or is deleted after that makes its chunks fail ("changed after planning"). To read the new state of the input, start a new `--job-dir`.

**What to expect.** The time below comes from `estimate_plan` in `app/longrun.py`. That function assumes 1.5b prefills 31 tok/s and generates 10 tok/s on the i3. The generation speed comes from the gateway's own figure. The prefill speed was never measured for 1.5b: it is the measured 0.5b speed (93.9 tok/s, `docs/BENCHMARK_RESULTS.md`) divided by 3. Treat the totals as rough. `status` switches to the measured speed after the first calls.

| Input | `--num-ctx 2048` | `4096` (default) | `8192` |
|---|---|---|---|
| 1M tokens (a large repo) | ~22 h | ~17 h | ~12 h |
| 100M tokens | ~93 days | ~70 days | ~50 days |

That is about 12 to 23 input tokens per second. **100M tokens takes months on this PC.** Start with one folder (one package or service), check that the answers are useful, then widen. A larger `--num-ctx` means fewer calls, but each call takes longer and uses more RAM. With `--num-ctx 8192`, use `--timeout 900`.

## Trained model (LCA AI)

Release your own fine-tuned model (a GGUF exported from `.venv_gpu`) to the pod's Ollama as `lca-ai:latest`. No compose change and no gateway restart: the script writes `deploy/core/data/models.json` and the gateway reloads it on the next request.

1. Check the file (GGUF, at most 2 GiB, trained from `qwen2.5-coder:1.5b` or `0.5b` only):

   ```bash
   python3 scripts/model_refresh.py check ~/lca-models/lca-ai.gguf --base qwen2.5-coder:1.5b
   ```

2. Release it. Leave out `--apply` first to see the commands; add `--default` to make LCA AI the default chat model:

   ```bash
   python3 scripts/model_refresh.py release ~/lca-models/lca-ai.gguf --base qwen2.5-coder:1.5b --apply
   ```

3. Weekly refresh, Wednesday 15:00 Bangkok (cron inside WSL; on a UTC clock use `0 8 * * 3`):

   ```bash
   0 15 * * 3 cd ~/9nammon-git && python3 scripts/model_refresh.py weekly --inbox ~/lca-models --base qwen2.5-coder:1.5b --apply >> ~/lca-model.log 2>&1
   ```

| Situation | Result |
|---|---|
| The new model gives no answer to the smoke prompt | The new tag is removed; `lca-ai:latest` and the chat list stay as they were; exit 1 |
| The inbox file is the same as the current one | `unchanged`, nothing runs |
| Something is wrong after release | `model_refresh.py rollback --apply` points `lca-ai:latest` back at the previous tag |
| Take LCA AI off the chat list | `model_refresh.py off --apply`; the stock models stay |

### Model suite (lca-tech, lca-pro, lca-core-reasoner, lca-exec)

Four more fine-tunes of the same 1.5b base, released the same way with `--name`, each from its own inbox:

```bash
python3 scripts/model_refresh.py weekly --name lca-tech --inbox ~/lca-models/lca-tech --base qwen2.5-coder:1.5b --apply
python3 scripts/model_refresh.py rollback --name lca-tech --apply     # or: off --name lca-tech --apply
```

Each gets its own `<name>:latest` tag and entry under `"suite"` in `models.json`; `--default` on one clears it on the others. Ollama keeps one model in RAM at a time (`OLLAMA_MAX_LOADED_MODELS=1`, already in `compose.yml`) and the gateway answers one chat at a time (`LCA_CHAT_CONCURRENCY`, default 1: keep it at 1 on the i3), so a switch between suite models costs a reload, not more RAM. A chat for a suite name that is not released, a model that does not fit free RAM, or a fine-tune that fails at once gets the default (or `qwen2.5-coder:0.5b` when RAM is short) and the reply says so (`requested_model`, `model_fallback`). Any other model outside the list (7b and larger included) is still refused with 400 `model_not_allowed`. Training on a rented GPU: `training/vastai/README.md`.

### Recovery: Ollama unhealthy, then load `lca-ai` from a local GGUF

For the HP 14-bs043tx (WSL2 capped at 5 GB, `OLLAMA_MEM_LIMIT=3g`, CPU only, governor running).
In WSL, from `~/9nammon-git`. Never pull `qwen2.5-coder:7b` or bigger here.

```bash
cd ~/9nammon-git
DC="docker compose -f deploy/core/compose.yml --profile ollama"

# 1. Look: state/health, last logs, health log, paused?, memory
$DC ps --all
$DC logs --tail 80 ollama
docker inspect -f '{{.State.Status}} paused={{.State.Paused}} oom={{.State.OOMKilled}} restarts={{.RestartCount}}' lca-core-ollama-1
docker inspect -f '{{range .State.Health.Log}}{{.End}} exit={{.ExitCode}} {{.Output}}{{end}}' lca-core-ollama-1
cat "${XDG_STATE_HOME:-$HOME/.local/state}/lca/core-governor.paused" 2>/dev/null; tail -n 20 ~/lca-governor.log
free -m; docker stats --no-stream

# 2. Paused by the governor and it is not running (or the record is stale): unpause it
docker unpause lca-core-ollama-1

# 3. Restart Ollama only (it shares core's network namespace; recreate re-joins it)
$DC up -d --no-deps --force-recreate ollama
watch -n 10 "$DC ps ollama"        # wait for (healthy); the i3 can take a few minutes; Ctrl+C
# If core itself is unhealthy too: bash scripts/watchdog_core.sh   (or bash scripts/deploy_core.sh)

# 4. Stock models present? (the release step reads the base model's chat template)
$DC exec -T ollama ollama list
$DC exec -T ollama ollama pull qwen2.5-coder:1.5b   # only if it is missing

# 5. Release the GGUF as lca-ai:latest (dry run first, then --apply)
python3 scripts/model_refresh.py check /mnt/d/ai_core/models/lca-coder-1.5b-q4_k_m.gguf --base qwen2.5-coder:1.5b
python3 scripts/model_refresh.py release /mnt/d/ai_core/models/lca-coder-1.5b-q4_k_m.gguf --base qwen2.5-coder:1.5b
python3 scripts/model_refresh.py release /mnt/d/ai_core/models/lca-coder-1.5b-q4_k_m.gguf --base qwen2.5-coder:1.5b --apply

# 6. Verify
$DC exec -T ollama ollama list                       # lca-ai:latest and lca-ai:<date>-<sha8>
$DC exec -T ollama ollama run lca-ai:latest "Write a Python hello world in one line."
cat deploy/core/data/models.json
python3 scripts/doctor.py
```

`model_refresh.py release` copies the GGUF into the container's model volume
(`/root/.ollama/lca-import`), builds the Modelfile (`FROM` that copy plus the base model's
`TEMPLATE`/`PARAMETER` lines), runs `ollama create`, smoke-tests it, points `lca-ai:latest` at
it and writes `deploy/core/data/models.json`, which is what makes the gateway offer LCA AI. A
bare `ollama create lca-ai -f Modelfile` creates the same tag but no `models.json`, so the
gateway does not list it. The governor does not pause Ollama while `ollama create` runs.

### Customer model kit

Customers may download the trained model and keep training it. `scripts/customer_kit.py` packs the Hugging Face output of the LoRA run (`adapter_config.json` + `adapter_model.safetensors`, or a merged model) into a kit. Base `Qwen2.5-Coder-1.5B` only (`qwen2.5-coder:1.5b`); it copies model files from the top of the folder only, never datasets, databases, `.env*`, keys or trainer state, and refuses more than 4 GiB. Stdlib Python, from WSL (or Windows `python`):

```bash
cd /mnt/e/9nammon-git && python3 scripts/customer_kit.py check /mnt/e/9nammon-git/PATH/TO/ADAPTER
```

```bash
cd /mnt/e/9nammon-git && python3 scripts/customer_kit.py pack /mnt/e/9nammon-git/PATH/TO/ADAPTER --out /mnt/e/lca-kit
```

The pack command prints what it would copy and skip. Add `--apply` to write the kit (`--with-gguf` also copies `*.gguf`), then check it:

```bash
cd /mnt/e/9nammon-git && python3 scripts/customer_kit.py verify /mnt/e/lca-kit
```

Put the upstream `LICENSE` (Apache-2.0, from the Qwen2.5-Coder-1.5B model repository) in the adapter folder before `pack`; the script warns when it is missing. The kit has `MANIFEST.json` (sha256 of every file), `NOTICE.txt` and `README_TH.md` (how customers continue training: transformers + peft, llama.cpp GGUF, `ollama create`). Its version table stays "tested by operator: ____" unless you pass the versions you really tested, e.g. `--tested transformers=VERSION --tested peft=VERSION` (names: python, torch, transformers, peft, datasets, llama.cpp, ollama). Do not edit files inside the kit afterwards: `verify` reports them as changed.

## Desktop downloads

The Download page lists the files of the latest GitHub Release. Releases are made by
`.github/workflows/build-exe.yml` when a `v*` tag is pushed. It builds Windows x64, Windows ARM64,
Linux x64 and macOS (Apple silicon) on native runners and smoke-tests each binary:

```bash
git tag v0.3.6
```

```bash
git push origin v0.3.6
```

The build takes the version number from the tag, so the app always reports it; bump `VERSION` in the same release anyway so source installs match. Release tags are protected and can't be deleted or moved, so a mistake means a new tag. Until the first tag, the page says there's no release yet instead of showing broken links.

## Tunnel

On the PC that runs the gateway:

1. `cloudflared tunnel create lca` — prints the tunnel UUID and writes the credentials JSON.
2. Copy `cloudflared/config.example.yml` to `config.yml` next to it and fill `<TUNNEL_UUID>` and `<PATH_TO_TUNNEL_CREDENTIALS_JSON>`.
3. Route the one hostname: `cloudflared tunnel route dns lca core.lcacode.com`.
   Never route `lcacode.com` or `www`: they point at Plesk, and routing them moves the site into the tunnel.
4. `cloudflared tunnel --config config.yml run lca`

Before step 4, make sure the gateway on `:8421` is `app_server.py` from the section above, or calls `lca_gateway.handle` itself.
Without it, `core.` publishes an ungated gateway.
Then set up the edge rules in `cloudflare/ZERO_TRUST.md` and run `python3 scripts/check_edge.py`.

`scripts/check_domain_boundary.py` checks that the hub's `nginx.conf` and `Dockerfile`
never proxy to, or name, a core host or port.

## Containers (Layer 2)

`core/compose.yml` runs the same gateway and tunnel as above, in containers, instead of
`app_server.py` and `cloudflared` on the host. Use one or the other, not both.

```
pod "lca-core" (one network namespace, nothing published)
  core     gateway   127.0.0.1:8421   read-only, non-root, no capabilities
  tunnel   cloudflared --> Cloudflare --> core.lcacode.com     (outbound only)
  ollama   127.0.0.1:11434            optional profile
```

The tunnel and Ollama share the gateway's network namespace, so `localhost:8421` in the
tunnel's public hostname and `localhost:11434` in the gateway still mean the same thing.
The host and the LAN cannot reach either port: test it with `curl http://127.0.0.1:8421`
on the host, which must fail. `tests/test_core_compose.py` fails if anyone adds `ports:`.

1. Stop the old gateway and any `cloudflared` running on the host.
   On an 8 GB PC, first copy `core/wslconfig.example` to `%UserProfile%\.wslconfig` (WSL2 capped
   at 5 GB) and run `wsl --shutdown`; the pod's defaults then fit (Ollama 3g, core 512m, tunnel 128m).
2. In Zero Trust > Networks > Tunnels > your tunnel, choose **Docker** and copy the long
   token after `--token`. The public hostname stays `core` → `HTTP` `localhost:8421`.
3. Make the env file and the data folder (both git-ignored):

   ```bash
   cd deploy/core
   cp .env.example .env          # paste the token into TUNNEL_TOKEN, set LCA_UID/LCA_GID to `id -u`/`id -g`
   mkdir -p data && cp ../../org.json data/
   ```

   `data/` holds the key store `data/lca.db` (users, Access Keys, quota; SQLite in WAL mode) and
   `runtime/` (the audit log). An `org.json` copied in is imported once on first start: the
   original stays where it is and a dated copy goes to `backups/`. Keep `data/` backed up; it is
   the only state. Back up with the core stopped, or copy `lca.db`, `lca.db-wal` and `lca.db-shm` together.
4. Start it:

   ```bash
   docker compose up -d --build
   docker compose ps             # core should say "healthy", tunnel "running"
   ```

   With Ollama in the pod as well (the gateway's chat needs a model):

   ```bash
   docker compose --profile ollama up -d --build
   docker compose exec ollama ollama pull qwen2.5-coder:1.5b   # default; add :7b if RAM allows
   ```

   For an NVIDIA GPU, uncomment the `deploy:` block under `ollama` (needs the NVIDIA
   Container Toolkit, or Docker Desktop with WSL2 on Windows).
5. Check the edge: `python3 scripts/check_edge.py` from any machine.

Issue a key without a host Python:

```bash
docker compose exec core python -c "import org_store as o, pathlib; print(o.create_api_key(pathlib.Path('/data'), 'dev', 'free', actor_role='CEO')['key'])"
```

Developer sign-in with a hardware key (F5, `lcacode.com/#/dev`): the developer needs an account
(username + password) and a one-time enrolment code. Issue the code on the host; it is shown
once, works once, and expires in 15 minutes:

```bash
docker compose exec core python -m app.dev_store enroll-code dev
```

The developer opens `https://lcacode.com/#/dev`, picks "ลงทะเบียนกุญแจครั้งแรก", enters username,
password and the code, then touches the key. Later sign-ins need only the username and a touch.
`python -m app.dev_store list` shows keys (no secrets), `sign-out USER` ends that user's sessions.
Developer data lives in `data/dev.db`, apart from `data/lca.db`. Cloudflare needs `/api/dev/*` in
the Access bypass (`deploy/cloudflare/ZERO_TRUST.md` 6.1).

Logs: `docker compose logs -f core tunnel`. Update: `git pull`, then step 4 again.
Stop: `docker compose down` (the data folder and the `ollama` model volume stay).

Graceful stop: on SIGTERM (`docker compose stop`/`down`/`restart`, or `up -d` recreating core in
`scripts/deploy_core.sh` and `scripts/watchdog_core.sh`) the gateway stops taking new work (503
`draining` with `Retry-After`, `/healthz` 503 `draining`), lets running requests such as a streamed
chat finish for up to 100 s, flushes the audit log and exits 0 (`LCA_STOP_DRAIN_S`, 0-105, changes
the 100 s for a gateway run outside compose; compose does not pass it through).
`stop_grace_period: 110s` on core makes Docker wait that long before SIGKILL, so a stop or restart
can now take up to ~2 minutes when a chat is running. Ctrl+C twice ends the drain at once.
The tunnel runs with `--grace-period 30s` (cloudflared's default, set explicitly) and
`stop_grace_period: 40s`: on SIGTERM it stops taking new requests and lets remote chats going
through it finish for up to 30 s instead of being killed after Docker's default 10 s.
`docker compose stop`/`down` stop the tunnel first (up to 40 s), then core (up to 110 s), so
~2.5 minutes in the worst case. On a deploy (`up -d` recreating core) or the watchdog's
`restart core`, compose does not stop the tunnel first (`depends_on` has no `restart: true`):
core drains while the old tunnel stays up, so remote requests in flight still finish, then the
tunnel is recreated. A watchdog tunnel recreate can now take up to ~40 s instead of ~10 s.
`LCA_OLLAMA_KEEP_ALIVE` (e.g. `2h`) in `core/.env` is sent with each chat to keep the model loaded.

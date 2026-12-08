# CLAUDE.md — Local Code Assistant (LCA / T001)

Rules for every Claude session and subagent in this repo. Read this first.

## 1. Mission
- Product: Local Code Assistant (LCA), repo Ragam111/9nammon, site lcacode.com.
- Local-first AI coding assistant: Ollama on the owner's PC, code stays private,
  remote use through an Access Key over a Cloudflare Tunnel.
- UI: clean Thai/English, low latency, honest model and quota status.

## 2. Architecture (do not change without approval)
- **Domain A**: `apps/public-hub`, static HTML/CSS/JS on Plesk `httpdocs`
  (lcacode.com). No `.py`, no `org.json`, no keys, no core host or port names.
  Enforced by `scripts/check_domain_boundary.py`. The only bridge to the core is
  `apps/public-hub/src/lib/coreApi.ts`.
- **Domain B**: the gateway `deploy/gateway/app_server.example.py` on
  `127.0.0.1:8421`, run as the pod `deploy/core/compose.yml` (core + tunnel +
  optional ollama, `network_mode: service:core`, no `ports:`). The tunnel publishes
  only `core.lcacode.com`. The root `docker-compose.yml` is a different stack.
- **Edge**: `deploy/cloudflare/ZERO_TRUST.md`. `/api/whoami`, `/api/chat`, the
  status-only `/api/health`, `/api/dev/*`, `/api/account/*` and `/auth/google/*` **bypass**
  Cloudflare Access (the Access Key or a session token is the barrier, the hub calls them
  cross-site); everything else on `core.` is behind Access. Check with
  `python3 scripts/check_edge.py`.
- **CI/CD**: `.github/workflows/` (`ci.yml`, `deploy-hub.yml`, `build-exe.yml`),
  `scripts/deploy_core.sh` (pull-based: smoke test, then restart, rollback if
  unhealthy). See `deploy/CICD.md`.
- **Operator dashboard**: `tools/agent-dashboard` on `127.0.0.1:8430`. Not part of
  the product. Log agent activity with `python3 tools/agent-dashboard/log_event.py`.

## 3. Host limits (HP 14-bs043tx: i3-6006U, 8 GB RAM, Intel HD 520, Win10 + WSL2)
- The whole stack must fit beside Windows: WSL2 capped at 5 GB
  (`deploy/core/wslconfig.example`), Ollama `OLLAMA_MEM_LIMIT=3g`, core 512m,
  tunnel 128m. CPU inference only.
- Models: `qwen2.5-coder:1.5b` (default) and `qwen2.5-coder:0.5b` (fallback).
  Never pull `qwen2.5-coder:7b` or anything larger on this host.
  `app/resource_budget.py` picks a model by free RAM and never pulls one.
- Docker builds are faster with the repo in the WSL filesystem (`~/9nammon-git`)
  than on `/mnt/e`. Ask before moving the operator's checkout.

## 4. Hard rules
- Never bind `0.0.0.0`; never add `ports:` to `deploy/core/compose.yml`.
- Never read, print, log or commit secrets (`.env` values, `TUNNEL_TOKEN`, Access
  Keys, FTP passwords, cookies). Refer to variable names only. The operator enters
  secrets into `.env` files or GitHub secrets.
- Operator-only: Cloudflare, Plesk, DNS, GitHub settings, `.env` values,
  `.wslconfig`, pushing release tags. Stop and give exact, copy-paste steps.
- Surgical edits; never rewrite an existing file wholesale.
- Before changing `deploy/core/compose.yml`, tunnel ingress, CORS, or Access Key
  auth: present 3 options with files and risks, and wait for a choice.
- Work on a branch and open a draft PR. Merge only after the operator writes
  "merge #N", except in the autonomous loop the operator turned on (2026-12-08):
  the manager session may merge a PR it or its agents opened when the checks in
  "Done means" pass locally, CI is green on the head, and the PR does not touch
  `deploy/core/compose.yml`, tunnel ingress, CORS or Access Key auth (those still
  wait for the operator's choice of 3 options).
- Done means, with the output shown:
  - `python3 -m unittest discover -s tests` passes
  - `python3 scripts/check_domain_boundary.py` passes
  - for changes under `deploy/core`: `bash scripts/smoke_core_image.sh` passes

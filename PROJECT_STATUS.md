# PROJECT_STATUS

Updated 2026-12-06. Rules: see CLAUDE.md. Plan for the hub work: docs/PHASE5B_PUBLIC_HUB_PLAN.md.

## Edge / Access / tunnel (operator, in progress)
`scripts/check_edge.py` has **13 checks** on main (it includes "core /api/health is public", added in #265;
the gateway serves `GET /api/health`). Target: 13/13.

- [ ] `TUNNEL_TOKEN` valid: `python3 scripts/fix_core_env.py --fix`, tunnel `Up` (not Restarting 255).
- [ ] Cloudflare tunnel public hostname `core.lcacode.com` -> HTTP `localhost:8421`.
- [ ] WAF 4.1 deployed (ZERO_TRUST.md section 4).
- [ ] Access 6.1 bypass for `/api/whoami`, `/api/chat`, `/api/health`; Access 6.2 (no path, Allow your email).
- [ ] `python3 scripts/check_edge.py` 13/13.

Note: the old checkout at `E:\9nammon-git` was 17 commits behind main (based on #260). Pull main there before
running anything; local edits to `deploy/core/compose.yml` there are not on main.

## Phase 5B: public hub redesign (apps/public-hub)
Every step: `npm run typecheck && npm run lint && npm test` in apps/public-hub, plus
`python3 scripts/check_domain_boundary.py`. No backend change; no network call outside `src/lib/coreApi.ts`.

| Step | What | State |
|---|---|---|
| 1 | Cream tokens (`tokens.css`, `index.css`); accent `#AE4F2E` (AA), `--brand #C96442` decoration only; `--ok` darkened to `#276B43` (was 4.36:1 on its background) | done |
| 2 | Routes docs, status, pricing, platform, platform/keys + tests (case/duplicate-slash safe, no prototype keys) | done |
| 3 | SiteHeader (+ Console / API Keys, `<details>` menu on phones) and 4-column footer; links as data in `lib/siteNav.ts` with tests | done |
| 4 | Hero prompt box (Thai, chips) + handoff to `#/new`: sessionStorage, prefill only, cleared on open (peek + clear, StrictMode safe); tests | done |
| 5 | Home in Thai: PILLARS cards, "เริ่มใช้ใน 3 ขั้น" (free limit read from TIERS, not copied), get-started band (Workspace / Download); pricing section stays as the teaser (#/pricing scrolls to it); no invented stats; `tests/catalog.test.ts` | done |
| 6 | Docs page `#/docs`: Thai guides (start, Access Key, API, limits) from repo facts, GitHub button + per-section links, cURL/Python/JS snippets with Copy (`lib/docs.ts`, `CodeBlock.tsx`); core URLs built by `coreApi.coreUrl` so no other file spells a core path (A4); `allowImportingTsExtensions` (noEmit) so lib files can share values under node tests; `tests/docs.test.ts` | done |
| 7 | Status page `#/status`: node health (no key) + saved-key check via `coreApi` only, refresh + last-checked time, Thai wording in pure `lib/statusView.ts` (text label beside every color; "unknown" explained as possible Access block or old gateway, not guessed); `tests/statusView.test.ts` | done |
| 8 | Thai copy: Pricing (+ planning-price note), FeatureMatrix, Download, AccessForm, release and subscription messages; `#/access` as a centered login card (show/hide key, remember, node status line, links to pricing/docs); key errors in `statusView.accessError` (401/403, 429, offline, and "node online but key check blocked" = likely Access not bypassed); logic unchanged | done |
| 9 | Workspace restyle (Thai): sidebar (+ แชตใหม่, ล่าสุด, quota left, Console link), empty state = centered greeting + composer card + chips, conversation with avatar, code blocks with Copy + inline code (`lib/markdown.ts`, text only, never HTML), soft Thai errors (`statusView.chatErrorText`); send/history logic unchanged; checked in Chromium with a faked core (handoff prefill, reply with code, quota) | done |
| 10 | Developer console `#/platform` (node + active-key status, user/tier, default model, cURL/Python/JS snippets with the active key masked) and `#/platform/keys` (`lib/keyVault.ts`: keys added in this browser, sessionStorage unless "remember", masked `lca_f_••••1234`, verified with `coreApi.checkKey` before saving, Use / Copy / Remove; the page says removal only forgets locally and real revocation is the admin's); full key never rendered (checked in Chromium); `tests/keyVault.test.ts` | done |
| 11 | Final checks (below), screenshots, draft PR; fixed on the way: keys table escaped its scroll box at 360/768 px (absolute `sr-only` header with no positioned ancestor) and grid columns now `minmax(0,1fr)`; scenery picker in Thai | done |

### Step 1 check (on main + step 1)
typecheck OK, biome OK, node tests 36/36. Contrast (WCAG): accent on white 5.31, accent on bg 5.04, muted on bg 6.26,
dark accent 6.83, ok 5.56, warn 5.04, bad 5.48.

### Step 11 check (branch claude/phase5b-hub)
- `npm run typecheck`, `npm run lint` (biome), `npm test`: OK, node tests 60/60.
- `python3 -m unittest discover -s tests`: 1666 tests OK. `python3 scripts/check_domain_boundary.py`: OK.
  `python3 -m unittest tests.test_domain_boundary`: OK. `bash scripts/build_public_hub.sh`: OK.
- Chromium, faked core: 8 pages (home, docs, status, platform, platform/keys, access, download, new) x 360/768/1280 px x
  light/dark: no horizontal overflow, no page errors. Handoff prefill, reply with code block + Copy, quota left,
  add key -> verify -> masked row -> "use this key" -> #/new all work; the full key is never in the DOM.
- No backend change; no network call outside `src/lib/coreApi.ts` (core URLs for docs come from `coreApi.coreUrl`).

### Operator after merge
Upload `apps/public-hub/dist` to `httpdocs` (or let "Deploy public hub" build the zip), then
`python3 scripts/check_edge.py`: hub home page ok, `/download` and `/access` redirects ok (new routes are hash routes, no server rules).


## Frontier architecture (docs/FRONTIER_ARCHITECTURE_PLAN.md, approved 2026-12-06)
Decisions: Auth A (core session token), DB A (SQLite WAL), Asia/Bangkok, fresh quota windows on the switch day,
Hybrid Dual-Window Quota (5 h burst + weekly Wed 15:00 + free 100 req/day; since #303: 50M per bucket per week, 2M per 5 h, free 1000 req/day per bucket).

| Phase | What | State |
|---|---|---|
| F1 | Key store `org.json` -> SQLite WAL `data/lca.db` (migration 0012, ported from `wip/sqlite-org-store`); one-time import keeps `org.json` + dated copy in `backups/`; same `org_store` API; every store error fails closed; `/healthz` reads the DB; smoke test reads the DB | merged `ba1ff4a` (#271), deployed 2026-12-06 (no old `org.json` on the server: started empty) |
| F2 | Real token counts on the chat path: `call_ollama` keeps `prompt_eval_count`/`eval_count`, `model_backend.generate()` returns `Reply` (a `str` with `.usage`, parsed by `app/providers/ollama.token_counts`; OpenAI-compatible `usage` too); gateway writes one `usage_events` row per delivered answer to `lca.db` (migration 0013, index `(key_id, at_ms)`) before the reply goes out and drops it if delivery fails; `org_store.token_totals()` sums a key's tokens over a time range for F3. Quota still counts requests. | merged `f95ba66` (#272) |
| F3 | Hybrid Dual-Window Quota (migration 0014): tokens per 5-hour window opened by the first request (free 15k / paid 200k) and per week from Wednesday 15:00 Asia/Bangkok (free 50k / paid 1M), plus 100 requests/day on free (Bangkok midnight). Reserve before the model, settle to the real count with the usage event in one transaction, release on failure. `quota` telemetry in chat replies, 429s (`quota_burst`, `quota_weekly`, `daily_quota_used`), `/api/whoami` and `GET /api/quota`. `scripts/quota_rollover.py` (cron, Wednesday 15:05) closes weeks into `quota_weeks`. Hub: quota bars in the Workspace sidebar and Console; catalog shows token limits and the boundary check (C1) compares them with `org_store`. | merged `86e2a27` (#273) |
| F3b | Monthly packages (migration 0017 `account_plans`): free 20M / paid "50M" / max "1000M" token per calendar month (the 1st, 00:00 Bangkok) plus the 5-hour anti-burst window (200k / 500k / 2M). All keys of one Google account share one quota (revoked keys still count); one-time 5M sign-up bonus per account, used only past the monthly cap (`usage_events.bonus_tokens`). Operator CLI `scripts/account_plan.py set|show`; no transfer between accounts. 429 `quota_monthly`. Hub: `#/packages` (Google sign-in lands here), token card on Home, bonus bar, Console menu "LCA AI / Chat ecosystem". Prices not set yet. | draft PR |
| F3d | Weekly split quota (replaces F3b's monthly window, no schema change): every Google account has two buckets, Chat AI (`web` keys) and API (`terminal`/`agent` keys), each with its own 5-hour window, weekly window and daily request count; use in one never counts against the other. Free = 50M + 50M token a week (burst 2M and 1000 requests a day per bucket, so 50M is reachable), resetting Wednesday 15:00 Asia/Bangkok (`week_start_ms`); paid 50M / max 1000M per bucket per week, no price ("เร็วๆ นี้"). The 5M one-time bonus stays per account, shared by both buckets. 429 `quota_weekly`; `quota.weekly` and `quota.plan.bucket` replace `quota.monthly`. All models on every tier (no tier model gate exists). Hub packages/Home show "เริ่มต้นฟรี". | draft PR |
| F4 | Middleware split (`lca_core/middleware.py`): every `/api/*` route runs L1 Access Key -> L2 token bucket per key (free 20 burst + 30/min, paid 60 + 120/min; 429 `rate_limited` + `Retry-After`, no quota charged) -> L3 quota (chat). Chat waits in a fair queue: round robin across keys, 2 queued per key, 16 in total. The server runs a fixed pool of `LCA_MAX_WORKERS` (32) threads plus a short queue; past that, an immediate 503 `busy`. `/healthz` shows `chat_waiting` and `workers`. Load test `scripts/load_test_gateway.py` (50 callers). | PR open |
| F3c | LCA AI trained model: `scripts/model_refresh.py` (check / release / weekly / rollback / off, dry run by default) imports the operator's GGUF into the pod's Ollama via `docker compose exec`, smoke-tests it, moves `lca-ai:latest`, keeps one previous tag; `app/trained_model.py` validates `data/models.json` (base 1.5b/0.5b only); the gateway reloads it on change and adds the tag to the chat models. | PR open |
| F5c | Google-only hub: the website has no Access Key box anywhere (removed `AccessPanel`, `AccessForm` + `subscriptionApi.ts`, the key form in the sign-in dialog, and the Console's pasted-key table + `AddKey`). Everyone signs in with Google; the Workspace chats with the signed-in account's Web Chat key (`accounts.ts`, made at `#/signin`), and `#/access` is a Google sign-in page. API keys for Terminal/Agent are made only in the Console after Google sign-in. Keys pasted into older versions (`lca.accessKey` without an account, `lca.keyVault`) are forgotten. Gateway key checking, CORS and `org_store` unchanged. | draft PR |
| F5–F8 | Unified auth (developer login with hardware key / passkey, `data/dev.db`), key API, edge, more inference | todo |

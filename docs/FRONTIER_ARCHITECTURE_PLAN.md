# Frontier Architecture: audit, blueprint, migration plan

Status: **approved 2026-12-06** (Auth A, DB A, Asia/Bangkok, existing keys start a fresh window; Hybrid Dual-Window
Quota, section 5). Written against main `546d741`.
Rules that still hold: CLAUDE.md (127.0.0.1 only, no `ports:` in `deploy/core/compose.yml`, 3 options before
changing compose / tunnel / CORS / Access Key auth, Domain A stays static and secret-free, models 1.5b/0.5b only).

## 0. The honest constraint first

All inference runs on one HP 14 laptop (i3-6006U, 8 GB, CPU only, WSL capped at 5 GB):

- about 10 tokens/s, one chat at a time (`LCA_CHAT_CONCURRENCY=1`), up to 600 tokens per answer;
- so the node answers roughly **60–200 chats per hour**, whatever the database does.

A faster store, a better auth layer and token quotas make the system **correct, fair and safe** under load. They
do not make one CPU answer more people. "Many concurrent users" needs more inference capacity, i.e. more nodes
(`app/cluster_router.py` already picks a node by health) or a cloud provider for paid keys. The plan keeps that
door open but does not pretend the laptop scales.

## 1. System audit (what is in the code today)

| # | Area | Finding | File | Risk |
|---|---|---|---|---|
| A1 | Key + quota store | Users, keys and counters live in one JSON file `org.json`. Every answered chat rewrites the **whole file twice** (`org.json.bak` + `org.json`, each with fsync) under one process-wide lock + `flock`. Cost grows with the number of keys; all chats serialize on it. | `app/org_store.py` (`_save`, `consume_quota`) | High once keys > a few hundred; disk wear on the laptop SSD |
| A2 | Two stores for one fact | Daily counter in `org.json`, usage history in `usage.db` (SQLite), chat hub in `data/lca.db` (SQLite with migrations). Three places, no shared transaction: a crash between "count" and "record usage" makes them disagree. | `org_store.py`, `usage_store.py`, `db.py` | Medium: billing and quota drift |
| A3 | Quota unit and period | Quota is **requests per day** (`TIER_DAILY_LIMIT`: free 100, paid unlimited), reset lazily by comparing `date.today()` on the **server clock** (the core image is `python:3.12-slim` with no `TZ` set, so UTC: "today" flips at 07:00 Thai time). No token accounting: a 5-token and a 600-token answer cost the same. | `org_store.consume_quota`, `TIER_DAILY_LIMIT` | Medium: unfair, unclear to users |
| A4 | Token counts are thrown away on the chat path | `model_backend.generate()` returns only the text, so `/api/chat` never sees Ollama's `prompt_eval_count` / `eval_count`. A parser for them already exists in `app/providers/ollama.py` (used elsewhere) and can be reused. | `app/model_backend.py`, `app/providers/ollama.py` | Blocks token quota |
| A5 | Auth is three separate things | Hub/API: Access Key as `Bearer`. Core dashboard: `lca_sid` cookie session in memory. Google sign-in: profile in that memory session. Admin pages: Cloudflare Access. No single "user is logged in" across hub, console and core. | gateway docstring 2–6, `Sessions` | Medium: no single login, keys pasted around |
| A6 | Key management has no API | No endpoint lists, creates or revokes keys for a logged-in user; the hub console can only keep keys in the browser (`keyVault`). Issuing is HMAC-only for the subscription service; revoking is CLI (`cli_keys.py`). | gateway `ISSUE_PATH`, `apps/public-hub/src/lib/keyVault.ts` | Blocks a real console |
| A7 | Sessions lost on restart | `Sessions` is an in-memory dict (capped at 1000, 12 h idle): every gateway restart (watchdog, deploy) logs everyone out. | `app_server.example.py` `Sessions` | Low–medium |
| A8 | Unbounded threads | `ThreadingHTTPServer` starts one thread per connection with no cap. Socket timeout is 30 s and chat waits up to 30 s for the slot, so a burst of N requests holds N threads; core is limited to 512 MB. No per-key request rate limit on `/api/chat` (only the daily count and the single slot). | `build_server`, `_chat` | Medium: memory spike / easy to exhaust |
| A9 | Slot wait is per thread | Waiting callers each block a thread on the semaphore; there is no queue position, no fairness between keys, and a heavy user can starve others inside the 30 s window. | `_chat` (`chat_slots.acquire`) | Medium |
| A10 | Unmerged prior work | `wip/sqlite-org-store` (26 commits ahead, **90 behind** main) moves `org_store` to SQLite WAL with busy-timeout retries, adds migration `0012_org_auth`, refund tests and an OpenAI-compatible `/v1`. Valuable, but too far behind to merge as is. | branch `wip/sqlite-org-store` | Reuse, do not redo |

Already fine (keep): loopback-only bind, reserve-then-refund quota, CORS allowlist, header-only key for cross-site
calls, bounded session/attempt maps, `/api/health` cached, atomic writes, Domain A boundary check.

## 2. Architecture blueprint

```
 Browser ──────────────── lcacode.com (Domain A, static, Plesk) ─────────────────────────────
   │   Workspace  #/new          Console  #/platform, #/platform/keys       Docs/Status
   │   (chat UI)                 (keys, usage)                               (public)
   │        └──────── all calls through src/lib/coreApi.ts only (rule A4) ────────┘
   ▼ HTTPS
 Cloudflare edge: WAF, rate rules, Access (admin paths only), Tunnel → core.lcacode.com
   ▼ 127.0.0.1:8421
 ┌───────────────────────────── Core gateway (Domain B) ─────────────────────────────────────┐
 │ L1 transport   bounded worker pool, body limits, CORS allowlist, request id               │
 │ L2 authn       one middleware: session token | Access Key → Principal(user, key, tier)  │
 │ L3 policy      per-key rate limit (token bucket) → quota reserve (tokens, weekly window)  │
 │ L4 routes      /auth/*  /api/me  /api/keys*  /api/usage  /api/chat  /api/health          │
 │ L5 scheduler   fair queue per key → inference slot(s) → node picker (local / cluster)    │
 │ L6 settle      actual tokens from Ollama → quota settle + usage event (one transaction)  │
 └───────────────────────────────────────────────────────────────────────────────────────────┘
   │ single writer                          │ inference
   ▼                                        ▼
 data/lca.db  (SQLite, WAL)               Ollama 1.5b/0.5b on this PC  (+ more nodes later)
   users · sessions · api_keys · quota_windows · usage_events · audit
```

Key decisions inside the blueprint:

- **Platform separation.** Workspace and Console stay in the hub build but are separate route trees with separate
  API surfaces: the Workspace only ever calls `/api/chat` + `/api/me`; the Console only calls `/api/keys*` and
  `/api/usage`. On the core they are separate route modules behind the same L2 authn, so key management code never
  runs inside the chat path. (A separate `console.lcacode.com` build is possible later; it changes nothing below L2.)
- **Unified auth = one Principal.** Every request becomes `Principal{user_id, key_id|null, tier, scopes}` in L2.
  A browser login gives a short-lived **session token**; scripts keep using Access Keys. Both resolve to the same
  user, so quota and usage are per user and per key. Options in section 4.
- **One database, one writer.** Move `org.json` + `usage.db` into `data/lca.db` (already migration-managed by
  `app/db.py`). WAL mode, `busy_timeout`, one long-lived connection per thread for reads, **one writer thread with a
  queue** for counters and events, so writes never fight over the lock. Quota reserve, settle and the usage event
  are one transaction (fixes A2).
- **Token quota, reserve then settle.** Before generating: reserve `prompt_tokens_estimate + max_tokens` from the
  key's window (reject with 429 if it does not fit). After: settle to the real `prompt_eval_count + eval_count`
  from Ollama and give back the rest. Failure, busy or caller gone → release the whole reservation (same idea as
  today's refund, measured in tokens).
- **Weekly window, Wednesday 15:00.** Each counter row is keyed by a **window id**, the start of the current week
  at Wednesday 15:00 **Asia/Bangkok** (= Wednesday 08:00 UTC). A request in a new window simply starts a fresh row,
  so the reset is correct **even if the laptop was off at 15:00**. A cron job (WSL `cron` or the existing watchdog
  loop) runs at Wednesday 15:00 to close the old window: snapshot totals into `usage_events`, prune windows older
  than 8 weeks, and log one line. If cron misses a run, nothing breaks; it catches up next time.
- **Fair scheduling.** Replace "every thread waits on a semaphore" with a small queue that takes at most one pending
  chat per key and serves keys round-robin; the response tells the caller its queue position or `busy` at once.
  Worker pool bounded (e.g. 32 connections); extra connections get 503 quickly instead of a thread.

## 3. Migration roadmap (each phase = its own branch + draft PR, merge only on "merge #N")

| Phase | What | Main files | Done when |
|---|---|---|---|
| F0 | Decisions in section 4; record them here | this doc | owner picks options |
| F1 ✅ | **Store** (merged `ba1ff4a`, #271): ported `wip/sqlite-org-store` onto main as migration `0012_org_auth` (users, keys, daily counters, `auth_sessions` for F5). One-time import from `org.json` (kept, plus a dated copy in `backups/`). Atomic `UPDATE` for quota, `BEGIN IMMEDIATE` writes with busy retry, every store error fails closed, `/healthz` reads the DB. Same public functions, so the gateway did not change. Usage events moved to F2; the writer queue moved to F4. | `app/org_store.py`, `app/db.py`, `app/migrations/0012_*` | done: org/quota tests on SQLite, import, two-process consume with no lost update, corrupt DB fails closed |
| F2 ✅ | **Tokens** (merged `f95ba66`, #272): `generate()` returns a `Reply` (still a `str`) with `.usage = {prompt_tokens, completion_tokens}` (parser in `app/providers/ollama.py`, OpenAI-compatible `usage` too); migration `0013_usage_events` (UTC ms, index `(key_id, at_ms)`); the gateway writes one row per delivered answer before replying and drops it if delivery fails; `org_store.token_totals(key, since, until)` is the window sum F3 builds on. Still counts requests for quota. | `local_coder.py`, `app/model_backend.py`, `app/org_store.py`, gateway `_chat`, `app/migrations/0013_*` | usage rows carry real token counts; failed or undelivered chats leave no row |
| F3 ✅ | **Hybrid Dual-Window Quota** (merged `86e2a27`, #273; section 5; migration `0014_quota_windows`, usage summed from `usage_events` + open reservations so no counter needs resetting; the hub reads quota from `/api/whoami` and chat replies, so no new edge route is needed): 5-hour burst window + weekly window (Wed 15:00 Asia/Bangkok) + 100 requests/day spam cap on free; reserve/settle in tokens; quota telemetry in the chat reply and `GET /api/quota`; cron job script + docs. Hub shows two progress bars with reset times. Catalog numbers updated and the boundary check (C1) taught the new fields. | `org_store`, gateway, `scripts/quota_rollover.py`, `apps/public-hub/src/lib/catalog.ts`, `scripts/check_domain_boundary.py` | tests at window edges (14:59:59 / 15:00:00 Bangkok, DST-free), missed-cron case, refund on failure |
| F4 | **Middleware split**: L1–L3 as small functions (authn, rate limit, quota) called in order by every `/api/*` route; bounded worker pool; per-key token bucket; fair queue. Built as `lca_core/middleware.py` (`TokenBuckets`, `FairSlots`, `BoundedWorkersMixIn`; the server class itself lives in the gateway, `lca_core` never serves) and `scripts/load_test_gateway.py`. | gateway, new `lca_core/middleware.py` | load test (locust or a stdlib script) with 50 parallel callers: no thread blow-up, RSS under the 512 MB limit, fair order |
| F5 🚧 | **Developer login** (built first: `app/webauthn.py`, `app/dev_store.py` on `data/dev.db`, gateway `/api/dev/*`, hub `#/dev`; enrolment = account password + one-time operator code + key touch; 12 h bearer sessions, sign counter checked). Then **unified auth** (4.1 A, with the developer login of 4.4: hardware key / passkey, data in `data/dev.db`): `/auth/*`, `sessions` table (persist across restarts), `/api/me`. | gateway, `org_store`, hub `coreApi.ts`, `AccessPanel` | login once → Workspace and Console both work; logout and key revoke take effect on the next request |
| F6 | **Key management API** for logged-in users: list / create (full key shown once) / revoke own keys; admin scope for others. Hub Console switches `keyVault` from browser-only to this API (adapter already shaped for it). | gateway `/api/keys*`, `apps/public-hub/src/lib/keyVault.ts` | create → use → revoke round trip; revoked key gets 401 at once |
| F7 | **Edge**: Cloudflare rate rule on `/api/chat`, Access bypass list updated for `/auth/*` and `/api/me` (operator steps, exact copy-paste), `check_edge.py` extended | `deploy/cloudflare/ZERO_TRUST.md`, `scripts/check_edge.py` | `check_edge.py` all green |
| F8 | (later) more inference: second node via `cluster_router` or a cloud provider for paid keys | `app/cluster_router.py` | only when hardware/budget exists |

Every phase: `python3 -m unittest discover -s tests`, `python3 scripts/check_domain_boundary.py`, hub
`npm run typecheck && npm run lint && npm test` when the hub changes, and `bash scripts/smoke_core_image.sh` for
anything under `deploy/core`. Data safety: every schema step is a numbered migration with a backup before it runs;
`org.json` is imported, renamed to `org.json.migrated`, never deleted; rollback = previous image + the backup.

## 4. Decisions needed before F1

### 4.1 Unified auth (changes Access Key auth: CLAUDE.md asks for 3 options)

| | Option | How | For | Against |
|---|---|---|---|---|
| **A (recommended)** | Core-issued session token | Login on `core.lcacode.com/auth` (Google sign-in that already exists, or username + password from `org_store`). Core redirects back to `lcacode.com/#/auth` with a one-time code; the hub swaps it via `coreApi` for an opaque session token (stored hashed in `sessions`, 12 h, revocable), sent as `Bearer`. Access Keys keep working for scripts. | One login for Workspace + Console; no cross-site cookies (works with today's CORS rule "header only"); revocable; survives restarts | New `/auth/*` + `sessions` table; Access bypass list grows by 2 paths |
| B | Cloudflare Access as the login for everyone | Put `/api/*` behind Access with Google; hub calls with `credentials: include` | Login handled by Cloudflare | Needs cross-site cookies (breaks the "never send cookies" rule A4 and the boundary check), Zero Trust seat limits, hub can't show friendly errors |
| C | Access Key only (today + Console) | Keep pasting keys; Console stays browser-only | No auth change | Not unified; keys copied around; no real key management |

### 4.2 Database

| | Option | For | Against |
|---|---|---|---|
| **A (recommended)** | SQLite WAL in `data/lca.db`, one writer thread, reuse `wip/sqlite-org-store` | Zero extra RAM/process on a 5 GB WSL; already migration-managed; enough for thousands of keys and far more writes than the CPU can produce chats | One machine only (fine until F8) |
| B | PostgreSQL container + connection pool | Real multi-node, row locks | +150–300 MB RAM, new container in compose (3-option rule), backups and upgrades to run; overkill while inference is 1 slot |
| C | Keep `org.json`, add in-memory cache | Smallest change | Does not fix A1/A2; cache + file = two truths |

### 4.3 Decisions taken (2026-12-06)
Auth **A**, database **A**, time zone **Asia/Bangkok** everywhere, existing keys start a **fresh window** on the
switch day, quota model = Hybrid Dual-Window (section 5). Changing from "100 requests/day" changes what the hub and
`docs/USAGE_BILLING.md` promise, so F3 updates both and the catalog check in the same PR.

### 4.4 Developer login (decided 2026-12-06, built in F5)

The owner chose a **hardware security key or passkey** (WebAuthn: a Titan-style USB/NFC key, or a passkey on the
phone) as the developer login, over password + 6-digit TOTP (hub login page) and password + TOTP behind
Cloudflare Access. Developer accounts, their WebAuthn credentials (public keys only), sessions and the keys they
create live in a **separate SQLite file `data/dev.db`** on the core (not on lcacode.com, which stays static files).
Access Keys keep working for scripts. Order: F4 middleware first, as planned.

## 5. Hybrid Dual-Window Quota (F3)

Two token windows checked together, plus a request cap on free, so one person cannot hold the single CPU slot
and everyone sees exactly where they stand. Tokens = `prompt_eval_count + eval_count` reported by Ollama
(parser in `app/providers/ollama.py`).

| Limit | Free | Paid | Resets |
|---|---|---|---|
| Burst window | 15,000 tokens / 5 h | 200,000 tokens / 5 h | 5 h after the window's **first request** |
| Weekly window | 50,000 tokens / week | 1,000,000 tokens / week | every **Wednesday 15:00 Asia/Bangkok** (= Wed 08:00 UTC) |
| Spam cap | 100 requests / day | none | 00:00 Asia/Bangkok |

Rules:
- **Burst window (session-anchored).** A key has no burst window until it sends a request; that request opens one
  (`burst_start = now`, ends `burst_start + 5 h`). Requests inside it add to the same total. After it ends, the next
  request opens a new one. Full window → 429 `quota_burst` with `resets_at` = window end.
- **Weekly window (lazy).** `week_id` = the most recent Wednesday 15:00 Bangkok at or before now. A row with an older
  `week_id` counts as zero, so the reset is right even if the PC was off at 15:00. Full → 429 `quota_weekly` with
  `resets_at` = next Wednesday 15:00 Bangkok.
- **A request must fit both windows.** Reserve `estimate = prompt_tokens_estimate + max_tokens` in both; if either
  would overflow, reject before the model runs. After the answer, settle both to the real count and release the
  difference. Model failure, busy, or caller gone: release the whole reservation (today's refund, in tokens).
  A real count above the estimate is still recorded (the window may end slightly over 100%; next request is refused).
- **Day cap (free).** The existing `used_today` counter, but the day is Asia/Bangkok, not UTC.
- **Cron.** `scripts/quota_rollover.py`, scheduled Wednesday 15:00 Asia/Bangkok (WSL cron or the watchdog loop): close
  the finished week into `usage_events` summaries, prune burst/week rows older than 8 weeks, log one line. Missing a
  run changes nothing for users.
- **Switch day.** Existing keys get fresh burst and weekly windows when F3 deploys (no carry-over).

Quota telemetry (no secrets, only the caller's own key):
- Every `/api/chat` reply gains `quota`; `GET /api/quota` returns the same for the key in the header:

```json
{"quota": {
  "burst":  {"used": 4200,  "limit": 15000, "percent": 28, "resets_at": "2026-12-06T19:12:00+07:00"},
  "weekly": {"used": 18300, "limit": 50000, "percent": 37, "resets_at": "2026-12-09T15:00:00+07:00"},
  "daily_requests": {"used": 12, "limit": 100, "resets_at": "2026-12-07T00:00:00+07:00"},
  "blocked_by": null}}
```

`blocked_by` is `"burst" | "weekly" | "daily_requests" | null`. A 429 carries the same object, so the hub can say
"ใช้ครบโควตา 5 ชั่วโมงแล้ว ปลดล็อก 19:12 น." The hub shows two progress bars (5 h and weekly) in the Workspace
sidebar and the Console overview; it calls the endpoint only through `coreApi.ts`.

Tests in F3: window edges (Wed 14:59:59 / 15:00:00 Bangkok), burst opening/closing exactly at 5 h, both windows
full in either order, settle above/below estimate, refund on failure, PC-off-across-reset, Bangkok midnight for the
day cap, paid has no day cap, and the boundary check's catalog numbers.

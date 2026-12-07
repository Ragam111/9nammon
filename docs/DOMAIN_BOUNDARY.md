# Domain A / Domain B boundary

This document maps the LCA Enterprise Architecture Blueprint onto this repository. It
records what exists, what this change added, and what is still open. No existing file
was moved: the split is enforced by a check, not by a big-bang reshuffle.

## The two domains

| | Domain A: public hub | Domain B: LCA core |
|---|---|---|
| What | Overview, feature matrix, pricing, Access Key request | The product: chat, agents, cluster, gateway |
| Where | `apps/public-hub/` (React 19 + Vite + Tailwind 4, static build), served from Plesk at `lcacode.com` | `server.py`, `lca_core/`, `app/`, `org_store.py`, `local_dashboard/`, `apps/backend-frontend/` |
| Talks to | The external subscription API (`VITE_SUBSCRIPTION_API_URL`), and the gated gateway through `coreApi.ts` only | Local nodes, Ollama, Cloudflare Tunnel (`core.lcacode.com`) |
| Holds state | No cookies (`credentials: "omit"`). The workspace keeps the key and chat history in the visitor's own browser storage only | Users, keys, sessions, usage, workspaces |
| Entry rule | Open to everyone | Every route except `/auth/google` needs an Access Key (`lca_core/access_gate.py`) |

Two links between them, both deliberate:

1. A plain `<a href>` to `VITE_CORE_APP_URL` (the full app).
2. The workspace at `lcacode.com/#/new` (authorized bridge, rule A4). `src/lib/coreApi.ts` is
   the only file that calls Domain B: `GET /api/whoami` and `POST /api/chat` on the gated gateway
   at `VITE_CORE_API_URL`, with the key in the `Authorization` header and no cookies. The
   gateway accepts these browser calls only from `LCA_CORS_ORIGINS`. The key is kept in this
   tab (sessionStorage), or on the device if the person ticks "Remember"; it never reaches the
   hub's host. No shared code or shared session.

### How the split is enforced

`scripts/check_domain_boundary.py` runs in CI (`ci.yml`, job `test`) and in the unit
suite (`tests/test_domain_boundary.py`):

| Rule | Fails when |
|---|---|
| A1 | A Domain A import resolves outside `apps/public-hub/` |
| A2 | Domain A names a core host:port (`:8420`, `:8421`, `:11434`, `:8000`...), `lca_core`, a core `.py` file, or a relative `/api/` path |
| B1 | Any Domain B Python file mentions `public-hub` / `public_hub` |
| A3 | Domain A (source, `nginx.conf`, `Dockerfile`, any `.env*`) contains a private key, a database or queue DSN, an RFC 1918 IP, a literal Access Key, or a `VITE_*` variable named like a secret. The report names the line, never its content |
| A4 | A Domain A file other than `src/lib/coreApi.ts` contains an `/api/` path; any Domain A file sends cookies (`credentials: "include"`) or touches `document.cookie`; or `coreApi.ts` reads browser storage or does not send `credentials: "omit"` |
| C1 | The tier limits or unit prices on the pricing page drift from `org_store.TIER_DAILY_LIMIT` / `app/usage_store.TIER_UNIT_PRICE` |

Run it locally:

```bash
python scripts/check_domain_boundary.py
```

## The 10 layers

Status: **exists** = in the repo and tested; **added** = this change; **open** = not built.

| # | Layer | Where it lives | Status |
|---|---|---|---|
| 1 | Public SaaS perimeter | `apps/public-hub/` | **added**. Needs a real subscription API to issue keys (see Open work) |
| 2 | Access Key handshake + Cloudflare gateway | `lca_gateway.handle` (gate then `dispatch`), `lca_core/access_gate.py` (key check), `org_store.verify_api_key` (key store), `app/key_issuance.py` (HMAC-signed issuance for the subscription service), `app/cloud_tunnel.py` (tunnel) | Gate, gateway wrapper and signed issuance **added**. A reference PC gateway that uses them is in `deploy/gateway/app_server.example.py`: browser `/access` sessions, bearer keys for scripts, `POST /api/keys/issue`. It is copied to `app_server.py` on the PC. Issuance stays off until `LCA_ISSUANCE_SECRET` (32+ chars) is set |
| 3 | Node telemetry + gateway orchestration | `lca_core/router.py` (`cluster_status`), `app/cluster_router.py`, `app/cluster_sync.py`, `app/cluster_forward.py`, `app/lan_discovery.py` | exists |
| 4 | Model selection + parameters | `app/providers/registry.py`, `app/model_backend.py`, `app/connections.py`, `app/tier_params.py` | exists. Tier check **added** (`validate_params`: free caps max_tokens 2048 / num_ctx 8192, paid 8192 / 32768, unknown params rejected); not yet called from `server.py` chat handlers |
| 5 | Isolated workspace | `app/agent/tools.py` (`Sandbox`, path-confined), `app/folder_trust.py` | Directory isolation exists. Per-session containers are **open** |
| 6 | Automated pipeline | `legacy/autopilot/autopilot_loop.py`, `app/job_queue.py`, `app/agent/worker.py`, `app/agent/approvals.py` | exists. Approvals stay on purpose: risky tool calls still wait for a person |
| 7 | RAG + context | `lca_core/rag.py` (`RagIndex`, `index_directory`), `app/context_manager.py`, `app/chat_search.py` | Lexical BM25 retrieval **added** (stdlib, code-aware tokenizer, no vector DB), with a query cache, token-budgeted `context()`, incremental re-indexing and line chunks. Used by the swarm loop's Prompt Engineer and, when `CHAT_RAG_ENABLED` is on, by every chat turn (`app/chat_rag.py`). Embedding-based retrieval is **open** |
| 8 | Security, logging, RBAC | `org_store.py` (roles USER/ADMIN/CEO), `app/secret_store.py`, `lca_core/security.py`, `lca_core/logs.py` | exists |
| 9 | CI/CD | `.github/workflows/ci.yml`, `build-exe.yml` | exists; this change adds the boundary check and the `public-hub` job |
| 10 | Telemetry + feedback | `swarm_telemetry/` (agent token ledger, governance findings, `docs/SWARM_TELEMETRY.md`), `app/usage_store.py`, `app/stats_store.py`, `app/agent_eval.py` | Ledger, budget checks, hard/soft halting and constraints carried between runs **added**. Writes and commands still wait for a person at `/dev` |

## Wiring the gate into the gateway (Layer 2)

The gateway on the PC owns its request loop. Add the gate before `dispatch`:

```python
from lca_core.access_gate import AccessGate
from lca_core.routes import dispatch
import org_store

gate = AccessGate(lambda raw: org_store.verify_api_key(PROJECT_ROOT, raw))

def handle(method, path, headers, ctx):
    decision = gate.check(headers, path)
    if not decision.allowed:
        return decision.response()          # 401 / 403 / 503, no key echoed
    return dispatch(method, path, ..., ctx)
```

Clients send `Authorization: Bearer lca_f_...` (or `X-LCA-Access-Key`). Malformed keys
are refused before the key store is touched. A broken key store returns 503 (fail closed).

## Retrieved code in chat (Layer 7)

`app/chat_rag.py` finds the code that best matches the user's last message and adds it to the prompt as one extra system message. It covers `/api/chat`, `/api/chat/stream` and saved conversations (including regenerate and compare). It is off by default, because anyone with an Access Key on `core.lcacode.com` would see excerpts of the indexed folder.

| Key (`config.json` or env) | Default | Meaning |
|---|---|---|
| `CHAT_RAG_ENABLED` | off | `1`, `true` or `yes` turns it on |
| `CHAT_RAG_ROOT` | project root | folder to index |
| `CHAT_RAG_BUDGET` | 600 | tokens of excerpts per turn; never more than 15% of `num_ctx`, never more than 4000 |

- Not indexed: everything `app/context_manager.py` ignores (its defaults plus the folder's `.lcaignore`), and `.env*`, keys, certificates, databases, logs and `app_server.py`.
- Guests never get retrieved code. A client can skip it for one request with `"rag": false`.
- The index is rebuilt in memory at most every 30 s, and only changed files are re-read. If retrieval fails, the turn goes out without it.

## Open work by stream

**Frontend (Domain A)**
- Pick and connect the subscription service; set `VITE_SUBSCRIPTION_API_URL`.
- Hosting for the static build (`npm run build` → `apps/public-hub/dist/`).
- Thai copy: the core UI is Thai-first; the hub is English-only today.

**Backend (Domain B)**
- Copy `deploy/gateway/app_server.example.py` to `app_server.py` on the PC (it already calls the gate).
- The subscription service needs a way to mint keys; today only an ADMIN can call `org_store.create_api_key`. Decide whether it calls an admin endpoint on the core or the core pulls approved requests.
- Check model parameters against the key's tier (Layer 4).

**DevOps / SecOps**
- Templates are in `deploy/` (see `deploy/README.md`): `apps/public-hub/Dockerfile` + `nginx.conf` (static, unprivileged nginx, CSP) `deploy/cloudflared/config.example.yml`, and the Cloudflare edge rules in `deploy/cloudflare/ZERO_TRUST.md`.
- The tunnel template publishes only the gated gateway (`127.0.0.1:8421`) with a 404 catch-all. Do not add rules for `:8420` or `:11434`. Run it only after the gateway calls `AccessGate.check`.
- Still open: a real hosting target for the hub, a filled tunnel config on the PC, and an image-publish CI step.
- Payment is not live (`docs/USAGE_BILLING.md`); the hub says so in its footer. Remove that line once billing ships.
- Per-session container isolation (Layer 5), if directory isolation is not enough.

# Swarm telemetry (Layer 10)

Token ledger and budget checks for the three-agent loop: Prompt Engineer, Architect, Governance.

```bash
python -m swarm_telemetry --sync --port 3000
```

- Listens on `127.0.0.1` only. Any other `--host` exits with code 2.
- Stores events in SQLite at `%LOCALAPPDATA%\LocalCodeAssistant\swarm_telemetry.db`, or `~/.local/share/...` on Linux. Change it with `--db`.
- `--sync` writes every event to disk before replying (`PRAGMA synchronous=FULL`).
- If `SWARM_TELEMETRY_TOKEN` is set, every route except `/healthz` needs `Authorization: Bearer <token>`.

## Log an agent call

```bash
curl -s -X POST http://127.0.0.1:3000/api/logs -H 'Content-Type: application/json' \
  -d '{"agent":"architect","domain":"B","provider":"anthropic","model":"claude-sonnet-5-5","tokens_in":4200,"tokens_out":900,"latency_ms":3100,"cycle":"c42"}'
```

| Field | Required | Notes |
|---|---|---|
| `agent` | yes | up to 64 characters |
| `tokens_in`, `tokens_out` | yes | integer counts reported by the provider |
| `provider`, `model` | no | used for the USD estimate from `app/providers/pricing.py` |
| `domain` | no | `A` or `B` |
| `cycle` | no | groups the calls in one loop iteration |
| `latency_ms` | no | |
| `ok` | no | `false` marks a failed call |

Each event also stores a CPU and RAM reading. That reading is taken without blocking, through psutil.

## Read it back

| Route | Returns |
|---|---|
| `GET /api/logs?limit=N` | the newest events first |
| `GET /api/summary?since=<unix>&cycle=<id>` | totals per agent and overall |
| `GET /api/governance?cycle=<id>` | the summary, the budget, and `findings`. Add `&record=1` to keep the verdict for the next run |
| `GET /api/constraints?max_age=<seconds>` | the directives from the latest kept verdict (default 24 h). Empty once a cycle comes back clean |
| `GET /api/hw` | a live hardware snapshot from `app/hw_meter.py` |

Each finding has a `directive`, which the orchestrator passes to the Prompt Engineer before the next cycle, and a `severity`. The defaults are in `swarm_telemetry/governance.py` (`Budget`):

| Check | Default | Severity |
|---|---|---|
| Tokens in one cycle | 200,000 | hard |
| USD in the window | 5.00 | hard |
| Failure rate per agent | 20% | hard |
| Peak RAM | 90% | hard |
| Input-to-output token ratio per agent (prompt bloat) | 20 | soft |
| Average latency per agent | 120 s | soft |

A **hard** finding stops the loop at once. A **soft** one becomes a constraint, and only stops the loop if findings keep coming for `--halt-after` rounds.

## Limits

- USD figures are estimates (`authoritative` is false in `pricing.py`). A model with no price row is logged but left unpriced, and `usd_complete` is then false.
- Telemetry is separate from billing: `usage_store` still meters Access Key usage.
- The daemon only records and judges. It does not run agents or change prompts.

## The tri-agent loop

```bash
python -m swarm_telemetry.loop --domain B --workspace lca_core \
  --objective "Make RagIndex.query faster on 5,000 files" \
  --provider ollama --model qwen2.5-coder:1.5b --rounds 3
```

Each round:

1. **Prompt Engineer** compresses the objective, plus the last round's governance directives, into one task spec of at most 150 words. With `--rag-budget N` (default 400, 0 turns it off), it also gets the best-matching code excerpts from the workspace (`lca_core/rag.py`, one excerpt per file, at most N tokens), so the spec names exact files and the Engineer spends fewer steps looking.
2. **Engineer** runs `app/agent/core.run` in a sandbox confined to `--workspace`.
   - It can read files and list folders directly.
   - File writes and commands are only *proposed*. They wait at `/dev` until a person approves them, as the rest of LCA already does.
3. **Governance** reads `/api/governance` for the round, and the daemon keeps the verdict. Each finding's directive becomes a constraint for the next Prompt Engineer call.

Before round 1, the loop loads the directives of the last kept verdict from `/api/constraints`. So a run that halted on a budget breach starts the next run with its corrections. `--fresh` skips this. The report lists them under `carried_constraints`.

If a round raises (a model error, a bad tool result), the loop records the error type, adds a "check state, take a smaller step" constraint, and tries the next round. Errors count toward `--halt-after` like findings do.

The loop stops on the first of these:

| Result | Meaning | Exit code |
|---|---|---|
| `done` | the Engineer finished and Governance found nothing | 0 |
| `max_rounds` | `--rounds` used up (20 at most) | 0 |
| `halted` | a hard finding, or soft findings or errors `--halt-after` rounds in a row (default 2) | 1 |
| `telemetry_down` | the daemon could not be reached (before round 1: no model was called) | 1 |

Notes:

- If the daemon isn't running, the loop starts it on `127.0.0.1`.
- With `--provider ollama`, the loop checks that the model is installed before round 1. If it isn't, it exits with code 2 and prints the `ollama pull` command and the models you do have.
- A telemetry URL that isn't on loopback is refused.
- Domain A runs must use a workspace inside the public-site folder. Domain B runs must use a folder inside the repo, outside it, and not the repo root, because the root would let the sandbox read Domain A.
- Model calls go through `app/providers`, so API keys come from LCA's existing secret store. Ollama needs no key.

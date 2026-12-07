# Agent Ops Dashboard

A local page for the operator: what the agent did, which checks pass, what waits for your
approval, and the plan. It is **not** part of the product. Nothing in `apps/` or `deploy/`
uses it, no image contains it, and it is never put behind the tunnel.

```bash
python3 tools/agent-dashboard/server.py        # then open http://127.0.0.1:8430
```

Python 3.10+ standard library only; no install. From Windows, run it in WSL and open the
URL in your Windows browser (WSL forwards `127.0.0.1`).

## Panels

| Panel | What it shows | Where it comes from |
|---|---|---|
| One-Plan | Goal, milestones L0–L3, today's tasks with a **run** button for each check | `plan.json` (committed; edit it to change the plan) |
| Checks | Edge (hub / core / all), domain boundary, unit tests, pod status, image smoke test, each with its last result and output | fixed list in `server.py` |
| Approval queue | State-changing actions: pull main, build the hub zip, deploy the core pod. Nothing runs until you click **approve** | `state/queue.json` |
| Activity | Everything the dashboard, the agent and you did, newest first | `state/activity.jsonl` |
| Repository | Branch, last 10 commits, uncommitted files | `git` |
| GitHub Actions | Latest workflow runs | public GitHub API, no token |
| Config & flags | Safe toggles; which keys `deploy/core/.env` sets (**set/empty only, never the value**) | `state/flags.json`, `deploy/core/.env` |

`state/` is git-ignored. Delete it to start fresh.

## The agent writes to it

```bash
python3 tools/agent-dashboard/log_event.py --kind edit "deploy/core/compose.yml: pin cloudflared"
python3 tools/agent-dashboard/log_event.py --queue build_hub "hub copy changed on main"
```

`--queue` only adds the action to the queue; you still approve it in the page.

## Safety

- Listens on `127.0.0.1` only; any other `--host` is refused. Requests with a Host header
  other than `127.0.0.1`/`localhost` are refused, which blocks DNS-rebinding tricks.
- Every button sends a per-process token and must come from the dashboard's own origin, so
  another site open in your browser cannot press them.
- It runs only the commands listed in `CHECKS` and `ACTIONS` in `server.py`. No free-form
  commands, no shell.
- **Deploy core pod** is high risk: it can be queued only after you turn on
  *Allow high-risk actions*, and approving asks once more.
- All command output, notes and log text go through `redact()` (tokens, keys, passwords,
  JWTs, connection strings, long random strings) before they are stored or shown. Still:
  never paste a secret into a note.
- Things only you can do (Cloudflare and Plesk dashboards, typing a token into
  `deploy/core/.env`) stay in the One-Plan as **operator** tasks. The dashboard never asks
  for them.

## Agent HQ (`/hq`)

Open `http://127.0.0.1:8430/hq`. 14 original role agents work in four departments:
Infrastructure, Software Development and Operations (3 each), and the Data Center Unit
(2 Architect Engineers, 3 Senior Software Engineers).

- **One process per department.** The dashboard starts `hq_worker.py --dept <id>` for each
  department you start. A worker opens only its own `state/hq/<dept>/<dept>.db`. The
  dashboard never opens these databases: it drops tasks into `state/hq/<dept>/inbox/`, writes
  `control.json` (pause) or `stop`, and reads `status.json`.
- **Fixed task kinds** (`hq_roster.TASK_KINDS`): `.env` template, JSON config, PowerShell
  receiver template, status report, LAN payload. They only write files under
  `state/hq/templates/<dept>/` (variable **names** only, with copy-paste deploy steps) or
  `state/hq/dcu/outbox/latest.json`. No task runs a command.
- **Local model (optional).** With the *Agent HQ: local-model note* flag on, status reports
  get a short note from Ollama on a loopback URL (`HQ_OLLAMA_URL`, default
  `http://127.0.0.1:11434`), `qwen2.5-coder:1.5b` or `0.5b` only, one call at a time across
  all departments (`state/hq/llm.lock`).
- **3D / 2D.** 3D uses Three.js r160, vendored in `vendor/` (MIT, `vendor/three.LICENSE`), so
  the page keeps `script-src 'self'` and needs no CDN. *Auto* switches to 2D when WebGL is
  missing or the 3D view stays under 20 FPS for 3 seconds; the *3D* / *2D* buttons force one
  (remembered in this browser).
- **LAN sync** to the i5-7400 is an approval-queue action (`lan_sync`), available only after
  you turn on *Allow LAN sync*. It runs `lan_send.py`, which signs the Data Center Unit's
  payload with HMAC and POSTs it to the PowerShell receiver. Setup and firewall steps:
  `deploy/lan/README.md`.

HTTP API (same token, Origin and Host checks as every other POST):

| Method | Path | Does |
|---|---|---|
| GET | `/api/hq` | departments, agents, task kinds, templates, last payload |
| POST | `/api/hq/<dept\|all>/start` · `stop` · `toggle` | start / stop the process, pause / resume |
| POST | `/api/hq/<dept>/dispatch` `{kind, note}` | queue a task for that department |
| GET | `/api/hq/template?dept=&name=` | a generated template (redacted) |
| GET | `/api/hq/lan-preview` | what LAN sync would send (key shown as set/missing only) |
| POST | `/api/hq/lan-sync` | add LAN sync to the approval queue |

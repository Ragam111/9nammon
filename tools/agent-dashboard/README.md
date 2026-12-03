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

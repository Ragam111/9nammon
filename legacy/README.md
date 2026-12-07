# legacy/

Scripts moved out of the repo root because nothing in the product imports or launches them.
They still work from here; nothing was deleted. History: `git log --follow legacy/<file>`.

| File | Was | Run it now with |
|---|---|---|
| `agents_team.py` | PM/dev/qa/ops task queue experiment | `python legacy/agents_team.py status`. Its queue is now `legacy/state/`; to keep an old root `state/` queue, set `AGENTS_STATE=state` |
| `autopilot/autopilot_loop.py` + `autopilot_jobs.json` | every-2-hours job runner | `python legacy/autopilot/autopilot_loop.py --list`. Jobs run with `legacy/autopilot/` as their folder; logs go to `legacy/autopilot/logs/` |
| `autopilot/sim_customers.py` | creates and deletes test tenants (old Postgres stack) | only against a test database: `python legacy/autopilot/sim_customers.py` |
| `fake_ollama.py` | fake `/api/chat` for dry runs | `uvicorn --app-dir legacy fake_ollama:app --port 11434` |
| `README_DEPLOYMENT.md` | old Windows dashboard guide | superseded by `deploy/README.md` and `docs/REPO_MAP.md` |
| `_.env.example` | older copy of `.env.example` (fewer variables) | use the root `.env.example` |

**Windows Task Scheduler:** if a scheduled task runs `autopilot_loop.py` from the repo root, point it at
`legacy\autopilot\autopilot_loop.py` (check with `schtasks /query /fo LIST | findstr /i autopilot`).

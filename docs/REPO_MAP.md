# Repo map and how each part ships

One page: what lives where, what runs where, and the one command that deploys it.
Rules for changing any of it are in `CLAUDE.md`; the domain split is in `docs/DOMAIN_BOUNDARY.md`.

## The three things that run in production

| Part | Code | Runs on | Deploy | Check |
|---|---|---|---|---|
| **Public hub** (lcacode.com) | `apps/public-hub/` (React, static files only) | HostAtom Plesk `httpdocs` | `bash scripts/build_public_hub.sh`, upload the zip; or the "Deploy public hub" workflow (FTPS, needs approval) | `python3 scripts/check_edge.py --only hub` |
| **Core gateway** (core.lcacode.com) | `deploy/gateway/app_server.example.py`, `app/`, `lca_core/`, `org_store.py` | the owner's PC: WSL2 + Docker pod `deploy/core/compose.yml` (core + Cloudflare tunnel + optional Ollama), `127.0.0.1:8421`, no open ports | `bash scripts/deploy_core.sh --yes` (build, smoke test, restart, roll back if unhealthy) | `python3 scripts/check_edge.py --only core` |
| **Edge** | `deploy/cloudflare/ZERO_TRUST.md` | Cloudflare (DNS, tunnel, WAF, Access) | by hand in the Cloudflare dashboard (operator only) | `python3 scripts/check_edge.py` |

Data (users, keys, quota, developer keys) is SQLite on the core host: `data/lca.db` and
`data/dev.db`. Back it up with `bash scripts/backup_data.sh --upload` (`deploy/BACKUP.md`).
Secrets live only in `.env` files on the host, `~/.config/lca/backup.env`, GitHub secrets and
Cloudflare; never in Git (CI runs `scripts/scan_secrets.py`).

## Desktop app (Windows)

| Path | What |
|---|---|
| `lca_app.py`, `local_coder.py`, `lca_gateway.py` | the app, the coding CLI, the local gateway |
| `installer_gui.py`, `install.bat`, `install.ps1`, `update.ps1` | installer and updater |
| `lca.bat`, `start-lca.bat`, `lca-desktop.bat`, `lca-tray.bat`, `lca-tray.ps1` | launchers (the installer and docs point at these names, so they stay in the root) |
| `.github/workflows/build-exe.yml` | builds the `.exe` releases from a tag |
| `local_dashboard/`, `sysmanager/` | the local dashboard and the hardware/resource manager |

## Folders

| Folder | What |
|---|---|
| `app/` | shared Python: stores (`org_store`, `dev_store`, `db` + `migrations/`), model backend, WebAuthn, backups, agents |
| `lca_core/` | core library (middleware, quota); never opens a socket itself |
| `apps/` | `public-hub` (Domain A) and older/side apps (`backend-frontend`, `agent-duo`, ...) |
| `deploy/` | `core/` pod, `gateway/`, `cloudflare/`, `BACKUP.md`, `CICD.md`, `README.md` |
| `scripts/` | deploy, build, smoke test, edge check, backup, dependency audit, secret scan |
| `tests/` | `python3 -m unittest discover -s tests` (the "done" gate) |
| `tools/agent-dashboard/` | operator dashboard on `127.0.0.1:8430` (not part of the product) |
| `docs/` | design and ops docs; `docs/research/` holds background notes |
| `sessions/` | recorded studio sessions linked from `docs/WEB_STUDIO_LAUNCH.md` |
| `legacy/` | scripts kept for reference, not used by the product (see `legacy/README.md`) |
| `docker-compose.yml`, `Dockerfile`, `initdb/`, `schema.sql`, `main.py`, `server.py` | the older Postgres + FastAPI stack; a different stack from `deploy/core` |

## Done means

```bash
python3 -m unittest discover -s tests
```

```bash
python3 scripts/check_domain_boundary.py
```

```bash
python3 scripts/scan_secrets.py
```

and, for changes under `deploy/core`, `bash scripts/smoke_core_image.sh`.

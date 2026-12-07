# Backup, restore and dependency audit

What needs a backup, and where it goes:

| What | Where it lives | Backup |
|---|---|---|
| Source code, docs, scripts | GitHub (`Ragam111/9nammon`) | Git itself. Never copy source to the web host. |
| Users, Access Keys (hashed), quota, usage | `data/lca.db` on the core host | `scripts/backup_data.sh` (this page) |
| Developer hardware keys, sessions (hashed) | `data/dev.db` on the core host | same file as above |
| Secrets (`.env`, `TUNNEL_TOKEN`, FTP password, backup passphrase) | your password manager | by hand; never in a backup file, Git or chat |
| Ollama models | Docker volume | none needed: `ollama pull` again |

## 1. One-time setup (on the core host, WSL)

```bash
mkdir -p ~/.config/lca && touch ~/.config/lca/backup.env && chmod 600 ~/.config/lca/backup.env
```

```bash
nano ~/.config/lca/backup.env
```

Put these names in it, with your own values (the script refuses the file unless it is `chmod 600`):

```
LCA_BACKUP_PASSPHRASE=...        # 12+ characters; keep a copy in your password manager
PLESK_FTP_HOST=...               # only for --upload
PLESK_FTP_USER=...
PLESK_FTP_PASSWORD=...
# LCA_BACKUP_FTP_DIR=private/lca-backups   (default)
```

**Lose the passphrase and the backups cannot be opened.** Nobody can recover it.

On HostAtom (Plesk > Files), check that `private/` sits **beside** `httpdocs`, not inside it:
files there are not served on the web. The script refuses any remote folder under
`httpdocs`, `httpsdocs`, `public_html` or `www`.

## 2. Make a backup

```bash
cd ~/9nammon-git && bash scripts/backup_data.sh
```

```bash
cd ~/9nammon-git && bash scripts/backup_data.sh --upload
```

It takes an online snapshot (safe while the gateway runs), encrypts it
(AES-256-GCM, key from the passphrase via scrypt) and writes
`deploy/core/data/backups/lca-backup-YYYYMMDD-HHMMSS.lcabak` (mode 600). The newest 14 stay
locally (`LCA_BACKUP_KEEP`). `--upload` also copies the new file to HostAtom over FTPS.
The upload uses `curl` (explicit FTPS, certificate checked); the login is passed in a temporary
file readable only by you, so spaces, commas or quotes in it are fine.
`PLESK_FTP_USER` / `PLESK_FTP_PASSWORD` are the **FTP account** of the subscription
(Plesk > Websites & Domains > FTP Access, or the system user in Hosting Settings), not the
Plesk panel login. `PLESK_FTP_HOST` is a plain host name (for example the server name shown in
Plesk), with no `ftp://` and no path. `530` means the user or password is wrong.

Daily at 03:17 (cron runs without a terminal, so the passphrase must be in `backup.env`):

```bash
( crontab -l 2>/dev/null; echo '17 3 * * * cd $HOME/9nammon-git && bash scripts/backup_data.sh --upload >> $HOME/.config/lca/backup.log 2>&1' ) | crontab -
```

## 3. Check a backup (do this once a month)

```bash
cd ~/9nammon-git/deploy/core && docker compose exec core python -m app.backup verify /data/backups/<file>.lcabak
```

It decrypts in memory, checks each file's sha256 and SQLite `integrity_check`, and writes nothing.

## 4. Restore

`restore` only writes into a new, empty folder; it refuses the live `data/` folder.

```bash
cd ~/9nammon-git/deploy/core && docker compose exec core python -m app.backup restore /data/backups/<file>.lcabak --out /data/restore-$(date +%Y%m%d)
```

Then swap the files in by hand, with the gateway stopped, keeping the current ones:

```bash
docker compose stop core
```

```bash
mv data/data/lca.db data/data/lca.db.before-restore && rm -f data/data/lca.db-wal data/data/lca.db-shm
```

```bash
cp data/restore-YYYYMMDD/lca.db data/data/lca.db && docker compose start core
```

(Same for `dev.db` if needed.) Check with `curl -s http://127.0.0.1:8421/healthz` from inside the pod,
or `python3 scripts/check_edge.py`.

## 5. Dependency audit (before moving to a new server)

```bash
cd ~/9nammon-git && python3 scripts/audit_deps.py --out reports/deps-$(hostname).md
```

Lists tool versions (python, git, docker, compose, node, npm, lftp, sqlite3, ollama), host
Python packages against `requirements.txt`, the hub's npm packages against `package.json`,
and the core pod's images. It prints versions only. On the new server:
`pip install -r requirements.txt`, `npm ci` in `apps/public-hub`, `bash scripts/deploy_core.sh`.
The core image pins its own packages in `deploy/core/Dockerfile`.

## 6. Secret scan

```bash
python3 scripts/scan_secrets.py
```

Runs in CI on every push. It fails on Access Keys, developer session tokens, private keys,
GitHub/AWS/Slack/Cloudflare/API tokens, and on tracked `.env`, `.db`, `.pem`, `.key`,
`.lcabak` or `org.json` files. It prints `file:line` and the kind, never the value.
If it ever finds a real secret: rotate it first (the old value is in Git history), then remove it.

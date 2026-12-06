#!/usr/bin/env bash
# Encrypted backup of the core's data (data/lca.db + data/dev.db), optionally copied off-site
# to HostAtom over FTPS, into a folder that is NOT the public web root.
#
#   bash scripts/backup_data.sh              # snapshot + encrypt into $LCA_DATA_DIR/backups
#   bash scripts/backup_data.sh --upload     # ...then copy the new file to HostAtom
#
# Settings come from the environment, or from ~/.config/lca/backup.env (chmod 600), which
# this script reads if it exists. Names only; the values never appear in output:
#   LCA_BACKUP_PASSPHRASE   encrypts the backup (no prompt when set; needed for cron)
#   PLESK_FTP_HOST, PLESK_FTP_USER, PLESK_FTP_PASSWORD   for --upload (sent with curl over FTPS)
#   LCA_BACKUP_FTP_DIR      remote folder (default private/lca-backups; never under httpdocs)
#   LCA_BACKUP_KEEP         backups kept locally (default 14)
# Source code is not backed up here: it lives in Git (GitHub). See deploy/BACKUP.md.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UPLOAD=0
case "${1:-}" in
  "") ;;
  --upload) UPLOAD=1 ;;
  -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
  *) echo "unknown option: $1 (use --upload or --help)" >&2; exit 2 ;;
esac

CONF="${LCA_BACKUP_CONF:-$HOME/.config/lca/backup.env}"
if [ -f "$CONF" ]; then
  mode="$(stat -c %a "$CONF" 2>/dev/null || stat -f %Lp "$CONF")"
  case "$mode" in
    600|400) ;;
    *) echo "refusing $CONF: it holds secrets, run: chmod 600 $CONF" >&2; exit 1 ;;
  esac
  set -a
  # shellcheck disable=SC1090
  . "$CONF"
  set +a
fi

cd "$ROOT/deploy/core"
docker compose ps --status running core >/dev/null 2>&1 || { echo "core is not running (docker compose up -d)" >&2; exit 1; }

echo "==> snapshot + encrypt"
EXEC=(docker compose exec)
[ -t 0 ] || EXEC+=(-T)
[ -n "${LCA_BACKUP_PASSPHRASE:-}" ] && EXEC+=(-e LCA_BACKUP_PASSPHRASE)  # passes the name, not the value
"${EXEC[@]}" core python -c "import app.backup" >/dev/null 2>&1 || {
  echo "the running core image predates app/backup.py: run  bash scripts/deploy_core.sh --yes  first" >&2; exit 1; }
inside="$("${EXEC[@]}" core python -m app.backup create --keep "${LCA_BACKUP_KEEP:-14}" | tail -n 1 | tr -d '\r')"
case "$inside" in
  /data/backups/lca-backup-*.lcabak) ;;
  *) echo "backup failed" >&2; exit 1 ;;
esac
DATA_DIR="${LCA_DATA_DIR:-./data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$ROOT/deploy/core/${DATA_DIR#./}" ;; esac
LOCAL="$DATA_DIR/backups/$(basename "$inside")"
[ -f "$LOCAL" ] || { echo "backup written in the container but not found at $LOCAL" >&2; exit 1; }
echo "==> saved $LOCAL ($(du -h "$LOCAL" | cut -f1))"

[ "$UPLOAD" = 1 ] || { echo "==> done (local only; add --upload for an off-site copy)"; exit 0; }

: "${PLESK_FTP_HOST:?set PLESK_FTP_HOST}" "${PLESK_FTP_USER:?set PLESK_FTP_USER}" "${PLESK_FTP_PASSWORD:?set PLESK_FTP_PASSWORD}"
REMOTE="${LCA_BACKUP_FTP_DIR:-private/lca-backups}"
REMOTE="${REMOTE%/}"
case "/$REMOTE/" in
  */httpdocs/*|*/httpsdocs/*|*/public_html/*|*/www/*|*/..*) echo "refusing remote folder '$REMOTE': it is (or may be) served on the web" >&2; exit 1 ;;
esac
command -v curl >/dev/null || { echo "install curl first: sudo apt-get install -y curl" >&2; exit 1; }

# FTPS with curl. The login goes in a private config file (mode 600, deleted on exit) instead of
# the command line, so it never shows in `ps`, and any character in it (space, comma, quote) is safe.
HOST="${PLESK_FTP_HOST#ftp://}"; HOST="${HOST#ftps://}"; HOST="${HOST%%/*}"
case "$HOST" in
  ""|*[[:space:]]*|*\;*) echo "PLESK_FTP_HOST must be a plain host name such as ftp.example.com (check backup.env)" >&2; exit 1 ;;
esac
CURLCFG="$(mktemp)"
trap 'rm -f "$CURLCFG"' EXIT
chmod 600 "$CURLCFG"
esc() { local v="${1//\\/\\\\}"; printf '%s' "${v//\"/\\\"}"; }
printf 'user = "%s:%s"\n' "$(esc "$PLESK_FTP_USER")" "$(esc "$PLESK_FTP_PASSWORD")" > "$CURLCFG"

echo "==> upload to HostAtom: $REMOTE/ (FTPS)"
if ! curl --silent --show-error --fail --ssl-reqd --ftp-create-dirs --connect-timeout 20 --retry 2 \
     -K "$CURLCFG" -T "$LOCAL" "ftp://$HOST/$REMOTE/"; then
  echo "upload failed. 530 = wrong FTP user/password (Plesk > Websites & Domains > FTP Access);" >&2
  echo "a certificate error = PLESK_FTP_HOST must match the server's certificate name" >&2
  exit 1
fi
echo "==> done: local + off-site copy"

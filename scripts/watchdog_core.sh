#!/usr/bin/env bash
# Self-healing for the Domain B pod (deploy/core/compose.yml) on the WSL2 host.
#
#   bash scripts/watchdog_core.sh            # check once, repair if needed
#   bash scripts/watchdog_core.sh --dry-run  # say what it would do, change nothing
#
# Docker's `restart: unless-stopped` restarts a container only when it exits, never when
# its healthcheck says unhealthy. And when `core` restarts, `tunnel` and `ollama` (which
# share its network namespace) keep a dead network until they are recreated. This script
# closes both gaps. Run it every 2 minutes from cron inside WSL (crontab -e):
#
#   */2 * * * * cd ~/9nammon-git && bash scripts/watchdog_core.sh >> ~/lca-watchdog.log 2>&1
#
# It only restarts or recreates containers of the lca-core project. It never pulls
# images, rebuilds, touches .env or volumes, or publishes a port.
set -euo pipefail

DRY=0
[ "${1:-}" = "--dry-run" ] && DRY=1
cd "$(dirname "$0")/../deploy/core"
COOLDOWN_S="${LCA_WATCHDOG_COOLDOWN_S:-300}"
STAMP="${XDG_RUNTIME_DIR:-/tmp}/lca-watchdog.last"
LOCK="${XDG_RUNTIME_DIR:-/tmp}/lca-watchdog.lock"

exec 9>"$LOCK"
flock -n 9 || { echo "$(date -Is) another watchdog run is active"; exit 0; }

log() { echo "$(date -Is) $*"; }
run() {
  if [ "$DRY" = 1 ]; then log "dry-run: $*"; else log "run: $*"; "$@"; fi
}
cooling_down() {
  [ -f "$STAMP" ] || return 1
  [ $(( $(date +%s) - $(cat "$STAMP") )) -lt "$COOLDOWN_S" ]
}
mark() { [ "$DRY" = 1 ] || date +%s > "$STAMP"; }
# Prints the "status" of core's /healthz JSON, also on a 503 (the healthcheck in compose.yml
# uses the same URL); prints nothing when the body is not JSON.
HEALTHZ_PY='import json, urllib.request, urllib.error
try:
    body = urllib.request.urlopen("http://127.0.0.1:8421/healthz", timeout=3).read()
except urllib.error.HTTPError as e:
    body = e.read()
try:
    print(json.loads(body).get("status") or "")
except Exception:
    print("")'

CORE="$(docker compose ps -q core 2>/dev/null || true)"
if [ -z "$CORE" ]; then
  log "core is not created; start the pod with: cd deploy/core && docker compose up -d"
  exit 1
fi
STATE="$(docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' "$CORE")"
SIDECARS="$(docker compose config --services | grep -vx core || true)"   # tunnel, plus ollama if its profile is on

case "$STATE" in
  "running healthy")
    # Core is fine. Is the tunnel connected? (its metrics listener is in core's namespace)
    if timeout 20 docker exec "$CORE" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:20241/ready', timeout=3)" >/dev/null 2>&1; then
      exit 0
    fi
    if cooling_down; then log "tunnel not ready; waiting for the cooldown"; exit 0; fi
    log "tunnel not ready: recreating it"
    run docker compose up -d --no-deps --force-recreate tunnel
    mark
    ;;
  "running starting")
    exit 0
    ;;
  *)
    if cooling_down; then log "core is '$STATE'; waiting for the cooldown"; exit 0; fi
    # A draining gateway (graceful stop, up to ~100 s) answers /healthz 503 {"status": "draining"}
    # and looks unhealthy: leave it to finish. Probed from inside core like the healthcheck; if
    # the probe fails (core not running, exec error) the body is empty and we restart as before.
    HEALTH_STATUS="$(timeout 20 docker compose exec -T core python -c "$HEALTHZ_PY" 2>/dev/null || true)"
    case "$HEALTH_STATUS" in
      draining) log "core is '$STATE' but draining before a stop; skipping this round"; exit 0 ;;
    esac
    log "core is '$STATE': restarting core, then re-joining the sidecars"
    run docker compose restart core
    # shellcheck disable=SC2086
    [ -n "$SIDECARS" ] && run docker compose up -d --no-deps --force-recreate $SIDECARS
    mark
    ;;
esac

#!/usr/bin/env bash
# Update the Domain B pod (deploy/core) on the machine that runs it. Pull-based: GitHub never
# reaches into this machine; you run this after CI is green on main.
#
#   bash scripts/deploy_core.sh          # show what changes, ask, then deploy
#   bash scripts/deploy_core.sh --yes    # no question (e.g. from a scheduled task)
#
# Steps: fast-forward this checkout to origin/<current branch>, build the image, smoke-test
# it (scripts/smoke_core_image.sh), keep the running image as lca-core:previous, restart the
# pod, and wait for the healthcheck. If the new gateway is not healthy, put the previous
# image back. Profiles (e.g. ollama) come from COMPOSE_PROFILES in deploy/core/.env.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CORE="$ROOT/deploy/core"
YES=0
[ "${1:-}" = "--yes" ] && YES=1

cd "$ROOT"
[ -f "$CORE/.env" ] || { echo "missing deploy/core/.env (copy .env.example and fill it in)" >&2; exit 1; }
if ! git diff --quiet || ! git diff --cached --quiet; then
  echo "refusing: this checkout has uncommitted changes to tracked files (git stash them first)" >&2
  exit 1
fi

BRANCH="$(git rev-parse --abbrev-ref HEAD)"
OLD="$(git rev-parse HEAD)"
git fetch -q origin "$BRANCH"
NEW="$(git rev-parse "origin/$BRANCH")"
if [ "$OLD" = "$NEW" ]; then
  echo "==> already at origin/$BRANCH ($(git log --oneline -1))"
else
  echo "==> changes to deploy ($BRANCH):"
  git log --oneline "$OLD..$NEW"
  git merge-base --is-ancestor "$OLD" "$NEW" || { echo "refusing: origin/$BRANCH is not a fast-forward" >&2; exit 1; }
fi

if [ "$YES" != 1 ]; then
  read -r -p "Deploy $(git rev-parse --short "$NEW") to the running pod? [y/N] " answer
  answer="${answer//[[:space:]]/}"   # a pasted "y" can carry a carriage return or spaces
  case "$answer" in
    y|Y|yes|YES|Yes) ;;
    *) echo "cancelled, nothing changed (answer y to deploy, or run with --yes)"; exit 0 ;;
  esac
fi

git merge -q --ff-only "$NEW"
cd "$CORE"

# Keep the current image under a second tag, so a bad build or a failed start can be undone.
PREV_ID=""
if docker image inspect lca-core:local >/dev/null 2>&1; then
  docker tag lca-core:local lca-core:previous
  PREV_ID=previous
fi

echo "==> build"
docker compose build core

echo "==> smoke test the new image"
if ! bash "$ROOT/scripts/smoke_core_image.sh" lca-core:local; then
  echo "!! smoke test failed; the running pod was not touched" >&2
  if [ -n "$PREV_ID" ]; then docker tag lca-core:previous lca-core:local; fi
  echo "   code is at $(git -C "$ROOT" rev-parse --short HEAD); the previous commit was ${OLD:0:7}" >&2
  exit 1
fi

echo "==> restart the pod"
# `up` exits non-zero when core is not healthy in time (the tunnel waits on it). Under set -e
# that used to end the script before the logs and the rollback below; decide on the healthcheck.
docker compose up -d || echo "!! compose up reported an error; waiting for the healthcheck" >&2

healthy() {   # up to ~3 minutes: on the i3 the first checks can time out while Ollama loads
  for _ in $(seq 1 60); do
    state="$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q core)" 2>/dev/null || true)"
    [ "$state" = healthy ] && return 0
    sleep 3
  done
  return 1
}

if healthy; then
  docker compose up -d || true   # start what waited on core (the tunnel)
  echo "==> deployed $(git -C "$ROOT" log --oneline -1)"
  echo "    check the edge: python3 scripts/check_edge.py --only core"
  exit 0
fi

echo "!! the new gateway is not healthy; logs:" >&2
docker compose logs --tail 40 core >&2 || true
if [ -n "$PREV_ID" ]; then
  echo "==> rolling back to the previous image" >&2
  docker tag lca-core:previous lca-core:local
  docker compose up -d --no-build || true
  healthy && docker compose up -d --no-build >/dev/null 2>&1 && echo "==> previous image is back and healthy" >&2
fi
echo "   code is at $(git -C "$ROOT" rev-parse --short HEAD); the previous commit was ${OLD:0:7}" >&2
echo "   the running pod uses the previous image; fix forward, or check out ${OLD:0:7} and run this again" >&2
exit 1

#!/usr/bin/env bash
# Smoke-test the Domain B core image the way deploy/core/compose.yml runs it.
#
#   bash scripts/smoke_core_image.sh [image]     # default lca-core:local
#
# Starts the gateway with a throwaway org (read-only root, no capabilities, non-root),
# then checks from a sidecar in the same network namespace (where cloudflared sits):
# 401 without a key, 200 with one, CORS only for lcacode.com, /healthz, and /api/chat
# (no Ollama here: a clean 502 that costs no quota; big models refused). It also checks that the
# gateway cannot be reached from outside its namespace. Cleans up after itself.
set -euo pipefail

IMAGE="${1:-lca-core:local}"
NAME="lca-core-smoke-$$"
DATA="$(mktemp -d)"
cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker run --rm -v "$DATA:/data" --entrypoint sh "$IMAGE" -c 'rm -rf /data/* /data/.[!.]*' >/dev/null 2>&1 || true
  rm -rf "$DATA" 2>/dev/null || true
}
trap cleanup EXIT
USER_ID="$(id -u):$(id -g)"
[ "$(id -u)" = 0 ] && USER_ID="10001:10001" && chown 10001:10001 "$DATA"

echo "==> throwaway org with one key"
docker run --rm --user "$USER_ID" -v "$DATA:/data" --entrypoint python "$IMAGE" -c '
import pathlib, org_store as o
p = pathlib.Path("/data")
o.create_user(p, "boss", "pw-123456789", "CEO")
o.create_user(p, "dev", "pw-123456789", "USER", created_by_role="CEO")
open("/data/key.txt", "w").write(o.create_api_key(p, "dev", "free", actor_role="CEO")["key"])'

echo "==> start the gateway (hardened like compose.yml)"
docker run -d --name "$NAME" --user "$USER_ID" --read-only --tmpfs /tmp \
  --cap-drop ALL --security-opt no-new-privileges:true -v "$DATA:/data" "$IMAGE" >/dev/null

PROBE='
import json, os, sys, time, urllib.request as u
def go(path, method="GET", h=None, body=None):
    r = u.Request("http://127.0.0.1:8421" + path, method=method, headers=h or {}, data=body)
    try:
        x = u.urlopen(r, timeout=15); return x.status, x.headers, x.read()
    except u.HTTPError as e:
        return e.code, e.headers, e.read()
def chat(model):
    body = json.dumps({"messages": [{"role": "user", "content": "hi"}], "model": model}).encode()
    status, _, data = go("/api/chat", "POST", {"Authorization": "Bearer " + key,
                                               "Content-Type": "application/json"}, body)
    return status, json.loads(data or b"{}")
def used():
    import pathlib, org_store  # keys and counters live in /data/data/lca.db (SQLite, WAL)
    return org_store.list_api_keys(pathlib.Path("/data"))[0]["used_today"]
for _ in range(30):
    try:
        go("/access"); break
    except OSError:
        time.sleep(1)
else:
    sys.exit("gateway did not start")
key = open("/data/key.txt").read()
pre = {"Access-Control-Request-Method": "POST"}
health = go("/healthz")
before = used()
no_model = chat("qwen2.5-coder:1.5b")
checks = [
    ("healthz answers 200 with a readable store", health[0] == 200 and json.loads(health[2])["store"] == "ok"),
    ("healthz shows the bounded worker pool", json.loads(health[2]).get("workers", {}).get("max", 0) >= 4),
    ("keys live in SQLite on the volume", os.path.isfile("/data/data/lca.db")),
    ("chat without Ollama is a clean 502", no_model == (502, {"error": "model_unavailable", "model": "qwen2.5-coder:1.5b"})),
    ("a failed chat costs no quota", used() == before),
    ("chat refuses a 7b model", chat("qwen2.5-coder:7b")[0] == 400),
    ("whoami without a key", go("/api/whoami")[0] == 401),
    ("whoami with a key", go("/api/whoami", h={"Authorization": "Bearer " + key})[0] == 200),
    ("quota windows are empty after a failed chat", (lambda q: q["burst"]["used"] == 0 and q["monthly"]["used"] == 0)(
        json.loads(go("/api/quota", h={"Authorization": "Bearer " + key})[2])["quota"])),
    ("developer login answers (F5)", go("/api/dev/login/options", "POST", {"Content-Type": "application/json"},
                                         json.dumps({"username": "dev"}).encode())[0] == 200),
    ("hardware-key signatures can be checked (cryptography)", __import__("importlib").util.find_spec("cryptography") is not None),
    ("preflight from the hub", go("/api/chat", "OPTIONS", {"Origin": "https://lcacode.com", **pre})[1].get("Access-Control-Allow-Origin") == "https://lcacode.com"),
    ("preflight from another site", go("/api/chat", "OPTIONS", {"Origin": "https://evil.example", **pre})[0] == 403),
]
for name, ok in checks:
    print(("ok    " if ok else "FAIL  ") + name)
sys.exit(0 if all(ok for _, ok in checks) else 1)
'
echo "==> checks from inside the pod namespace"
# read-write: SQLite in WAL mode writes its -shm index even to read (throwaway data dir)
docker run --rm --network "container:$NAME" --user "$USER_ID" -v "$DATA:/data" \
  --entrypoint python "$IMAGE" -c "$PROBE"

echo "==> checks from outside"
IP="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$NAME")"
if docker run --rm --entrypoint python "$IMAGE" -c "
import socket, sys
try:
    socket.create_connection(('$IP', 8421), 3)
except OSError:
    sys.exit(1)"; then
  echo "FAIL  the gateway answers on $IP:8421: it must listen on 127.0.0.1 only" >&2
  exit 1
fi
echo "ok    not reachable from outside ($IP:8421 refused)"
if docker exec "$NAME" sh -c 'touch /app/x' 2>/dev/null; then
  echo "FAIL  the root filesystem is writable" >&2
  exit 1
fi
echo "ok    root filesystem is read-only"
echo "==> smoke test passed: $IMAGE"

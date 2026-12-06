# Domain B core: the gated gateway (deploy/gateway/app_server.example.py).
# Build from the repo root:  docker compose -f deploy/core/compose.yml build
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1 \
    LCA_PROJECT_DIR=/data LOCALAPPDATA=/data/runtime

# The gateway is stdlib plus psutil (resource budget) and cryptography (F5: checks the
# signatures of developers' hardware keys / passkeys; verification only, no secrets).
RUN pip install "psutil==7.2.2" "cryptography==50.0.1" && useradd --uid 10001 --create-home lca

WORKDIR /app
# Only what the gateway imports and serves. No org.json, no .env: data lives in /data.
COPY org_store.py lca_gateway.py local_coder.py VERSION ./
COPY app ./app
COPY lca_core ./lca_core
COPY local_dashboard/web ./local_dashboard/web
COPY deploy/gateway/app_server.example.py ./app_server.py

USER lca
# Loopback only, inside the pod's network namespace. cloudflared and Ollama share that
# namespace, so they reach it (and it reaches Ollama) on 127.0.0.1. Nothing is published.
CMD ["python", "app_server.py", "--project-dir", "/data", "--host", "127.0.0.1", "--port", "8421"]

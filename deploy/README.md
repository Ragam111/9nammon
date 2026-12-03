# Deploy templates

Templates only. Nothing here deploys itself, and nothing here holds a secret.

| Path | Domain | What it is |
|---|---|---|
| `../apps/public-hub/Dockerfile` + `nginx.conf` | A | Static public hub on unprivileged nginx, port 8080. No proxy to anything. |
| `gateway/app_server.example.py` | B | The PC gateway on `127.0.0.1:8421` with the Access Key barrier. Copy to `app_server.py` at the project root. |
| `cloudflared/config.example.yml` | A + B | Tunnel: `chat.lcacode.com` → public hub on `127.0.0.1:8080`; `core.lcacode.com` and `node.lcacode.com` → the gated gateway on `127.0.0.1:8421`. Nothing else. |

## Public hub (Domain A)

```bash
docker build \
  --build-arg VITE_SUBSCRIPTION_API_URL=https://billing.example.com \
  --build-arg SUBSCRIPTION_API_ORIGIN=https://billing.example.com \
  -t lca-public-hub apps/public-hub
```

```bash
docker run -d --restart unless-stopped -p 127.0.0.1:8080:8080 lca-public-hub
```

Bind to `127.0.0.1` so the hub is reached only through the tunnel at `chat.lcacode.com`.
"Open LCA" points at `https://core.lcacode.com` by default (`VITE_CORE_APP_URL`).

`SUBSCRIPTION_API_ORIGIN` goes into the page's CSP `connect-src`. Leave both args empty
and the access form shows "requests closed" and the CSP allows only `'self'`.

The hub is static, so any static host works: upload `apps/public-hub/dist/` after `npm run build`.
If you do that, copy the security headers from `nginx.conf` into the host's settings.

## Gateway (Domain B)

The tunnel publishes `core.` and `node.lcacode.com` to port 8421, so the gateway there must check Access Keys first.

1. Stop the old gateway, then copy the reference gateway to the project root. Git ignores this copy.

   ```bash
   copy deploy\gateway\app_server.example.py app_server.py
   ```

2. Start it with the same project folder `server.py` uses, so it reads the same `org.json` keys:

   ```bash
   python app_server.py --project-dir .
   ```

3. Optional: set `GOOGLE_CLIENT_SECRET` in the environment to turn on Google sign-in. Google only accepts the allow-listed redirect URIs (`localhost:8421` / `127.0.0.1:8421`), so sign-in works locally, not through `core.lcacode.com`.

How it behaves:

| Request | Result |
|---|---|
| A browser with no key | Redirected to `/access`. The person pastes the key once. The key stays in server memory; the browser only gets a random `lca_sid` cookie. |
| A script sending `Authorization: Bearer lca_...` | Works without the `/access` page |
| `/api/*` with no key | `401` |
| A wrong or revoked key | `403`. Revocation takes effect on the next request. |
| A gateway restart | Sessions are lost, so people paste their key again |
| `POST /api/keys/issue` | For the subscription service only. Signed with `X-LCA-Signature` (HMAC of the body with `LCA_ISSUANCE_SECRET`). Returns `503` until that secret (32+ characters) is set. The issued key is never logged. |

Ports `8420` (worker) and `11434` (Ollama) stay unpublished.

## Tunnel

On the PC that runs the gateway:

1. `cloudflared tunnel create lca` — prints the tunnel UUID and writes the credentials JSON.
2. Copy `cloudflared/config.example.yml` to `config.yml` next to it and fill `<TUNNEL_UUID>` and `<PATH_TO_TUNNEL_CREDENTIALS_JSON>`.
3. Route each hostname:
   - `cloudflared tunnel route dns lca chat.lcacode.com`
   - `cloudflared tunnel route dns lca core.lcacode.com`
   - `cloudflared tunnel route dns lca node.lcacode.com`
4. `cloudflared tunnel --config config.yml run lca`

Before step 4, make sure the gateway on `:8421` is `app_server.py` from the section above, or calls `lca_gateway.handle` itself.
Without it, `core.` and `node.` publish an ungated gateway.
The hub container on `:8080` must be running too, or `chat.lcacode.com` returns 502.

`scripts/check_domain_boundary.py` checks that the hub's `nginx.conf` and `Dockerfile`
never proxy to, or name, a core host or port.

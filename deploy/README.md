# Deploy templates

Templates only. Nothing here deploys itself, and nothing here holds a secret.

| Path | Domain | What it is |
|---|---|---|
| `../apps/public-hub/Dockerfile` + `nginx.conf` | A | Static public hub on unprivileged nginx, port 8080. No proxy to anything. |
| `cloudflared/config.example.yml` | B | Tunnel that publishes `node.lcacode.com` → the gated gateway on `127.0.0.1:8421` only. |

## Public hub (Domain A)

```bash
docker build \
  --build-arg VITE_SUBSCRIPTION_API_URL=https://billing.example.com \
  --build-arg SUBSCRIPTION_API_ORIGIN=https://billing.example.com \
  -t lca-public-hub apps/public-hub
```

```bash
docker run --rm -p 8080:8080 lca-public-hub
```

`SUBSCRIPTION_API_ORIGIN` goes into the page's CSP `connect-src`. Leave both args empty
and the access form shows "requests closed" and the CSP allows only `'self'`.

The hub is static, so any static host works: upload `apps/public-hub/dist/` after `npm run build`.
If you do that, copy the security headers from `nginx.conf` into the host's settings.

## Tunnel (Domain B)

On the PC that runs the gateway:

1. `cloudflared tunnel create lca` — prints the tunnel UUID and writes the credentials JSON.
2. Copy `cloudflared/config.example.yml` to `config.yml` next to it and fill `<TUNNEL_UUID>` and `<PATH_TO_TUNNEL_CREDENTIALS_JSON>`.
3. `cloudflared tunnel route dns lca node.lcacode.com`
4. `cloudflared tunnel --config config.yml run lca`

Before step 4, make sure the gateway on `:8421` calls `lca_core.access_gate.AccessGate.check`.
Without it, the tunnel publishes an ungated gateway.

`scripts/check_domain_boundary.py` checks that the hub's `nginx.conf` and `Dockerfile`
never proxy to, or name, a core host or port.

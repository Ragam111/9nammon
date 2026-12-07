# Edge setup for lcacode.com (Cloudflare)

Layer 1 of the deployment: DNS, the tunnel hostname, TLS, WAF and Access. Everything here is
done in the Cloudflare dashboard; nothing secret goes in the repo. When you are done, run
`python3 scripts/check_edge.py` from any machine to confirm each rule took effect.

```
lcacode.com, www   --DNS (proxied)-->  Hostatom Plesk        static hub, always on
core.lcacode.com   --tunnel-------->   127.0.0.1:8421        gateway, Access Key barrier
                                       (worker :8420 and Ollama :11434 are never published)
```

Free-plan limits this fits in: 5 WAF custom rules, 1 rate limiting rule, Access for up to
50 users.

## 1. DNS

DNS > Records for the `lcacode.com` zone:

| Name | Type | Target | Proxy |
|---|---|---|---|
| `lcacode.com` | A | Hostatom server IP (from Plesk > Websites & Domains > Hosting) | Proxied |
| `www` | CNAME | `lcacode.com` | Proxied |
| `core` | CNAME | `<TUNNEL_UUID>.cfargotunnel.com` (created by step 2) | Proxied |

Delete `chat` and `node` if they exist. Leave the mail records (MX, SPF, DKIM) as Hostatom
gave them; they must stay DNS only.

## 2. Tunnel public hostname

Zero Trust > Networks > Tunnels > your tunnel > Public Hostname > Add:

| Field | Value |
|---|---|
| Subdomain | `core` |
| Domain | `lcacode.com` (pick it from the list; never type a path here) |
| Path | empty |
| Service | `HTTP` and `localhost:8421` |

Never add a hostname for the apex `lcacode.com` or `www`: that rewrites their DNS to the
tunnel and takes the Plesk site down whenever the backend machine is off. Never point a
hostname at `:8420` or `:11434`.

The file version of the same rule is `deploy/cloudflared/config.example.yml`.

## 3. TLS

SSL/TLS > Overview:

- Encryption mode **Full (strict)**. The tunnel is encrypted end to end by itself; this
  setting is for Plesk, so first make sure Plesk has a valid certificate
  (Plesk > SSL/TLS Certificates > Let's Encrypt, covering `lcacode.com` and `www`).
  If the site shows error 526 afterwards, the Plesk certificate is the problem.
- Edge Certificates: **Always Use HTTPS** on, **Minimum TLS Version** 1.2.
  Leave HSTS off here; `.htaccess` already sends it for the hub.

## 4. WAF custom rules

Security > WAF > Custom rules. Order matters; create them in this order.

**4.1 Block scanners and secrets probes** (action: Block)

```
(http.host in {"lcacode.com" "www.lcacode.com" "core.lcacode.com"} and (
  http.request.uri.path contains "/.env" or
  http.request.uri.path contains "/.git" or
  http.request.uri.path contains "/wp-" or
  http.request.uri.path contains "xmlrpc" or
  ends_with(http.request.uri.path, ".php") or
  ends_with(http.request.uri.path, ".py") or
  ends_with(http.request.uri.path, ".sqlite3") or
  http.request.uri.path contains "org.json"))
```

**4.2 core: allowed methods only** (action: Block)

```
(http.host eq "core.lcacode.com" and not http.request.method in {"GET" "POST" "OPTIONS"})
```

**4.3 core: cross-site calls only from the hub** (action: Block)

```
(http.host eq "core.lcacode.com" and starts_with(http.request.uri.path, "/api/")
 and any(http.request.headers.names[*] == "origin")
 and not any(http.request.headers["origin"][*] in {"https://lcacode.com" "https://www.lcacode.com" "https://core.lcacode.com"}))
```

The gateway refuses these too (`LCA_CORS_ORIGINS`); this stops them before they use the
tunnel.

## 5. Rate limiting

Security > WAF > Rate limiting rules (one rule on Free):

| Setting | Value |
|---|---|
| Expression | `(http.host eq "core.lcacode.com" and (starts_with(http.request.uri.path, "/api/") or http.request.uri.path eq "/access"))` |
| Counting characteristic | IP |
| Requests | 30 per 10 seconds |
| Action | Block for 10 seconds |

The gateway also limits key attempts on `/access` itself and runs one chat at a time;
this rule keeps floods off the tunnel.

## 6. Access (Zero Trust)

The Access Key stays the main barrier. The browser workspace on lcacode.com calls
`core.lcacode.com/api/whoami` and `/api/chat` across sites with the key in a header and no
Cloudflare cookie, so those two paths must **bypass** Access, or the workspace breaks. The hub's
"node online" badge calls `/api/health` (no key; it answers only `{"status": "ok"}`,
`"degraded"` or `"fail"`, cached for 5 s), so it bypasses Access too. The developer sign-in page
(`lcacode.com/#/dev`, F5) calls `/api/dev/*` the same way: a hardware key (WebAuthn) and a
`lca_dev_` session token in a header are the barrier there, so that prefix bypasses Access as well.
Google sign-in on the hub (F5b) sends the browser to `core.lcacode.com/auth/google/start` and
Google sends it back to `/auth/google/callback`; neither may meet an Access login, so
`/auth/google/*` bypasses Access (state + PKCE and Google's verified email are the barrier).
The hub then calls `/api/account/*` cross-site with a `lca_s_` session token in a header, so that
prefix bypasses Access too.
Everything else on `core.` (the gateway's own dashboard, `/access`, other `/api/*`) is for
you only.

Zero Trust > Access > Applications > Add an application > Self-hosted, twice:

**6.1 "LCA core API (workspace)"**: the bypass

| Setting | Value |
|---|---|
| Domains | `core.lcacode.com/api/whoami`, `core.lcacode.com/api/chat`, `core.lcacode.com/api/health`, `core.lcacode.com/api/dev/*`, `core.lcacode.com/api/account/*`, `core.lcacode.com/auth/google/*` |
| Policy | Action **Bypass**, Include **Everyone** |
| CORS settings | **Bypass OPTIONS requests to origin** on (the gateway answers preflight itself) |

If the key subscription service calls `core.lcacode.com/api/keys/issue`, add that path here
as well: it is HMAC-signed by the gateway.

**6.2 "LCA core admin"**: everything else

| Setting | Value |
|---|---|
| Domain | `core.lcacode.com` (no path) |
| Policy | Action **Allow**, Include **Emails**: your address |
| Session duration | 24 hours |

Access picks the most specific path, so 6.1 wins for the API paths above. `/healthz` (the
detailed report for the container healthcheck) stays behind 6.2. Scripts that use a
Bearer key on other `/api/*` routes need an Access service token (Zero Trust > Access >
Service Auth) sent as `CF-Access-Client-Id` / `CF-Access-Client-Secret`, plus a policy with
action **Service Auth** on 6.2.

## 7. Check it

```bash
python3 scripts/check_edge.py
```

It only reads: no key, no login. Every line should say `ok`. What each check expects:

| Check | Expected |
|---|---|
| `https://lcacode.com/` | 200, the hub's `index.html` |
| `/download`, `/access` on the hub | 302 to `/#/download`, `/#/access` |
| `/.htaccess`, `/.env` on the hub | 403 or 404 |
| `core` `/api/whoami` without a key | 401 from the gateway, or 502/503/530 while the backend is off |
| `core` `/api/health` | 200 (or 503) with a JSON status, no Access login |
| `core` `/api/dev/me` without a session | 401 from the gateway (no Access login), or 502/503/530 while the backend is off |
| `core` `/api/account/config` | 200 with `{"google": true}` once the `GOOGLE_*` values are in `deploy/core/.env` (`false` before), no Access login |
| `core` `/auth/google/start` | 302 to `accounts.google.com` (or back to `lcacode.com/#/signin` while sign-in is off), no Access login |
| `core` preflight from `https://lcacode.com` | 204 with that origin allowed (backend on) |
| `core` preflight from another site | refused (403) |
| `core` `/` | Access login (302 to `*.cloudflareaccess.com`) or 403 |
| `core` `/.env` | 403 (WAF) |
| `chat.`, `node.lcacode.com` | do not resolve, or 404 |

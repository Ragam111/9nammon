# Phase 5B plan: lcacode.com redesign in `apps/public-hub/` (DRAFT, awaiting approval; no hub code changed)

Supersedes PHASE5_HUB_REDESIGN_PLAN.md. Decisions already given: keep the cream tone (CLAUDE.md section 3), Thai first
(no `/en/` yet), nav = Workspace, Docs, Pricing, Download, Status + button "ลองใช้ Workspace", Get-started band links to
the current Workspace/Download pages, layout ideas from openai.com/th-TH (no OpenAI text/logo/images).

## What exists (read from the code)
- Hash routing in `src/lib/router.ts`: `Route = home | new | access | download`. `App.tsx` has an English header
  (Features, Pricing, Download, Open workspace), `Home` (hero + PILLARS + FeatureMatrix + Pricing + AccessForm), one-line footer.
- `src/tokens.css` is cool gray-blue + teal (`#f7f8fa`, `#0e7490`), Noto Sans Thai only, 4px spacing, radius sm/md. Components use Tailwind
  utilities mapped from tokens in `index.css`. Tests: `tests/*.test.ts` (node test runner), `npm run typecheck|lint|test`.
- Copy is English; `Workspace` route takes the whole viewport.

## Changes
| # | File | Change |
|---|---|---|
| 1 | `src/tokens.css` | Re-theme to cream: light `--bg #FAF9F5`, `--surface #FFF`, `--line #E5E4DF`, `--fg #141413`, `--muted #5E5D59`, `--accent #C96442` (accent-fg checked for contrast); dark set from the old LCA hub (`#1A1918`...); add serif heading token `--font-serif`, `--text-3xl/4xl`, `--radius-pill`. Status colors keep text label + color. |
| 2 | `src/lib/router.ts` + `tests/router.test.ts` | Add routes `docs`, `status` (`#/docs`, `#/status`); `parseRoute`/`href` tests |
| 3 | `src/components/SiteHeader.tsx` (new), `App.tsx` | Sticky header: logo, nav (Workspace, Docs, Pricing, Download, Status), `ลองใช้ Workspace` pill, mobile menu as a `<details>` (no inline script), `aria-current`. Footer component with 4 link columns + `ไทย` label |
| 4 | `src/components/Hero.tsx` (new), `Home.tsx` | Prompt-box hero "อยากให้ช่วยเรื่องโค้ดอะไร?" + chips (แก้บั๊ก, เขียนเทสต์, อธิบายโค้ด, SEARCH/REPLACE). Submit stores the text via a new `lib/handoff.ts` (sessionStorage) and navigates to `#/new`; `Workspace.tsx` reads and clears it once and prefills/sends. Nothing is sent from the hub itself |
| 5 | `Home.tsx`, `lib/catalog.ts` | Card grids in Thai: features (PILLARS), 3 steps, pricing teaser, "Get started" band (Workspace / Download). Thai strings in `catalog.ts`; no invented customers or stats |
| 6 | `src/components/Docs.tsx` (new) | Docs page: short Thai guides sourced from existing docs (setup, access key, limits) with links to the GitHub repo docs; no new claims |
| 7 | `src/components/Status.tsx` (new) | Status page: calls `coreApi` `whoami` through the existing module (no new network code elsewhere) and shows up / key needed / offline / Access misconfigured with plain Thai text; refresh button |
| 8 | `Pricing.tsx`, `Download.tsx`, `AccessPanel.tsx`, `Workspace.tsx` | Thai copy + token classes only; logic unchanged |

## Verification
`cd apps/public-hub && npm run typecheck && npm run lint && npm test`, `bash scripts/build_public_hub.sh` (boundary check + forbidden files),
`python scripts/check_domain_boundary.py`, `python -m unittest tests.test_domain_boundary`. New tests: router (docs/status), handoff (read once, size cap),
nav link targets exist. Browser check at 360/768/1280 px (I can screenshot). After you upload: `python scripts/check_edge.py` must still say hub home page ok,
`/download` and `/access` redirects ok.

## Risks
- Hostatom `.htaccess` redirects `/download`, `/access` to `#/download`, `#/access`: unchanged, new routes need no server rules (hash routing).
- Re-theming tokens affects the Workspace page too (same tokens): checked at step 1 with screenshots.
- Thai-only copy replaces English: the old English strings are overwritten (git history keeps them).
- Docs/Status are new pages: kept small; Status adds no new endpoint.
- Upload stays manual (you); `dist/` build output is git-ignored.

## Decisions for you
A. Docs page: short in-hub guides (proposed) or just a link to the GitHub docs?
B. Handoff of the hero text into the Workspace (auto-send vs prefill only): proposed prefill only, user presses send.

---
# Addendum 2026-12-06 (owner approved 5B, decisions A=in-hub Docs + GitHub button, B=prefill only, plus the items below)

## Palette actually used (step 1, done)
Light: bg `#FAF9F5`, surface `#F3F1EC`, raised `#FFFFFF`, fg `#1A1915`. Dark: `#191918` / `#232321`.
Accent: the requested terracotta `#C96442` is only 3.9:1 against white text (fails WCAG AA 4.5:1), so it is kept as `--brand`
(logo mark, highlights, large display type) and buttons/links use `--accent #AE4F2E` (4.9:1). Dark accent `#E58A63`.
Headings use a serif system stack (`--font-serif`); UI/code keep Noto Sans Thai / system mono. No external fonts.

## Routes (router.ts)
`home #/`, `new #/new`, `access #/access`, `docs #/docs`, `pricing #/pricing` (scrolls to the Pricing section on Home, no new page),
`download #/download`, `status #/status`, and the developer zone `platform #/platform`, `platform/keys #/platform/keys`.
`parseRoute` gains nested-path support and tests.

## Pages in the style of claude.ai (layout ideas only, no Anthropic assets or text)
- `#/access` (login-like): centered card, key field with show/hide, check via `coreApi.whoami`, clear Thai messages for 401/403/429/offline/Access-misconfigured, links to Pricing/Docs.
- `#/new` (new chat): collapsible left sidebar (+ แชตใหม่, history from localStorage, remaining quota), centered greeting + composer prefilled from the hero text (sessionStorage, read once, user presses send), model `auto`, suggestion chips.
- Conversation view: Markdown + code blocks with Copy, loading state, soft errors (401, 429 quota, timeout, offline). The server returns one JSON reply, so there is no token streaming.

## Developer Platform (`#/platform`, `#/platform/keys`), inspired by platform.claude.com/keys
- Header link "Console / API Keys"; console layout = left sidebar (ภาพรวม, API Keys, คู่มือเชื่อมต่อ) + sharp tables, same tokens.
- **Backend reality (read from `deploy/gateway/app_server.example.py`):** there is NO browser endpoint to create, list or revoke keys.
  `POST /api/keys/issue` is HMAC-signed for the external subscription service only; `GET /api/whoami` and `POST /api/chat` are the only calls the hub may use.
  So the first version uses the **adapter layer**, and says so on the page:
  1. Overview: `whoami` (user, tier, role, default model), core connection state, remaining quota from the last chat.
  2. API Keys table = keys **you saved in this browser** (name, masked prefix such as `lca_••••1234`, status Active/Removed, added/last used, Copy, Remove, "Use this key").
     Full key stored only in localStorage (or sessionStorage unless "Remember"), never displayed in full after adding, never sent anywhere except core via `coreApi`.
     "Revoke" here only removes it from this browser; real revocation is done by the administrator (`cli_keys.py` / backend), and the page says that.
  3. Button "+ เพิ่ม API Key": a browser cannot mint a valid key, so the dialog is "add a key you were given": name + paste key, verified with `whoami` before saving. (The spec's "show the full key once at creation" applies once Phase 2 adds a real create endpoint; the component is built so that endpoint can plug in behind the same adapter.)
  4. Quickstart snippets (cURL / Python / JavaScript) with Base URL `https://core.lcacode.com`, header `Authorization: Bearer <active key masked>` and the real `/api/chat` body (`{messages, model, params}` -> `{reply, model, remaining}`).
- No new network code outside `coreApi`; no `node.lcacode.com`; backend untouched.

## Updated step list
1 tokens.css (done) · 2 router + tests · 3 SiteHeader/Footer (+ Console link) · 4 Hero + handoff · 5 Home sections (Thai) · 6 Docs · 7 Status ·
8 Thai copy for Pricing/Download/Access · 9 Workspace restyle (sidebar, composer, conversation) · 10 Platform overview + keys + snippets (+ `keyVault` lib with tests) · 11 final checks.
Each step: typecheck, lint, tests, and PROJECT_STATUS.md updated.

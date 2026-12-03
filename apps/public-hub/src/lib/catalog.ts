// Public product catalog. Plain data, no network calls.
//
// Tier limits mirror the values the core enforces today, so the page never promises more
// than the product does:
//   free -> org_store.TIER_DAILY_LIMIT["free"] = 100 requests a day
//   paid -> org_store.TIER_DAILY_LIMIT["paid"] = 0 (no daily cap), metered at
//           usage_store TIER_UNIT_PRICE["paid"] = 0.10 THB per unit (docs/USAGE_BILLING.md)
// Domain A copies these numbers instead of importing them: the two domains share no code.
// scripts/check_domain_boundary.py fails CI if the copies drift.

export type TierId = "free" | "paid";

export interface Tier {
  id: TierId;
  name: string;
  price: string;
  priceNote: string;
  dailyLimit: number; // 0 means no daily cap
  unitPriceThb: number;
  summary: string;
  cta: string;
}

export const TIERS: readonly Tier[] = [
  {
    id: "free",
    name: "Free",
    price: "฿0",
    priceNote: "no card needed",
    dailyLimit: 100,
    unitPriceThb: 0,
    summary: "For one person trying LCA on their own machine.",
    cta: "Get a free key",
  },
  {
    id: "paid",
    name: "Paid",
    price: "฿0.10",
    priceNote: "per request, metered",
    dailyLimit: 0,
    unitPriceThb: 0.1,
    summary: "For daily work with no daily cap.",
    cta: "Request a paid key",
  },
];

export type Cell = boolean | string;

export interface FeatureRow {
  feature: string;
  free: Cell;
  paid: Cell;
}

export const FEATURES: readonly FeatureRow[] = [
  { feature: "Runs local models through Ollama", free: true, paid: true },
  { feature: "Code stays on your machine", free: true, paid: true },
  { feature: "Requests a day", free: "100", paid: "No daily cap" },
  { feature: "Cloud models through your own provider keys", free: true, paid: true },
  { feature: "Reach your node from outside through Cloudflare Tunnel", free: true, paid: true },
  { feature: "Usage history per key", free: true, paid: true },
  { feature: "Metered billing", free: false, paid: true },
];

export const PILLARS = [
  {
    title: "Local first",
    body: "Models run on your hardware through Ollama. Your code is not sent to anyone unless you add a cloud provider yourself.",
  },
  {
    title: "One key, one barrier",
    body: "Every request to your LCA node carries an Access Key. No key, no entry, whatever route it came in on.",
  },
  {
    title: "Your node, anywhere",
    body: "A Cloudflare Tunnel puts your node behind HTTPS so you can reach it away from your desk.",
  },
] as const;

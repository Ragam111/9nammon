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

// Home page copy (Thai). Only claims the product makes good on today: no customers, no stats.
export const PILLARS = [
  {
    title: "รันบนเครื่องคุณเอง",
    body: "โมเดลทำงานบนฮาร์ดแวร์ของคุณผ่าน Ollama โค้ดไม่ถูกส่งไปไหน เว้นแต่คุณเพิ่มผู้ให้บริการคลาวด์เอง",
  },
  {
    title: "หนึ่งคีย์ หนึ่งด่าน",
    body: "ทุกคำขอที่เข้าเครื่อง LCA ของคุณต้องมี Access Key ไม่มีคีย์ก็เข้าไม่ได้ ไม่ว่าจะมาทางไหน",
  },
  {
    title: "ใช้เครื่องคุณได้จากทุกที่",
    body: "Cloudflare Tunnel เปิดเครื่องของคุณผ่าน HTTPS ใช้งานได้แม้ไม่ได้นั่งอยู่หน้าเครื่อง",
  },
] as const;

export const STEPS = [
  { title: "ติดตั้ง LCA", body: "ดาวน์โหลดตัวติดตั้งสำหรับ Windows แล้วให้ Ollama โหลดโมเดลขนาดเล็กที่เครื่องรับไหว" },
  { title: "รับ Access Key", body: `ขอคีย์ฟรีวันละ ${TIERS[0].dailyLimit} คำขอ หรือคีย์แบบจ่ายตามการใช้งานเมื่อใช้งานทุกวัน` },
  { title: "เริ่มถามเรื่องโค้ด", body: "เปิด Workspace ใส่คีย์ แล้วถามได้เลย หรือเรียก API จากโปรแกรมของคุณเอง" },
] as const;

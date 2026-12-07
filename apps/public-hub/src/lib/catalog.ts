// Public product catalog. Plain data, no network calls.
//
// Tier limits mirror the values the core enforces today, so the page never promises more
// than the product does:
//   free -> org_store.TIER_DAILY_LIMIT["free"] = 100 requests a day
//   paid -> org_store.TIER_DAILY_LIMIT["paid"] = 0 (no daily cap), metered at
//           usage_store TIER_UNIT_PRICE["paid"] = 0.10 THB per unit (docs/USAGE_BILLING.md)
//   both -> org_store.TIER_TOKEN_LIMITS: tokens per 5-hour window (burstTokens) and per week
//           (weeklyTokens, resets Wednesday 15:00 Asia/Bangkok)
// Domain A copies these numbers instead of importing them: the two domains share no code.
// scripts/check_domain_boundary.py fails CI if the copies drift.

export type TierId = "free" | "paid";

export interface Tier {
  id: TierId;
  name: string;
  price: string;
  priceNote: string;
  dailyLimit: number; // 0 means no daily cap
  burstTokens: number; // tokens per 5-hour window, opened by the first request
  weeklyTokens: number; // tokens per week, resets Wednesday 15:00 Asia/Bangkok
  unitPriceThb: number;
  summary: string;
  cta: string;
}

export const TIERS: readonly Tier[] = [
  {
    id: "free",
    name: "ฟรี",
    price: "฿0",
    priceNote: "ไม่ต้องใช้บัตร",
    dailyLimit: 100,
    burstTokens: 15000,
    weeklyTokens: 50000,
    unitPriceThb: 0,
    summary: "สำหรับคนเดียวที่อยากลอง LCA บนเครื่องตัวเอง",
    cta: "ขอคีย์ฟรี",
  },
  {
    id: "paid",
    name: "จ่ายตามการใช้งาน",
    price: "฿0.10",
    priceNote: "ต่อคำขอ คิดตามที่ใช้จริง",
    dailyLimit: 0,
    burstTokens: 200000,
    weeklyTokens: 1000000,
    unitPriceThb: 0.1,
    summary: "สำหรับใช้ทำงานทุกวัน ไม่จำกัดจำนวนคำขอต่อวัน",
    cta: "ขอคีย์แบบจ่ายตามการใช้งาน",
  },
];

export type Cell = boolean | string;

export interface FeatureRow {
  feature: string;
  free: Cell;
  paid: Cell;
}

export const FEATURES: readonly FeatureRow[] = [
  { feature: "รันโมเดลบนเครื่องผ่าน Ollama", free: true, paid: true },
  { feature: "โค้ดอยู่บนเครื่องของคุณ", free: true, paid: true },
  { feature: "คำขอต่อวัน", free: "100", paid: "ไม่จำกัดรายวัน" },
  { feature: "token ต่อ 5 ชั่วโมง", free: "15,000", paid: "200,000" },
  { feature: "token ต่อสัปดาห์ (รีเซ็ตพุธ 15:00 น.)", free: "50,000", paid: "1,000,000" },
  { feature: "ใช้โมเดลคลาวด์ด้วยคีย์ผู้ให้บริการของคุณเอง", free: true, paid: true },
  { feature: "เข้าเครื่องจากข้างนอกผ่าน Cloudflare Tunnel", free: true, paid: true },
  { feature: "ประวัติการใช้งานแยกตามคีย์", free: true, paid: true },
  { feature: "คิดเงินตามการใช้งาน", free: false, paid: true },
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

// FAQ on the home page. Answers describe what the product does today, nothing planned.
export const FAQ = [
  {
    id: "code-leaves",
    q: "โค้ดของฉันออกจากเครื่องไหม",
    a: "ไม่ออก โมเดลรันบนเครื่องของคุณผ่าน Ollama ข้อความและโค้ดจะถูกส่งออกไปก็ต่อเมื่อคุณเพิ่มผู้ให้บริการคลาวด์ด้วยคีย์ของคุณเอง",
  },
  {
    id: "hardware",
    q: "ต้องใช้เครื่องแรงแค่ไหน",
    a: "LCA ใช้โมเดลขนาดเล็ก qwen2.5-coder 1.5b และ 0.5b ซึ่งรันบน CPU ได้ มีการ์ดจอจะตอบเร็วขึ้น",
  },
  {
    id: "access-key",
    q: "Access Key คืออะไร และเก็บไว้ที่ไหน",
    a: "เป็นคีย์ที่เครื่อง LCA ใช้ตรวจว่าใครเข้าได้ ทุกคำขอต้องมีคีย์ บนเว็บนี้คีย์อยู่ในเบราว์เซอร์ของคุณเท่านั้น ปิดแท็บแล้วหายไป เว้นแต่คุณเลือกให้จำไว้",
  },
  {
    id: "remote",
    q: "ใช้งานตอนไม่อยู่หน้าเครื่องได้ไหม",
    a: "ได้ Cloudflare Tunnel เปิดเครื่องของคุณผ่าน HTTPS โดยไม่ต้องเปิดพอร์ตบนเราเตอร์ ใช้ Workspace จากเบราว์เซอร์ไหนก็ได้ที่มีคีย์",
  },
  {
    id: "billing",
    q: "จ่ายเงินอย่างไร",
    a: "ตอนนี้ระบบชำระเงินยังไม่เปิด ราคาบนหน้านี้เป็นตัวเลขวางแผน คีย์แบบจ่ายตามการใช้งานออกให้ด้วยมือ",
  },
] as const;

/** "15,000": thousands separators for token counts. */
export function formatTokens(n: number): string {
  return n.toLocaleString("en-US");
}

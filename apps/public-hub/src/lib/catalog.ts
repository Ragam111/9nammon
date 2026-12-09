// Public product catalog. Plain data, no network calls.
//
// Tier limits mirror the values the core enforces today, so the page never promises more
// than the product does:
//   free -> org_store.TIER_DAILY_LIMIT["free"] = 100 requests a day
//   paid, max -> TIER_DAILY_LIMIT = 0 (no daily cap); usage_store TIER_UNIT_PRICE = 0.10
//   all  -> org_store.TIER_TOKEN_LIMITS: tokens per 5-hour window (burstTokens) and per calendar
//           month (monthlyTokens, resets on the 1st at 00:00 Asia/Bangkok)
//   every new Google account -> org_store.ACCOUNT_BONUS_TOKENS once (BONUS_TOKENS below)
// All keys of one Google account share one package: more keys never mean more tokens.
// Domain A copies these numbers instead of importing them: the two domains share no code.
// scripts/check_domain_boundary.py fails CI if the copies drift.

export type TierId = "free" | "paid" | "max";

export interface Tier {
  id: TierId;
  name: string;
  price: string;
  priceNote: string;
  dailyLimit: number; // 0 means no daily cap
  burstTokens: number; // tokens per 5-hour window, opened by the first request
  monthlyTokens: number; // tokens per calendar month, resets on the 1st at 00:00 Asia/Bangkok
  unitPriceThb: number;
  summary: string;
  cta: string;
}

/** One-time sign-up bonus per Google account, used after the month's tokens run out. */
export const BONUS_TOKENS = 5000000;

export const TIERS: readonly Tier[] = [
  {
    id: "free",
    name: "ฟรี",
    price: "฿0",
    priceNote: "ไม่ต้องใช้บัตร",
    dailyLimit: 100,
    burstTokens: 200000,
    monthlyTokens: 20000000,
    unitPriceThb: 0,
    summary: "API Key ฟรี 20M token ต่อเดือน เข้าสู่ระบบด้วย Google แล้วใช้ได้เลย",
    cta: "รับ API Key ฟรี",
  },
  {
    id: "paid",
    name: "50M",
    price: "เร็วๆ นี้",
    priceNote: "ยังไม่ประกาศราคา",
    dailyLimit: 0,
    burstTokens: 500000,
    monthlyTokens: 50000000,
    unitPriceThb: 0.1,
    summary: "50M token ต่อเดือน สำหรับใช้ทำงานทุกวัน ไม่จำกัดจำนวนคำขอต่อวัน",
    cta: "สนใจแพ็กเกจ 50M",
  },
  {
    id: "max",
    name: "1000M",
    price: "เร็วๆ นี้",
    priceNote: "ยังไม่ประกาศราคา",
    dailyLimit: 0,
    burstTokens: 2000000,
    monthlyTokens: 1000000000,
    unitPriceThb: 0.1,
    summary: "1000M token ต่อเดือน สำหรับทีมและเอเจนต์ที่รันต่อเนื่อง",
    cta: "สนใจแพ็กเกจ 1000M",
  },
];

/** "ฟรี", "50M", "1000M": the package name for a tier the core reports. */
export function planName(tier: string): string {
  return tier === "free" ? "ฟรี" : (TIERS.find((t) => t.id === tier)?.name ?? tier);
}

/** "20M", "1000M", "200K": short token counts for package names and bars. */
export function shortTokens(n: number): string {
  if (n >= 1_000_000 && n % 1_000_000 === 0) return `${n / 1_000_000}M`;
  if (n >= 1000 && n % 1000 === 0) return `${n / 1000}K`;
  return n.toLocaleString("en-US");
}

export type Cell = boolean | string;

export interface FeatureRow {
  feature: string;
  free: Cell;
  paid: Cell;
  max: Cell;
}

export const FEATURES: readonly FeatureRow[] = [
  { feature: "รันโมเดลบนเครื่องผ่าน Ollama", free: true, paid: true, max: true },
  { feature: "โค้ดอยู่บนเครื่องของคุณ", free: true, paid: true, max: true },
  { feature: "token ต่อเดือน (รีเซ็ตวันที่ 1)", free: "20M", paid: "50M", max: "1000M" },
  { feature: "token ต่อ 5 ชั่วโมง (กันใช้พรวดเดียว)", free: "200K", paid: "500K", max: "2M" },
  { feature: "คำขอต่อวัน", free: "100", paid: "ไม่จำกัดรายวัน", max: "ไม่จำกัดรายวัน" },
  { feature: "โบนัสบัญชีใหม่ครั้งเดียว", free: "5M", paid: "5M", max: "5M" },
  { feature: "ทุกคีย์ของบัญชีใช้โควตาเดียวกัน", free: true, paid: true, max: true },
  { feature: "เข้าเครื่องจากข้างนอกผ่าน Cloudflare Tunnel", free: true, paid: true, max: true },
  { feature: "ประวัติการใช้งานแยกตามคีย์", free: true, paid: true, max: true },
];

// Home page copy (Thai). Only claims the product makes good on today: no customers, no stats.
export const PILLARS = [
  {
    title: "รันบนเครื่องคุณเอง",
    body: "โมเดลทำงานบนฮาร์ดแวร์ของคุณผ่าน Ollama โค้ดไม่ถูกส่งไปไหน เว้นแต่คุณเพิ่มผู้ให้บริการคลาวด์เอง",
  },
  {
    title: "หนึ่งคีย์ หนึ่งด่าน",
    body: "ทุกคำขอที่เข้าเครื่อง LCA ของคุณต้องมีคีย์ของบัญชี บนเว็บเข้าสู่ระบบด้วย Google ส่วน Terminal และ Agent ใช้ API Key จาก Console",
  },
  {
    title: "ใช้เครื่องคุณได้จากทุกที่",
    body: "Cloudflare Tunnel เปิดเครื่องของคุณผ่าน HTTPS ใช้งานได้แม้ไม่ได้นั่งอยู่หน้าเครื่อง",
  },
] as const;

export const STEPS = [
  { title: "ติดตั้ง LCA", body: "ดาวน์โหลดตัวติดตั้งสำหรับ Windows แล้วให้ Ollama โหลดโมเดลขนาดเล็กที่เครื่องรับไหว" },
  { title: "รับ API Key", body: `เข้าสู่ระบบด้วย Google รับคีย์ฟรี ${shortTokens(TIERS[0].monthlyTokens)} token ต่อเดือน วันละ ${TIERS[0].dailyLimit} คำขอ` },
  { title: "เริ่มถามเรื่องโค้ด", body: "เปิด Workspace แล้วถามได้เลย ไม่ต้องใส่คีย์ หรือเรียก API จากโปรแกรมของคุณด้วย API Key จาก Console" },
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
    q: "ต้องใส่ Access Key บนเว็บไหม",
    a: "ไม่ต้อง บนเว็บเข้าสู่ระบบด้วย Google อย่างเดียว เว็บสร้างคีย์ Web Chat ให้บัญชีเองและเก็บไว้ในเบราว์เซอร์นี้ ส่วนคีย์สำหรับ Terminal และ Agent สร้างและเพิกถอนได้ใน Console หลังเข้าสู่ระบบ",
  },
  {
    id: "remote",
    q: "ใช้งานตอนไม่อยู่หน้าเครื่องได้ไหม",
    a: "ได้ Cloudflare Tunnel เปิดเครื่องของคุณผ่าน HTTPS โดยไม่ต้องเปิดพอร์ตบนเราเตอร์ ใช้ Workspace จากเบราว์เซอร์ไหนก็ได้ที่เข้าสู่ระบบด้วย Google",
  },
  {
    id: "fair-use",
    q: "สร้างหลายคีย์หรือหลายบัญชีเพื่อได้ token เพิ่มได้ไหม",
    a: "ไม่ได้ ทุกคีย์ของบัญชี Google เดียวใช้โควตาก้อนเดียวกัน ลบคีย์แล้วสร้างใหม่ยอดก็ไม่รีเซ็ต โบนัสได้ครั้งเดียวต่อบัญชี และโอน token ให้คนอื่นไม่ได้",
  },
  {
    id: "billing",
    q: "จ่ายเงินอย่างไร",
    a: "ตอนนี้ระบบชำระเงินยังไม่เปิดและยังไม่ประกาศราคาแพ็กเกจ 50M และ 1000M ผู้ดูแลย้ายบัญชีเข้าแพ็กเกจให้ด้วยมือ",
  },
] as const;

/** "15,000": thousands separators for token counts. */
export function formatTokens(n: number): string {
  return n.toLocaleString("en-US");
}

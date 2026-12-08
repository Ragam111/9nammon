// Quota telemetry from the core (Hybrid Dual-Window Quota): the `quota` object that coreApi.ts
// gets back from chat replies, 429s and whoami. Plain parsing and Thai text, no network calls.
//
//   burst          tokens in the 5-hour window opened by the key's first request
//   monthly        tokens since the 1st of the month, 00:00 Asia/Bangkok
//   plan           the Google account's package and its one-time bonus (null for admin keys)
//   dailyRequests  requests today (free only; null when the tier has no daily cap)

export interface QuotaMeter {
  used: number;
  limit: number;
  /** 0..100, as the core computed it. */
  percent: number;
  /** ISO time the meter resets, or null (a burst window that has not started). */
  resetsAt: string | null;
}

export type QuotaBlock = "burst" | "monthly" | "daily_requests";

export type PlanTier = "free" | "paid" | "max";

export interface QuotaPlan {
  tier: PlanTier;
  /** Account keys share one quota; an admin-issued key has its own. */
  scope: "account" | "key";
  bonus: { granted: number; remaining: number } | null;
}

export interface Quota {
  burst: QuotaMeter;
  monthly: QuotaMeter;
  dailyRequests: QuotaMeter | null;
  blockedBy: QuotaBlock | null;
  plan: QuotaPlan | null;
}

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) && v >= 0 ? v : null);

function meter(raw: unknown): QuotaMeter | null {
  if (!raw || typeof raw !== "object") return null;
  const m = raw as Record<string, unknown>;
  const used = num(m.used);
  const limit = num(m.limit);
  if (used === null || limit === null) return null;
  const pct = num(m.percent) ?? (limit > 0 ? (used * 100) / limit : 0);
  const resetsAt = typeof m.resets_at === "string" && !Number.isNaN(Date.parse(m.resets_at)) ? m.resets_at : null;
  return { used, limit, percent: Math.min(100, Math.round(pct)), resetsAt };
}

function plan(raw: unknown): QuotaPlan | null {
  if (!raw || typeof raw !== "object") return null;
  const p = raw as Record<string, unknown>;
  if (p.tier !== "free" && p.tier !== "paid" && p.tier !== "max") return null;
  let bonus: QuotaPlan["bonus"] = null;
  if (p.bonus && typeof p.bonus === "object") {
    const b = p.bonus as Record<string, unknown>;
    const granted = num(b.granted);
    const remaining = num(b.remaining);
    if (granted !== null && remaining !== null) bonus = { granted, remaining: Math.min(granted, remaining) };
  }
  return { tier: p.tier, scope: p.scope === "account" ? "account" : "key", bonus };
}

/** The core's `quota` object, or null when it is missing or malformed (an older gateway). */
export function parseQuota(raw: unknown): Quota | null {
  if (!raw || typeof raw !== "object") return null;
  const q = raw as Record<string, unknown>;
  const burst = meter(q.burst);
  const monthly = meter(q.monthly);
  if (!burst || !monthly) return null;
  const blocked = q.blocked_by;
  return {
    burst,
    monthly,
    dailyRequests: meter(q.daily_requests),
    blockedBy: blocked === "burst" || blocked === "monthly" || blocked === "daily_requests" ? blocked : null,
    plan: plan(q.plan),
  };
}

const BKK = "Asia/Bangkok";

/** "19:12 น." when the reset is today in Bangkok, else "พ. 9 ธ.ค. 15:00 น.". */
export function resetText(iso: string, now: Date = new Date()): string {
  const at = new Date(iso);
  const day = (d: Date) => d.toLocaleDateString("en-CA", { timeZone: BKK });
  const time = at.toLocaleTimeString("th-TH", { timeZone: BKK, hour: "2-digit", minute: "2-digit", hour12: false });
  if (day(at) === day(now)) return `${time} น.`;
  const date = at.toLocaleDateString("th-TH", { timeZone: BKK, weekday: "short", day: "numeric", month: "short" });
  return `${date} ${time} น.`;
}

export interface QuotaBarView {
  label: string;
  percent: number;
  detail: string;
  tone: "ok" | "warn" | "bad";
}

const fmt = (n: number) => n.toLocaleString("en-US");

function bar(label: string, m: QuotaMeter, unit: string, idle: string, now: Date): QuotaBarView {
  const tone = m.percent >= 100 ? "bad" : m.percent >= 80 ? "warn" : "ok";
  const resets = m.resetsAt ? `รีเซ็ต ${resetText(m.resetsAt, now)}` : idle;
  return { label, percent: m.percent, detail: `${fmt(m.used)} / ${fmt(m.limit)} ${unit} · ${resets}`, tone };
}

/** The bars the Workspace sidebar and the Console show: 5-hour, this month, then daily requests (free). */
export function quotaBars(q: Quota, now: Date = new Date()): QuotaBarView[] {
  const out = [
    bar("5 ชั่วโมง", q.burst, "token", "เริ่มนับเมื่อส่งคำขอแรก", now),
    bar("เดือนนี้", q.monthly, "token", "", now),
  ];
  const bonus = q.plan?.bonus;
  if (bonus && bonus.granted > 0) {
    const used = bonus.granted - bonus.remaining;
    const percent = Math.min(100, Math.round((used * 100) / bonus.granted));
    out.push({
      label: "โบนัสครั้งเดียว",
      percent,
      detail: `เหลือ ${fmt(bonus.remaining)} / ${fmt(bonus.granted)} token · ใช้หลังโควตาเดือนนี้หมด`,
      tone: bonus.remaining === 0 ? "bad" : "ok",
    });
  }
  if (q.dailyRequests) out.push(bar("คำขอวันนี้", q.dailyRequests, "ครั้ง", "", now));
  return out;
}

/** Why a 429 happened and when it unlocks, in plain Thai. */
export function quotaBlockedText(q: Quota | null, now: Date = new Date()): string {
  const when = (m: QuotaMeter | null | undefined) => (m?.resetsAt ? ` ปลดล็อก ${resetText(m.resetsAt, now)}` : "");
  switch (q?.blockedBy) {
    case "burst":
      return `ใช้ครบโควตา 5 ชั่วโมงแล้ว${when(q.burst)}`;
    case "monthly":
      return `ใช้ครบโควตาของเดือนนี้และโบนัสแล้ว${when(q.monthly)} (รีเซ็ตทุกวันที่ 1 เวลา 00:00 น.)`;
    case "daily_requests":
      return `ใช้ครบจำนวนคำขอของวันนี้แล้ว${when(q.dailyRequests)} หรือดูแพ็กเกจ 50M / 1000M`;
    default:
      return "คีย์นี้ใช้ครบโควตาแล้ว ลองใหม่ภายหลัง หรือดูแพ็กเกจ 50M / 1000M";
  }
}

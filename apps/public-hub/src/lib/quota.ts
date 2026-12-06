// Quota telemetry from the core (Hybrid Dual-Window Quota): the `quota` object that coreApi.ts
// gets back from chat replies, 429s and whoami. Plain parsing and Thai text, no network calls.
//
//   burst          tokens in the 5-hour window opened by the key's first request
//   weekly         tokens since the last Wednesday 15:00 Asia/Bangkok
//   dailyRequests  requests today (free only; null when the tier has no daily cap)

export interface QuotaMeter {
  used: number;
  limit: number;
  /** 0..100, as the core computed it. */
  percent: number;
  /** ISO time the meter resets, or null (a burst window that has not started). */
  resetsAt: string | null;
}

export type QuotaBlock = "burst" | "weekly" | "daily_requests";

export interface Quota {
  burst: QuotaMeter;
  weekly: QuotaMeter;
  dailyRequests: QuotaMeter | null;
  blockedBy: QuotaBlock | null;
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

/** The core's `quota` object, or null when it is missing or malformed (an older gateway). */
export function parseQuota(raw: unknown): Quota | null {
  if (!raw || typeof raw !== "object") return null;
  const q = raw as Record<string, unknown>;
  const burst = meter(q.burst);
  const weekly = meter(q.weekly);
  if (!burst || !weekly) return null;
  const blocked = q.blocked_by;
  return {
    burst,
    weekly,
    dailyRequests: meter(q.daily_requests),
    blockedBy: blocked === "burst" || blocked === "weekly" || blocked === "daily_requests" ? blocked : null,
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

/** The bars the Workspace sidebar and the Console show: 5-hour, weekly, then daily requests (free). */
export function quotaBars(q: Quota, now: Date = new Date()): QuotaBarView[] {
  const out = [
    bar("5 ชั่วโมง", q.burst, "token", "เริ่มนับเมื่อส่งคำขอแรก", now),
    bar("สัปดาห์นี้", q.weekly, "token", "", now),
  ];
  if (q.dailyRequests) out.push(bar("คำขอวันนี้", q.dailyRequests, "ครั้ง", "", now));
  return out;
}

/** Why a 429 happened and when it unlocks, in plain Thai. */
export function quotaBlockedText(q: Quota | null, now: Date = new Date()): string {
  const when = (m: QuotaMeter | null | undefined) => (m?.resetsAt ? ` ปลดล็อก ${resetText(m.resetsAt, now)}` : "");
  switch (q?.blockedBy) {
    case "burst":
      return `ใช้ครบโควตา 5 ชั่วโมงแล้ว${when(q.burst)}`;
    case "weekly":
      return `ใช้ครบโควตาของสัปดาห์นี้แล้ว${when(q.weekly)} (รีเซ็ตทุกวันพุธ 15:00 น.)`;
    case "daily_requests":
      return `ใช้ครบจำนวนคำขอของวันนี้แล้ว${when(q.dailyRequests)} หรืออัปเกรดเป็นแบบจ่ายตามการใช้งาน`;
    default:
      return "คีย์นี้ใช้ครบโควตาแล้ว ลองใหม่ภายหลัง หรืออัปเกรดเป็นแบบจ่ายตามการใช้งาน";
  }
}

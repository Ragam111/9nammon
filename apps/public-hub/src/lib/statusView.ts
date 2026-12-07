// Plain Thai wording for the status page (and, in step 8, the access page). Pure, no I/O:
// the checks themselves live in coreApi.ts. Every state keeps a text label next to its color.

import { baht } from "./console.ts";
import type { ChatResult, KeyCheck, NodeHealth } from "./coreApi.ts";
import { quotaBlockedText } from "./quota.ts";

export type Tone = "ok" | "warn" | "bad" | "muted";

export interface StatusLine {
  tone: Tone;
  label: string;
  detail: string;
}

export function healthLine(h: NodeHealth | "checking", configured: boolean): StatusLine {
  if (!configured)
    return {
      tone: "muted",
      label: "ยังไม่ได้เชื่อมต่อ",
      detail: "เว็บนี้ยังไม่ได้ตั้งค่าที่อยู่ของเครื่อง LCA (VITE_CORE_API_URL ว่างอยู่)",
    };
  switch (h) {
    case "checking":
      return { tone: "muted", label: "กำลังตรวจ…", detail: "กำลังถามสถานะจากเครื่อง LCA" };
    case "online":
      return { tone: "ok", label: "ออนไลน์", detail: "เครื่อง LCA ทำงานปกติ พร้อมรับคำขอ" };
    case "degraded":
      return {
        tone: "warn",
        label: "ทำงานไม่เต็มที่",
        detail: "เกตเวย์ตอบอยู่ แต่บางส่วน (เช่น โมเดล) ยังไม่พร้อม คำขออาจช้าหรือล้มเหลว",
      };
    case "offline":
      return {
        tone: "bad",
        label: "ออฟไลน์",
        detail: "ติดต่อเครื่อง LCA ไม่ได้ เครื่อง เกตเวย์ หรือ tunnel อาจปิดอยู่",
      };
    default:
      return {
        tone: "warn",
        label: "ตอบกลับไม่ตรงรูปแบบ",
        detail: "มีการตอบกลับ แต่ไม่ใช่สถานะที่คาดไว้ เส้นทางอาจถูก Cloudflare Access กันไว้ หรือเกตเวย์เป็นรุ่นเก่า",
      };
  }
}

export function keyLine(k: KeyCheck | "checking" | "none"): StatusLine {
  if (k === "none")
    return { tone: "muted", label: "ยังไม่มีคีย์ในเบราว์เซอร์นี้", detail: "เชื่อมต่อด้วย Access Key เพื่อตรวจคีย์ของคุณด้วย" };
  if (k === "checking") return { tone: "muted", label: "กำลังตรวจคีย์…", detail: "" };
  switch (k.kind) {
    case "connected": {
      const who = [k.me.username, k.me.tier && `แพ็กเกจ ${k.me.tier}`].filter(Boolean).join(" · ");
      return { tone: "ok", label: "คีย์ใช้งานได้", detail: who || "เครื่องยอมรับคีย์นี้" };
    }
    case "invalid":
      return { tone: "bad", label: "คีย์ใช้ไม่ได้", detail: "เครื่องไม่ยอมรับคีย์นี้ ตรวจคีย์อีกครั้ง หรือขอคีย์ใหม่จากผู้ดูแล" };
    case "offline":
      return { tone: "bad", label: "ตรวจคีย์ไม่ได้", detail: "ติดต่อเครื่อง LCA ไม่ได้ในตอนนี้" };
    case "unconfigured":
      return { tone: "muted", label: "ยังไม่ได้เชื่อมต่อ", detail: "เว็บนี้ยังไม่ได้ตั้งค่าที่อยู่ของเครื่อง LCA" };
    default:
      return { tone: "warn", label: "เครื่องตอบข้อผิดพลาด", detail: `รหัส ${k.status} ลองใหม่อีกครั้งในอีกสักครู่` };
  }
}

/**
 * Message for a failed key check on #/access. `health` is the public status fetched first:
 * a node that answers health but not the key check is most likely blocked by Cloudflare
 * Access on the key route (the browser sees a redirect it may not follow, i.e. "offline").
 */
export function accessError(k: Exclude<KeyCheck, { kind: "connected" }>, health: NodeHealth | "checking"): string {
  switch (k.kind) {
    case "invalid":
      return "เครื่องไม่ยอมรับคีย์นี้ ตรวจว่าคัดลอกมาครบ หรือขอคีย์ใหม่จากผู้ดูแล";
    case "unconfigured":
      return "เว็บนี้ยังไม่ได้เชื่อมกับเครื่อง LCA (VITE_CORE_API_URL ว่างอยู่)";
    case "offline":
      return health === "online"
        ? "เครื่องออนไลน์ แต่การตรวจคีย์ถูกกั้นไว้ น่าจะเป็น Cloudflare Access ที่ยังไม่ได้ยกเว้นเส้นทางตรวจคีย์ แจ้งผู้ดูแลระบบ"
        : "ติดต่อเครื่อง LCA ไม่ได้ ตรวจว่าเครื่อง เกตเวย์ และ tunnel เปิดอยู่ แล้วลองใหม่";
    default:
      return k.status === 429
        ? "ตรวจคีย์ถี่เกินไป รอสักครู่แล้วลองใหม่"
        : `เครื่องตอบกลับข้อผิดพลาด (รหัส ${k.status}) ลองใหม่อีกครั้งในอีกสักครู่`;
  }
}

/** Soft, plain Thai text for a chat that didn't get an answer. Null for "ok"/"invalid" (handled by the caller). */
export function chatErrorText(r: ChatResult): string | null {
  switch (r.kind) {
    case "ok":
    case "invalid":
      return null;
    case "quota":
      return quotaBlockedText(r.quota);
    case "credit":
      return r.credit
        ? `เครดิตไม่พอสำหรับคำขอนี้ (เหลือ ${baht(r.credit.availableSatang)}) เติมเครดิตแล้วลองใหม่ ดูยอดที่ Console › การใช้งานและเครดิต`
        : "บัญชีนี้ยังไม่มีเครดิต เติมเครดิตก่อนใช้คีย์ของบัญชี ดูที่ Console › การใช้งานและเครดิต";
    case "rateLimited":
      return `ส่งถี่เกินไป รอ ${r.retryAfter} วินาทีแล้วลองใหม่ ครั้งนี้ไม่นับโควตา`;
    case "busy":
      return "เครื่องกำลังตอบคนอื่นอยู่ ลองส่งใหม่อีกครู่ ครั้งนี้ไม่นับโควตา";
    case "model":
      return `โมเดล ${r.model || ""} ไม่ตอบ อาจกำลังโหลด หมดเวลา หรือยังไม่ได้ติดตั้ง ครั้งนี้ไม่นับโควตา`;
    case "modelNotAllowed":
      return `เครื่องนี้ไม่มีโมเดลที่เลือก เปลี่ยนกลับเป็นค่าเริ่มต้นแล้ว${r.models.length ? ` (${r.models.join(", ")})` : ""}`;
    case "offline":
      return "ติดต่อเครื่อง LCA ไม่ได้ หรือรอนานเกินไป ตรวจว่าเครื่อง เกตเวย์ และ tunnel เปิดอยู่";
    case "rejected":
      return `เครื่องไม่รับคำขอนี้: ${r.message}`;
    case "unconfigured":
      return "เว็บนี้ยังไม่ได้เชื่อมกับเครื่อง LCA";
    default:
      return `เครื่องตอบกลับข้อผิดพลาด (รหัส ${r.status}) ลองใหม่อีกครั้ง`;
  }
}

// Plain Thai wording for the status page (and, in step 8, the access page). Pure, no I/O:
// the checks themselves live in coreApi.ts. Every state keeps a text label next to its color.

import type { KeyCheck, NodeHealth } from "./coreApi.ts";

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

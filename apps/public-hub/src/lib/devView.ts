// Thai messages for the developer login page (F5), kept apart from the component so tests
// can check every gateway error has a sentence.
import type { DevResult } from "./coreApi.ts";

const ERRORS: Record<string, string> = {
  enroll_refused: "ชื่อผู้ใช้ รหัสผ่าน หรือรหัสลงทะเบียนไม่ถูกต้อง (หรือรหัสหมดอายุแล้ว)",
  key_not_accepted: "กุญแจนี้ใช้ไม่ได้ ลองกุญแจอื่น หรือเริ่มใหม่อีกครั้ง",
  login_refused: "ยืนยันตัวตนไม่สำเร็จ ตรวจชื่อผู้ใช้และใช้กุญแจที่ลงทะเบียนไว้",
  challenge_expired: "หมดเวลา กรุณาเริ่มใหม่อีกครั้ง",
  too_many_attempts: "ลองหลายครั้งเกินไป รอสักครู่แล้วลองใหม่",
  webauthn_not_configured: "เครื่อง LCA ยังไม่ได้เปิดการเข้าสู่ระบบด้วยกุญแจ",
  dev_session_required: "หมดเวลาเข้าสู่ระบบ กรุณาเข้าสู่ระบบใหม่",
  dev_store_unavailable: "ฐานข้อมูลผู้พัฒนาไม่พร้อม ลองใหม่ภายหลัง",
  refused: "ทำรายการนี้ไม่ได้ (เช่น ลบกุญแจอันสุดท้าย หรือมีกุญแจครบ 10 อันแล้ว)",
};

export function devErrorText(r: Exclude<DevResult, { kind: "ok" }>): string {
  if (r.kind === "unconfigured") return "เว็บนี้ยังไม่ได้ตั้งค่าที่อยู่เครื่อง LCA";
  if (r.kind === "offline") return "ติดต่อเครื่อง LCA ไม่ได้ในตอนนี้";
  return ERRORS[r.error] ?? `ทำรายการไม่สำเร็จ (${r.status})`;
}

/** What a WebAuthn DOMException means to the person holding the key. */
export function ceremonyErrorText(err: unknown): string {
  const name = err && typeof err === "object" && "name" in err ? String((err as { name: unknown }).name) : "";
  if (name === "NotAllowedError") return "ยกเลิกแล้ว หรือไม่ได้แตะกุญแจทันเวลา";
  if (name === "InvalidStateError") return "กุญแจนี้ลงทะเบียนไว้แล้ว";
  if (name === "SecurityError") return "เบราว์เซอร์ไม่อนุญาตกุญแจบนหน้านี้ (ต้องเปิดจาก https://lcacode.com)";
  if (name === "NotSupportedError") return "กุญแจนี้ไม่รองรับวิธีเข้ารหัสที่ใช้ (ES256, EdDSA หรือ RS256)";
  return "ใช้กุญแจไม่สำเร็จ ลองอีกครั้ง";
}

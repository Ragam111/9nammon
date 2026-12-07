// Console data that is not a network call: Terminal snippets, the credit status and key-check
// wording. The checks themselves go through coreApi.ts. Credits and per-request spending arrive
// with F5b (docs/AUTH_AND_BILLING_SPEC.md); until then the Console says so instead of showing zeros.

import { coreUrl } from "./coreApi.ts";

/** The environment variable the Terminal snippets read the key from, so it never sits in shell history. */
export const KEY_ENV = "LCA_API_KEY";

export function terminalSnippets(base: string | null) {
  const auth = `-H "Authorization: Bearer $${KEY_ENV}"`;
  return [
    {
      lang: "setup",
      label: "ตั้งคีย์",
      code: `# วางคีย์ตอนถูกถาม (ไม่ค้างในประวัติคำสั่ง)\nread -rs ${KEY_ENV} && export ${KEY_ENV}`,
    },
    { lang: "quota", label: "ดูโควตา", code: `curl -s ${coreUrl(base, "quota")} \\\n  ${auth}` },
    {
      lang: "chat",
      label: "ถามหนึ่งครั้ง",
      code: `curl -s ${coreUrl(base, "chat")} \\\n  ${auth} \\\n  -H "Content-Type: application/json" \\\n  -d '{"messages":[{"role":"user","content":"hello"}],"model":"auto"}'`,
    },
  ] as const;
}

export interface CreditStatus {
  available: boolean;
  label: string;
  detail: string;
}

/** Credits are not live yet: say that plainly, never show a made-up balance. */
export const CREDIT_STATUS: CreditStatus = {
  available: false,
  label: "ยังไม่เปิด",
  detail:
    "ยอดเครดิตและประวัติการใช้จ่ายรายครั้งจะเปิดพร้อมการเข้าสู่ระบบด้วย Google ตอนนี้แพ็กเกจฟรีใช้ตามโควตา และแพ็กเกจจ่ายตามการใช้งานคิดค่าบริการโดยผู้ดูแล",
};

export type KeyHealth = "unchecked" | "checking" | "ok" | "invalid" | "offline" | "error";

/** Badge wording for a key's live check. */
export function keyHealthBadge(s: KeyHealth): { tone: "ok" | "bad" | "warn" | "neutral"; label: string } {
  switch (s) {
    case "ok":
      return { tone: "ok", label: "ใช้งานได้" };
    case "invalid":
      return { tone: "bad", label: "ถูกปฏิเสธ" };
    case "offline":
      return { tone: "warn", label: "ตรวจไม่ได้" };
    case "error":
      return { tone: "warn", label: "เครื่องตอบผิดพลาด" };
    case "checking":
      return { tone: "neutral", label: "กำลังตรวจ…" };
    default:
      return { tone: "neutral", label: "ยังไม่ได้ตรวจ" };
  }
}

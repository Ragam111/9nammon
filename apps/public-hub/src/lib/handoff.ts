// Hero prompt -> workspace handoff. The home page never sends anything: it parks the text in
// sessionStorage (this tab only), the workspace reads it once, prefills the composer and
// the person presses Send. Nothing leaves the browser here.

export const HANDOFF_KEY = "lca.handoff";
export const HANDOFF_MAX = 4000; // characters; the composer allows 16000, a hero prompt is short

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

function session(): Store | null {
  try {
    return globalThis.sessionStorage ?? null;
  } catch {
    return null;
  }
}

/** Store the text for the workspace. Returns false if there is nothing to hand over. */
export function saveHandoff(text: string, store: Store | null = session()): boolean {
  const value = text.trim().slice(0, HANDOFF_MAX);
  if (!value || !store) return false;
  try {
    store.setItem(HANDOFF_KEY, value);
    return true;
  } catch {
    return false; // storage blocked or full: the workspace just opens empty
  }
}

/** Read and clear the handed-over text: a reload never prefills it twice. */
export function takeHandoff(store: Store | null = session()): string {
  if (!store) return "";
  try {
    const value = store.getItem(HANDOFF_KEY) ?? "";
    store.removeItem(HANDOFF_KEY);
    return value.slice(0, HANDOFF_MAX);
  } catch {
    return "";
  }
}

/** Read without clearing (safe to call twice, e.g. React StrictMode in development). */
export function peekHandoff(store: Store | null = session()): string {
  try {
    return (store?.getItem(HANDOFF_KEY) ?? "").slice(0, HANDOFF_MAX);
  } catch {
    return "";
  }
}

export function clearHandoff(store: Store | null = session()): void {
  try {
    store?.removeItem(HANDOFF_KEY);
  } catch {
    // nothing to clear
  }
}

/** Starter prompts shown as chips under the hero box. */
export const PROMPT_CHIPS: readonly { label: string; text: string }[] = [
  { label: "แก้บั๊ก", text: "ช่วยหาสาเหตุและแก้บั๊กในโค้ดนี้:\n\n" },
  { label: "เขียนเทสต์", text: "ช่วยเขียน unit test ให้ฟังก์ชันนี้ ครอบคลุมกรณีขอบ:\n\n" },
  { label: "อธิบายโค้ด", text: "ช่วยอธิบายว่าโค้ดนี้ทำงานอย่างไร ทีละส่วน:\n\n" },
  { label: "SEARCH/REPLACE", text: "ช่วยแก้โค้ดนี้ ตอบเป็นบล็อก SEARCH/REPLACE เท่านั้น:\n\n" },
];

// Small pure helpers for the Workspace page.
import type { ModelInfo } from "./coreApi";
import type { Conversation } from "./history";

/** Conversations whose title or text contains the query (case-insensitive). */
export function filterConversations(list: Conversation[], query: string): Conversation[] {
  const q = query.trim().toLowerCase();
  if (!q) return list;
  return list.filter((c) => c.title.toLowerCase().includes(q) || c.messages.some((m) => m.content.toLowerCase().includes(q)));
}

/** "qwen2.5-coder:1.5b" -> "qwen2.5-coder 1.5b": the way people say the model's name. */
export function modelLabel(model: string): string {
  return model.replace(":", " ");
}

/** The model's display name: the node's label ("LCA AI") when it sent one, else modelLabel. */
export function modelName(model: string, info?: Record<string, ModelInfo>): string {
  return info?.[model]?.label ?? modelLabel(model);
}

/** "เทรนเอง · 2026-12-09" for the operator's trained model, null for a stock one. */
export function modelNote(model: string, info?: Record<string, ModelInfo>): string | null {
  const i = info?.[model];
  if (!i?.trained) return null;
  return i.released ? `เทรนเอง · ${i.released}` : "เทรนเอง";
}

/** One line of the model picker: name, the trained note, and which one is the default. */
export function modelOption(model: string, info: Record<string, ModelInfo> | undefined, isDefault: boolean): string {
  const note = modelNote(model, info);
  return `${modelName(model, info)}${note ? ` (${note})` : ""}${isDefault ? " (ค่าเริ่มต้น)" : ""}`;
}

const SIDEBAR_KEY = "lca.sidebar";

/** Whether the desktop sidebar is open; remembered per browser, open by default. */
export function loadSidebarOpen(): boolean {
  try {
    return globalThis.localStorage?.getItem(SIDEBAR_KEY) !== "closed";
  } catch {
    return true;
  }
}

export function saveSidebarOpen(open: boolean): void {
  try {
    globalThis.localStorage?.setItem(SIDEBAR_KEY, open ? "open" : "closed");
  } catch {
    /* blocked storage: the choice lasts for this page view */
  }
}

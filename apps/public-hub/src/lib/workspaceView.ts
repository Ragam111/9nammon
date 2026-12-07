// Small pure helpers for the Workspace page.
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

// Chat history for the workspace, kept in this browser only (localStorage). It never holds
// the Access Key. Pure helpers are exported for tests; load/save guard blocked storage.

import type { ChatMessage } from "./coreApi";

export interface Conversation {
  id: string;
  title: string;
  updated: number;
  messages: ChatMessage[];
}

const KEY = "lca.history.v1";
export const MAX_CONVERSATIONS = 30;
export const MAX_MESSAGES = 40;
const TITLE_CHARS = 48;

export function newConversation(now = Date.now(), id = `c${now.toString(36)}${Math.random().toString(36).slice(2, 6)}`): Conversation {
  return { id, title: "New chat", updated: now, messages: [] };
}

export function titleFrom(text: string): string {
  const line = text.trim().split("\n")[0].replace(/\s+/g, " ");
  if (!line) return "New chat";
  return line.length > TITLE_CHARS ? `${line.slice(0, TITLE_CHARS - 1)}…` : line;
}

export function append(conv: Conversation, message: ChatMessage, now = Date.now()): Conversation {
  const messages = [...conv.messages, message].slice(-MAX_MESSAGES);
  const title = conv.messages.length === 0 && message.role === "user" ? titleFrom(message.content) : conv.title;
  return { ...conv, messages, title, updated: now };
}

export function upsert(list: Conversation[], conv: Conversation): Conversation[] {
  const rest = list.filter((c) => c.id !== conv.id);
  return [conv, ...rest].sort((a, b) => b.updated - a.updated).slice(0, MAX_CONVERSATIONS);
}

function valid(c: unknown): c is Conversation {
  if (!c || typeof c !== "object") return false;
  const v = c as Conversation;
  return (
    typeof v.id === "string" &&
    typeof v.title === "string" &&
    typeof v.updated === "number" &&
    Array.isArray(v.messages) &&
    v.messages.every((m) => (m?.role === "user" || m?.role === "assistant") && typeof m.content === "string")
  );
}

export function parse(raw: string | null): Conversation[] {
  if (!raw) return [];
  try {
    const data = JSON.parse(raw);
    return Array.isArray(data) ? data.filter(valid).slice(0, MAX_CONVERSATIONS) : [];
  } catch {
    return [];
  }
}

export function loadHistory(): Conversation[] {
  try {
    return parse(globalThis.localStorage?.getItem(KEY) ?? null);
  } catch {
    return [];
  }
}

export function saveHistory(list: Conversation[]): void {
  try {
    globalThis.localStorage?.setItem(KEY, JSON.stringify(list.filter((c) => c.messages.length > 0)));
  } catch {
    /* blocked or full storage: history stays for this page view only */
  }
}

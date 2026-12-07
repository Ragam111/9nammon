// Pure helpers behind src/ui/ components, kept free of React and the DOM so node --test can check them.

/** Join class names, skipping empty and false values. */
export function cx(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

/**
 * Roving focus for a horizontal list (tabs, segmented control): the index the arrow, Home
 * and End keys move to, wrapping at both ends. Returns null for keys the list ignores.
 */
export function nextIndex(key: string, current: number, count: number): number | null {
  if (count <= 0) return null;
  switch (key) {
    case "ArrowRight":
      return (current + 1) % count;
    case "ArrowLeft":
      return (current - 1 + count) % count;
    case "Home":
      return 0;
    case "End":
      return count - 1;
    default:
      return null;
  }
}

/** Height for an auto-growing textarea: its content height, kept between min and max pixels. */
export function growHeight(scrollHeight: number, minPx: number, maxPx: number): number {
  return Math.min(Math.max(scrollHeight, minPx), maxPx);
}

export type ToastTone = "ok" | "warn" | "bad" | "info";
export interface Toast {
  id: number;
  tone: ToastTone;
  text: string;
}

/** At most this many toasts show at once; the oldest goes first. */
export const TOAST_LIMIT = 3;
/** How long a toast stays, in ms. Errors stay until closed. */
export const TOAST_MS = 5000;

export type ToastAction = { type: "add"; toast: Toast } | { type: "remove"; id: number };

export function toastReducer(list: Toast[], action: ToastAction): Toast[] {
  if (action.type === "remove") return list.filter((t) => t.id !== action.id);
  return [...list, action.toast].slice(-TOAST_LIMIT);
}

export const toastStays = (tone: ToastTone): boolean => tone === "bad";

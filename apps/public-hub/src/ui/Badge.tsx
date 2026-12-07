import type { ReactNode } from "react";
import { cx } from "./logic";

export type BadgeTone = "ok" | "warn" | "bad" | "neutral" | "accent";

const TONES: Record<BadgeTone, string> = {
  ok: "bg-ok-bg text-ok",
  warn: "bg-warn-bg text-warn",
  bad: "bg-bad-bg text-bad",
  neutral: "bg-surface-2 text-fg",
  accent: "bg-accent-weak text-accent",
};

/** A short status label. The text carries the meaning; the dot only repeats it in color. */
export function Badge({ tone = "neutral", dot = false, children }: { tone?: BadgeTone; dot?: boolean; children: ReactNode }) {
  return (
    <span className={cx("inline-flex items-center gap-1.5 rounded-pill px-2.5 py-0.5 text-sm font-semibold", TONES[tone])}>
      {dot && <span aria-hidden="true" className="size-2 rounded-pill bg-current" />}
      {children}
    </span>
  );
}

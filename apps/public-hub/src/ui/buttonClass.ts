// Button classes, kept apart from Button.tsx so node --test can check them without JSX.
import { cx } from "./logic.ts";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
export type ButtonSize = "sm" | "md";

const BASE =
  "items-center justify-center gap-2 rounded-md font-semibold transition-colors " +
  "disabled:cursor-not-allowed disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:opacity-50";

const VARIANTS: Record<ButtonVariant, string> = {
  primary: "bg-accent text-accent-fg hover:bg-accent-hover",
  secondary: "border border-line bg-surface-raised text-fg hover:bg-surface",
  ghost: "text-fg hover:bg-surface",
  danger: "border border-bad/40 bg-bad-bg text-bad hover:border-bad",
};

// md is 44px tall: the minimum touch target. sm is for dense rows (tables, toolbars).
const SIZES: Record<ButtonSize, string> = {
  sm: "min-h-9 px-3 text-sm",
  md: "min-h-11 px-4 text-md",
};

/**
 * Classes for a button. A caller that hides it at some sizes passes "hidden md:inline-flex";
 * the default "inline-flex" is then left out, because both are display utilities and the
 * stylesheet order, not the class order, would decide which one wins.
 */
export function buttonClass(variant: ButtonVariant = "primary", size: ButtonSize = "md", extra?: string): string {
  const hides = (extra ?? "").split(/\s+/).includes("hidden");
  return cx(hides ? "" : "inline-flex", BASE, VARIANTS[variant], SIZES[size], extra);
}

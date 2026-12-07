import type { ReactNode } from "react";
import { cx } from "./logic";

/**
 * A box that scrolls sideways on narrow screens (tables, code). It is a labelled region in the
 * tab order, so keyboard users can focus it and scroll with the arrow keys (WCAG 2.1.1).
 */
export function ScrollArea({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  return (
    // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrollable region must be focusable to scroll by keyboard
    <section aria-label={label} tabIndex={0} className={cx("overflow-x-auto", className)}>
      {children}
    </section>
  );
}

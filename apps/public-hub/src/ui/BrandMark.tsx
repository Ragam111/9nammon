import { cx } from "./logic";

/** The LCA mark: a signal-green block with the initial. Decoration only; the name is text beside it. */
export function BrandMark({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={cx(
        "inline-grid size-7 place-items-center rounded-sm bg-brand font-display text-base font-bold text-accent-fg",
        className,
      )}
    >
      L
    </span>
  );
}

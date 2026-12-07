import type { HTMLAttributes, ReactNode } from "react";
import { cx } from "./logic";

/** A bordered surface. `as` picks the element so cards can be sections, articles or list items. */
export function Card({
  as: Tag = "div",
  className,
  children,
  ...rest
}: { as?: "div" | "section" | "article" | "li"; children: ReactNode } & HTMLAttributes<HTMLElement>) {
  return (
    <Tag className={cx("rounded-lg border border-line bg-surface-raised p-5 shadow-1", className)} {...rest}>
      {children}
    </Tag>
  );
}

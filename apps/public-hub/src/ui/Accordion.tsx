import { type ReactNode, useId } from "react";

export interface AccordionItem {
  id: string;
  title: string;
  body: ReactNode;
}

/**
 * Questions that open in place (FAQ). Built on <details>/<summary>, so it works with the
 * keyboard and screen readers without script. Items share a `name`, so opening one closes the
 * others in browsers that support exclusive groups; older browsers simply allow several open.
 */
export function Accordion({ items, defaultOpen }: { items: AccordionItem[]; defaultOpen?: string }) {
  const group = useId();
  return (
    <div className="divide-y divide-line rounded-lg border border-line bg-surface-raised">
      {items.map((it) => (
        <details key={it.id} name={group} open={it.id === defaultOpen} className="group">
          <summary className="flex min-h-11 cursor-pointer list-none items-center justify-between gap-4 px-5 py-3 font-semibold [&::-webkit-details-marker]:hidden">
            {it.title}
            <span aria-hidden="true" className="text-muted transition-transform group-open:rotate-45">
              +
            </span>
          </summary>
          <div className="px-5 pb-4 text-muted">{it.body}</div>
        </details>
      ))}
    </div>
  );
}

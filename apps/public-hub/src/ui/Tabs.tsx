import { type ReactNode, useId, useRef } from "react";
import { cx, nextIndex } from "./logic";

export interface Tab {
  id: string;
  label: string;
  panel: ReactNode;
}

/** WAI-ARIA tabs: arrow keys, Home and End move between tabs; only the active tab is in the tab order. */
export function Tabs({
  tabs,
  active,
  onChange,
  label,
}: {
  tabs: Tab[];
  active: string;
  onChange: (id: string) => void;
  label: string;
}) {
  const base = useId();
  const refs = useRef<Array<HTMLButtonElement | null>>([]);
  const current = Math.max(
    0,
    tabs.findIndex((t) => t.id === active),
  );

  return (
    <div>
      <div role="tablist" aria-label={label} className="flex gap-1 overflow-x-auto border-b border-line">
        {tabs.map((t, i) => (
          <button
            key={t.id}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="tab"
            id={`${base}-tab-${t.id}`}
            aria-selected={i === current}
            aria-controls={`${base}-panel-${t.id}`}
            tabIndex={i === current ? 0 : -1}
            onClick={() => onChange(t.id)}
            onKeyDown={(e) => {
              const n = nextIndex(e.key, i, tabs.length);
              if (n === null) return;
              e.preventDefault();
              onChange(tabs[n].id);
              refs.current[n]?.focus();
            }}
            className={cx(
              "-mb-px min-h-11 shrink-0 border-b-2 px-4 text-sm font-semibold",
              i === current ? "border-accent text-fg" : "border-transparent text-muted hover:text-fg",
            )}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tabs.map((t, i) => (
        <div
          key={t.id}
          role="tabpanel"
          id={`${base}-panel-${t.id}`}
          aria-labelledby={`${base}-tab-${t.id}`}
          hidden={i !== current}
          className="pt-4"
        >
          {i === current && t.panel}
        </div>
      ))}
    </div>
  );
}

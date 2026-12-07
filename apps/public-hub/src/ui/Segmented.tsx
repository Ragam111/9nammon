import { useId } from "react";
import { cx } from "./logic";

export interface SegmentOption<T extends string> {
  value: T;
  label: string;
}

/**
 * Pick one of a few options (monthly / yearly, ask / edit). Native radio buttons, so arrow keys
 * and form semantics come from the browser; the look is a pill switch.
 */
export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: SegmentOption<T>[];
  value: T;
  onChange: (v: T) => void;
}) {
  const name = useId();
  return (
    <fieldset className="inline-flex rounded-pill border border-line bg-surface p-1">
      <legend className="sr-only">{label}</legend>
      {options.map((o) => (
        <label
          key={o.value}
          className={cx(
            "relative flex min-h-9 cursor-pointer items-center rounded-pill px-4 text-sm font-semibold transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-focus",
            o.value === value ? "bg-fg text-bg" : "text-muted hover:text-fg",
          )}
        >
          <input
            type="radio"
            name={name}
            value={o.value}
            checked={o.value === value}
            onChange={() => onChange(o.value)}
            className="sr-only"
          />
          {o.label}
        </label>
      ))}
    </fieldset>
  );
}

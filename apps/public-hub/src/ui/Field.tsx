import {
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
  useId,
  useLayoutEffect,
  useRef,
} from "react";
import { cx, growHeight } from "./logic";

const CONTROL =
  "w-full rounded-md border border-line bg-surface-raised px-3 text-fg placeholder:text-muted " +
  "transition-colors hover:border-muted aria-invalid:border-bad disabled:opacity-60";

interface FieldProps {
  label: string;
  /** Short help under the control. */
  hint?: ReactNode;
  /** Error text; also marks the control aria-invalid. */
  error?: string;
  /** Hide the label visually (it is still read by screen readers). */
  hideLabel?: boolean;
}

function Frame({
  id,
  label,
  hint,
  error,
  hideLabel,
  children,
}: FieldProps & { id: string; children: ReactNode }) {
  return (
    <div className="grid gap-1.5">
      <label htmlFor={id} className={cx("text-sm font-semibold", hideLabel && "sr-only")}>
        {label}
      </label>
      {children}
      {error ? (
        <p id={`${id}-msg`} className="text-sm text-bad">
          {error}
        </p>
      ) : hint ? (
        <p id={`${id}-msg`} className="text-sm text-muted">
          {hint}
        </p>
      ) : null}
    </div>
  );
}

function aria(id: string, { hint, error }: FieldProps) {
  return {
    id,
    "aria-invalid": error ? true : undefined,
    "aria-describedby": error || hint ? `${id}-msg` : undefined,
  } as const;
}

export function Input({
  label,
  hint,
  error,
  hideLabel,
  className,
  ...rest
}: FieldProps & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <Frame id={id} label={label} hint={hint} error={error} hideLabel={hideLabel}>
      <input className={cx(CONTROL, "min-h-11", className)} {...aria(id, { label, hint, error })} {...rest} />
    </Frame>
  );
}

export function Select({
  label,
  hint,
  error,
  hideLabel,
  className,
  children,
  ...rest
}: FieldProps & SelectHTMLAttributes<HTMLSelectElement>) {
  const id = useId();
  return (
    <Frame id={id} label={label} hint={hint} error={error} hideLabel={hideLabel}>
      <select className={cx(CONTROL, "min-h-11", className)} {...aria(id, { label, hint, error })} {...rest}>
        {children}
      </select>
    </Frame>
  );
}

/** A textarea that grows with its content up to maxRows, then scrolls. */
export function Textarea({
  label,
  hint,
  error,
  hideLabel,
  className,
  minRows = 2,
  maxRows = 10,
  value,
  ...rest
}: FieldProps & TextareaHTMLAttributes<HTMLTextAreaElement> & { minRows?: number; maxRows?: number }) {
  const id = useId();
  const ref = useRef<HTMLTextAreaElement>(null);
  // biome-ignore lint/correctness/useExhaustiveDependencies: re-measure whenever the text changes
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const line = Number.parseFloat(getComputedStyle(el).lineHeight) || 24;
    const pad = el.offsetHeight - el.clientHeight + 16; // border + vertical padding
    el.style.height = "auto";
    el.style.height = `${growHeight(el.scrollHeight, line * minRows + pad, line * maxRows + pad)}px`;
  }, [value, minRows, maxRows]);
  return (
    <Frame id={id} label={label} hint={hint} error={error} hideLabel={hideLabel}>
      <textarea
        ref={ref}
        rows={minRows}
        value={value}
        className={cx(CONTROL, "resize-none py-2", className)}
        {...aria(id, { label, hint, error })}
        {...rest}
      />
    </Frame>
  );
}

import { type Quota, quotaBars } from "../lib/quota";

const FILL = { ok: "bg-ok", warn: "bg-warn", bad: "bg-bad" } as const;

/** Progress bars for the key's quota windows (5 hours, this month, requests today on free, the one-time bonus). */
export function QuotaBars({ quota, compact = false }: { quota: Quota; compact?: boolean }) {
  return (
    <ul className={compact ? "grid gap-2" : "grid gap-4 sm:grid-cols-3"} aria-label="โควตาของคีย์นี้">
      {quotaBars(quota).map((b) => (
        <li key={b.label} className="min-w-0">
          <div className="flex items-baseline justify-between gap-2 text-xs">
            <span className="font-medium">{b.label}</span>
            <span className="text-muted">{b.percent}%</span>
          </div>
          <div
            role="progressbar"
            aria-label={b.label}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={b.percent}
            className="mt-1 h-1.5 overflow-hidden rounded-pill bg-line"
          >
            <div className={`h-full rounded-pill ${FILL[b.tone]}`} style={{ width: `${b.percent}%` }} />
          </div>
          <p className={`mt-1 text-xs text-muted ${compact ? "" : "truncate"}`} title={b.detail}>
            {b.detail}
          </p>
        </li>
      ))}
    </ul>
  );
}

import { type FormEvent, useId, useState } from "react";
import { TIERS, type TierId } from "../lib/catalog";
import { type AccessRequestResult, isValidEmail, requestAccessKey } from "../lib/subscriptionApi";

interface Props {
  apiBase: string | null;
  tier: TierId;
  onTierChange: (tier: TierId) => void;
}

export function AccessForm({ apiBase, tier, onTierChange }: Props) {
  const emailId = useId();
  const tierId = useId();
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AccessRequestResult | null>(null);
  const [emailError, setEmailError] = useState("");

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!isValidEmail(email)) {
      setEmailError("Enter an email address like name@example.com.");
      return;
    }
    setEmailError("");
    setBusy(true);
    setResult(await requestAccessKey(apiBase, email, tier));
    setBusy(false);
  }

  return (
    <section id="get-access" className="mx-auto max-w-5xl px-4 py-12">
      <h2 className="text-2xl font-semibold">Get an Access Key</h2>
      <p className="mt-2 max-w-2xl text-muted">
        Your key goes to your email. You paste it into LCA the first time you open your node.
      </p>

      {apiBase === null ? (
        <p className="mt-6 max-w-2xl rounded-md bg-warn-bg p-4 text-warn" role="status">
          Key requests are closed on this site right now. Ask your LCA admin for a key.
        </p>
      ) : (
        <form onSubmit={onSubmit} noValidate className="mt-6 grid max-w-md gap-4">
          <div className="grid gap-1">
            <label htmlFor={emailId} className="text-sm font-medium">
              Email
            </label>
            <input
              id={emailId}
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              aria-invalid={emailError ? true : undefined}
              aria-describedby={emailError ? `${emailId}-err` : undefined}
              className="rounded-sm border border-line bg-surface px-3 py-2"
            />
            {emailError && (
              <p id={`${emailId}-err`} className="text-sm text-bad">
                {emailError}
              </p>
            )}
          </div>
          <div className="grid gap-1">
            <label htmlFor={tierId} className="text-sm font-medium">
              Plan
            </label>
            <select
              id={tierId}
              value={tier}
              onChange={(e) => onTierChange(e.target.value as TierId)}
              className="rounded-sm border border-line bg-surface px-3 py-2"
            >
              {TIERS.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </div>
          <button
            type="submit"
            disabled={busy}
            className="rounded-sm bg-accent px-4 py-2 font-medium text-accent-fg disabled:opacity-60"
          >
            {busy ? "Sending…" : "Send my key"}
          </button>
          {result && result.kind !== "unconfigured" && (
            <p
              role="status"
              className={`rounded-md p-3 text-sm ${result.kind === "accepted" ? "bg-ok-bg text-ok" : "bg-bad-bg text-bad"}`}
            >
              {result.message}
            </p>
          )}
        </form>
      )}
    </section>
  );
}

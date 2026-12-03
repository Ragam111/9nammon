import { type FormEvent, useId, useState } from "react";
import { checkKey, type Identity, looksLikeAccessKey } from "../lib/coreApi";

interface Props {
  coreBase: string | null;
  onConnected: (key: string, remember: boolean, me: Identity) => void;
  notice?: string;
}

export function AccessPanel({ coreBase, onConnected, notice }: Props) {
  const keyId = useId();
  const rememberId = useId();
  const [key, setKey] = useState("");
  const [remember, setRemember] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!looksLikeAccessKey(key)) {
      setError("That doesn't look like an Access Key. Keys start with lca_f_ or lca_p_.");
      return;
    }
    setBusy(true);
    setError("");
    const result = await checkKey(coreBase, key);
    setBusy(false);
    if (result.kind === "connected") return onConnected(key.trim(), remember, result.me);
    setError(
      result.kind === "invalid"
        ? "The node didn't accept this key. Check it, or ask your admin for a new one."
        : result.kind === "offline"
          ? "The node is offline. Make sure the PC, the gateway and the tunnel are running, then try again."
          : result.kind === "unconfigured"
            ? "This site isn't connected to a node yet (VITE_CORE_API_URL is empty)."
            : `The node answered with an error (${result.status}). Try again in a minute.`,
    );
  }

  return (
    <div className="mx-auto w-full max-w-md px-4 py-16">
      <h1 className="text-2xl font-semibold">Open your workspace</h1>
      <p className="mt-2 text-muted">
        Paste your Access Key. It's checked by your node and kept in this browser only.
      </p>
      {notice && (
        <p className="mt-4 rounded-md bg-warn-bg p-3 text-sm text-warn" role="status">
          {notice}
        </p>
      )}
      <form onSubmit={onSubmit} noValidate className="mt-6 grid gap-4">
        <div className="grid gap-1">
          <label htmlFor={keyId} className="text-sm font-medium">
            Access Key
          </label>
          <input
            id={keyId}
            type="password"
            autoComplete="off"
            spellCheck={false}
            value={key}
            onChange={(e) => setKey(e.target.value)}
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? `${keyId}-err` : undefined}
            className="rounded-sm border border-line bg-surface px-3 py-2 font-mono"
          />
          {error && (
            <p id={`${keyId}-err`} className="text-sm text-bad" role="alert">
              {error}
            </p>
          )}
        </div>
        <div className="flex items-center gap-2 text-sm">
          <input
            id={rememberId}
            type="checkbox"
            checked={remember}
            onChange={(e) => setRemember(e.target.checked)}
          />
          <label htmlFor={rememberId}>Remember on this device</label>
        </div>
        <button
          type="submit"
          disabled={busy}
          className="rounded-sm bg-accent px-4 py-2 font-medium text-accent-fg disabled:opacity-60"
        >
          {busy ? "Checking…" : "Open workspace"}
        </button>
      </form>
      <p className="mt-6 text-sm text-muted">
        No key yet? <a href="#get-access" className="underline">Request one</a>.
      </p>
    </div>
  );
}

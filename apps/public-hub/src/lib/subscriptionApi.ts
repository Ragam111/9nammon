// Talks to the external subscription service and nothing else: no LCA core host, no
// localhost port, no shared cookie. (The workspace's calls to the gateway live in coreApi.ts.)

import type { TierId } from "./catalog";

export type AccessRequestResult =
  | { kind: "unconfigured" }
  | { kind: "accepted"; message: string }
  | { kind: "rejected"; message: string }
  | { kind: "failed"; message: string };

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function isValidEmail(value: string): boolean {
  return EMAIL.test(value.trim()) && value.trim().length <= 254;
}

export function subscriptionApiBase(raw: string | undefined): string | null {
  const value = (raw ?? "").trim().replace(/\/+$/, "");
  if (!value) return null;
  try {
    const url = new URL(value);
    // Keys travel over this channel, so plain HTTP is refused outside local testing.
    if (url.protocol !== "https:" && url.hostname !== "localhost") return null;
    return value;
  } catch {
    return null;
  }
}

export async function requestAccessKey(
  base: string | null,
  email: string,
  tier: TierId,
  fetchImpl: typeof fetch = fetch,
): Promise<AccessRequestResult> {
  if (!base) return { kind: "unconfigured" };
  let res: Response;
  try {
    res = await fetchImpl(`${base}/v1/access-keys/requests`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      credentials: "omit",
      body: JSON.stringify({ email: email.trim(), tier }),
    });
  } catch {
    return { kind: "failed", message: "Couldn't reach the subscription service. Try again in a minute." };
  }
  const body = (await res.json().catch(() => ({}))) as { message?: unknown };
  const message = typeof body.message === "string" ? body.message : "";
  if (res.ok) {
    return { kind: "accepted", message: message || `We sent your key to ${email.trim()}.` };
  }
  if (res.status >= 400 && res.status < 500) {
    return { kind: "rejected", message: message || "The request wasn't accepted. Check the email and try again." };
  }
  return { kind: "failed", message: "The subscription service had a problem. Try again in a minute." };
}

// Browser side of the hardware-key ceremony (F5). The gateway sends WebAuthn options with
// binary fields as base64url text; the browser API wants ArrayBuffers, and its answer has to
// go back as base64url text again. Nothing here talks to the network (that is coreApi.ts).

export function toB64url(buf: ArrayBuffer | ArrayBufferView): string {
  const bytes = buf instanceof ArrayBuffer ? new Uint8Array(buf) : new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function fromB64url(text: string): ArrayBuffer {
  if (!/^[A-Za-z0-9_-]*$/.test(text)) throw new Error("not base64url");
  const pad = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4);
  const bin = atob(pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out.buffer;
}

type Json = Record<string, unknown>;
type Desc = { type: "public-key"; id: string };

const descriptors = (list: unknown): PublicKeyCredentialDescriptor[] =>
  (Array.isArray(list) ? (list as Desc[]) : [])
    .filter((d) => d && typeof d.id === "string")
    .map((d) => ({ type: "public-key", id: fromB64url(d.id) }));

/** Gateway enroll options -> navigator.credentials.create() options. */
export function creationOptions(pk: Json): PublicKeyCredentialCreationOptions {
  const user = pk.user as { id: string; name: string; displayName: string };
  return {
    ...(pk as unknown as PublicKeyCredentialCreationOptions),
    challenge: fromB64url(pk.challenge as string),
    user: { ...user, id: fromB64url(user.id) },
    excludeCredentials: descriptors(pk.excludeCredentials),
  };
}

/** Gateway login options -> navigator.credentials.get() options. */
export function requestOptions(pk: Json): PublicKeyCredentialRequestOptions {
  return {
    ...(pk as unknown as PublicKeyCredentialRequestOptions),
    challenge: fromB64url(pk.challenge as string),
    allowCredentials: descriptors(pk.allowCredentials),
  };
}

interface Answer {
  id: string;
  rawId: ArrayBuffer;
  type: string;
  response: Record<string, ArrayBuffer | null | unknown>;
}

const FIELDS = ["clientDataJSON", "attestationObject", "authenticatorData", "signature", "userHandle"] as const;

/** A PublicKeyCredential -> plain JSON for the gateway (only the fields it checks). */
export function credentialJson(cred: Answer): Json {
  const response: Json = {};
  for (const f of FIELDS) {
    const v = cred.response[f];
    if (v instanceof ArrayBuffer && v.byteLength > 0) response[f] = toB64url(v);
  }
  return { id: cred.id, rawId: toB64url(cred.rawId), type: cred.type, response };
}

export function webauthnAvailable(): boolean {
  return typeof globalThis.PublicKeyCredential === "function" && !!globalThis.navigator?.credentials;
}

/** Touch the key to create a new credential. Throws DOMException when cancelled. */
export async function createCredential(pk: Json): Promise<Json> {
  const cred = await navigator.credentials.create({ publicKey: creationOptions(pk) });
  if (!cred) throw new Error("no credential");
  return credentialJson(cred as unknown as Answer);
}

/** Touch the key to sign the login challenge. */
export async function getAssertion(pk: Json): Promise<Json> {
  const cred = await navigator.credentials.get({ publicKey: requestOptions(pk) });
  if (!cred) throw new Error("no credential");
  return credentialJson(cred as unknown as Answer);
}

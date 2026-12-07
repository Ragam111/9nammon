import { useEffect, useState } from "react";
import { PleaseWait } from "../components/PleaseWait";
import { useSession } from "../layouts/SiteLayout";
import { finishSignIn, parseSignInHash, returnRoute, type SignInOutcome, signInErrorText } from "../lib/accounts";
import { saveKey } from "../lib/keyStore";
import { href } from "../lib/router";
import { Button, ButtonLink, Card } from "../ui";

// The code is one-time: React StrictMode runs effects twice in development, so both runs
// share one exchange.
const pending = new Map<string, Promise<SignInOutcome>>();

/**
 * #/signin?code=...&return=console|workspace — the core sends the browser here after Google.
 * Shows "โปรดรอสักครู่..." while the code becomes a session and a Web Chat key, then moves on
 * (replacing this history entry, so Back never lands on a spent code).
 */
export function SignIn({ coreBase }: { coreBase: string | null }) {
  // A new #/signin?... while this page is open is a new sign-in: start over.
  const [hash, setHash] = useState(() => globalThis.location?.hash ?? "");
  useEffect(() => {
    const onChange = () => setHash(globalThis.location.hash);
    globalThis.addEventListener("hashchange", onChange);
    return () => globalThis.removeEventListener("hashchange", onChange);
  }, []);
  return <Exchange key={hash} hash={hash} coreBase={coreBase} />;
}

function Exchange({ hash, coreBase }: { hash: string; coreBase: string | null }) {
  const session = useSession();
  const [{ code, error: sent, back }] = useState(() => parseSignInHash(hash));
  const [error, setError] = useState<string | null>(sent ?? (code ? null : "invalid_code"));

  useEffect(() => {
    if (!code || sent) return;
    let live = true;
    let run = pending.get(code);
    if (!run) {
      run = finishSignIn(coreBase, code);
      pending.set(code, run);
    }
    run.then((r) => {
      if (!live) return;
      if (r.kind === "error") return setError(r.error);
      if (r.account.webKey) saveKey(r.account.webKey, true);
      globalThis.location.replace(href(returnRoute(back)));
    });
    return () => {
      live = false;
    };
  }, [coreBase, code, sent, back]);

  if (!error) return <PleaseWait />;

  return (
    <div className="mx-auto grid max-w-lg px-4 py-16">
      <Card as="section" aria-labelledby="signin-failed-h">
        <h1 id="signin-failed-h" className="text-2xl">
          เข้าสู่ระบบไม่สำเร็จ
        </h1>
        <p role="alert" className="mt-3 text-muted">
          {signInErrorText(error)}
        </p>
        <div className="mt-6 grid gap-2 sm:grid-cols-2">
          <Button onClick={() => session.startGoogle(back)} disabled={!session.googleReady}>
            ลองใหม่ด้วย Google
          </Button>
          <Button variant="secondary" onClick={session.openSignIn}>
            ใช้ Access Key
          </Button>
        </div>
        <p className="mt-4 text-center text-sm">
          <ButtonLink href={href("home")} variant="ghost" size="sm">
            กลับหน้าแรก
          </ButtonLink>
        </p>
      </Card>
    </div>
  );
}

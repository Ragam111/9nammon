import { useEffect, useState, type FormEvent } from "react";
import { ApiError, api, json, type User } from "../api";
import { Button, Card, Dialog, ErrorState, Input } from "../components/ui";

const PROVIDER_LABEL: Record<string, string> = { google: "Google", github: "GitHub" };

export function Login({ onLogin }: { onLogin: (user: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [providers, setProviders] = useState<string[]>([]);
  const [loginOpen, setLoginOpen] = useState(false);
  const oauthFailed = window.location.hash.includes("error=oauth");
  const sessionMissing = window.location.hash.includes("error=session");

  useEffect(() => {
    api<{ providers: string[] }>("/api/auth/oauth/providers").then((r) => setProviders(r.providers)).catch(() => undefined);
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!username || !password) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ user: User }>("/api/auth/login", json("POST", { username, password }));
      onLogin(res.user);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError("unknown", "เข้าสู่ระบบไม่สำเร็จ", false));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="min-h-screen bg-bg text-fg">
      <header className="border-b border-line bg-surface">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-5 py-4">
          <span className="font-semibold">Enterprise Agentic Core</span>
          <Button variant="primary" onClick={() => setLoginOpen(true)}>Login</Button>
        </div>
      </header>
      <section className="mx-auto grid min-h-[calc(100vh-73px)] max-w-6xl items-center gap-10 px-5 py-12 lg:grid-cols-[1.15fr_0.85fr]">
        <div>
          <p className="mb-3 text-xs font-semibold uppercase tracking-[0.18em] text-accent">Autonomous engineering workspace</p>
          <h1 className="max-w-3xl text-4xl font-semibold leading-tight sm:text-5xl">
            Plan, execute, and verify agent workflows in one governed workspace.
          </h1>
          <p className="mt-5 max-w-2xl text-base leading-7 text-muted">
            A four-layer agent core for workspace routing, swarm execution, MCP tooling, and Drive E infrastructure isolation.
          </p>
          <div className="mt-7 flex flex-wrap gap-2">
            <BadgeStatus label="4-layer control plane" />
            <BadgeStatus label="SOC2 C: isolation" />
            <BadgeStatus label="E: persistence" />
          </div>
          <Button variant="primary" className="mt-8" onClick={() => setLoginOpen(true)}>Open workspace</Button>
        </div>
        <div className="grid gap-3">
          {[
            ["01", "Workspace Routing", "Secure session and tenant entry"],
            ["02", "Swarm Agents", "Multi-modal execution and handoffs"],
            ["03", "MCP Tools", "Registered schemas and permissions"],
            ["04", "Infrastructure", "Health, audit, and mount boundaries"],
          ].map(([number, title, detail]) => (
            <Card key={number}>
              <div className="flex gap-4">
                <span className="mono text-sm text-accent">{number}</span>
                <div>
                  <p className="font-semibold">{title}</p>
                  <p className="mt-1 text-sm text-muted">{detail}</p>
                </div>
              </div>
            </Card>
          ))}
        </div>
      </section>
      <Dialog
        open={loginOpen}
        onClose={() => setLoginOpen(false)}
        title="Access Enterprise Agentic Core"
        actions={<Button onClick={() => setLoginOpen(false)}>Close</Button>}
      >
        <div className="flex flex-col gap-3">
          {providers.length > 0 && (
            <div className="grid gap-2">
              {providers.map((p) => (
                <a key={p} href={`/api/auth/oauth/${p}/start`}
                  className="inline-flex min-h-10 items-center justify-center rounded-sm border border-line bg-surface px-4 text-sm font-medium text-fg no-underline hover:bg-surface-2">
                  Continue with {PROVIDER_LABEL[p] ?? p}
                </a>
              ))}
            </div>
          )}
          {oauthFailed && <ErrorState title="Provider sign-in failed" detail="Try another sign-in method or use username and password." />}
          {sessionMissing && <ErrorState title="Sign-in required" detail="Sign in before linking another account." />}
          <form onSubmit={submit} className="flex flex-col gap-3" noValidate>
            <Input label="ชื่อผู้ใช้" autoComplete="username" value={username} required
              onChange={(e) => setUsername(e.target.value)} />
            <Input label="รหัสผ่าน" type="password" autoComplete="current-password" value={password} required
              onChange={(e) => setPassword(e.target.value)} />
            <Button type="submit" variant="primary" loading={busy} disabled={!username || !password}>เข้าสู่ระบบ</Button>
          </form>
          <p className="text-xs text-muted">API-key configuration is available after sign-in in workspace Settings.</p>
          {error && <ErrorState title="Sign-in failed" detail={error.message} />}
        </div>
      </Dialog>
    </main>
  );
}

function BadgeStatus({ label }: { label: string }) {
  return <span className="rounded-sm border border-line bg-surface-2 px-3 py-1.5 text-xs font-medium">{label}</span>;
}

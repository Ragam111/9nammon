import { useEffect, useState, type FormEvent } from "react";
import { ApiError, api, json, type User } from "../api";
import { Button, Card, ErrorState, Input } from "../components/ui";

const PROVIDER_LABEL: Record<string, string> = { google: "Google", github: "GitHub" };

export function Login({ onLogin }: { onLogin: (user: User) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [providers, setProviders] = useState<string[]>([]);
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
      <section className="mx-auto grid min-h-screen max-w-5xl items-center gap-8 px-5 py-10 lg:grid-cols-[1fr_420px]">
        <div className="hidden lg:block">
          <p className="mb-3 text-xs font-semibold uppercase tracking-[0.18em] text-accent">Enterprise Agentic Core</p>
          <h1 className="max-w-lg text-5xl font-semibold leading-tight">Governed workspaces for agentic engineering.</h1>
          <div className="mt-7 grid grid-cols-2 gap-3">
            {["Workspace Routing", "Swarm Agents", "MCP Tools", "Infrastructure"].map((label, index) => (
              <Card key={label}>
                <span className="mono text-xs text-accent">0{index + 1}</span>
                <p className="mt-1 text-sm font-medium">{label}</p>
              </Card>
            ))}
          </div>
        </div>
        <Card title="Sign in">
          <a href="#/" className="mb-4 block text-sm text-accent no-underline">← Back to LCA</a>
          {providers.length > 0 && (
            <div className="mb-4 grid gap-2">
              {providers.map((provider) => (
                <a
                  key={provider}
                  href={`/api/auth/oauth/${provider}/start`}
                  className="inline-flex min-h-10 items-center justify-center rounded-sm border border-line bg-surface px-4 text-sm font-medium text-fg no-underline hover:bg-surface-2"
                >
                  Continue with {PROVIDER_LABEL[provider] ?? provider}
                </a>
              ))}
            </div>
          )}
          {oauthFailed && <ErrorState title="Provider sign-in failed" detail="Try another sign-in method or use username and password." />}
          {sessionMissing && <ErrorState title="Sign-in required" detail="Sign in before linking another account." />}
          <form onSubmit={submit} className="flex flex-col gap-3" noValidate>
            <Input label="ชื่อผู้ใช้" autoComplete="username" value={username} required
              onChange={(event) => setUsername(event.target.value)} />
            <Input label="รหัสผ่าน" type="password" autoComplete="current-password" value={password} required
              onChange={(event) => setPassword(event.target.value)} />
            <Button type="submit" variant="primary" loading={busy} disabled={!username || !password}>เข้าสู่ระบบ</Button>
          </form>
          <p className="mt-3 text-xs text-muted">API-key configuration is available after sign-in in workspace Settings.</p>
          {error && <ErrorState title="Sign-in failed" detail={error.message} />}
        </Card>
      </section>
    </main>
  );
}

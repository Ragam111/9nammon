import { useEffect, useState } from "react";
import { api } from "../api";

type HealthLive = { status: "live"; pid: number };
type HealthReady = {
  status: "ready" | "degraded";
  database: "ok" | "error";
  ollama: "configured" | "not_configured" | "mount_missing";
  warmup: "disabled" | "ready" | "unreachable";
  mount: { status: "not_configured" | "mounted" | "mount_missing"; path?: string };
};

export function HostStatus() {
  const [live, setLive] = useState(false);
  const [ready, setReady] = useState<HealthReady | null>(null);

  useEffect(() => {
    let active = true;
    const refresh = async () => {
      try {
        await api<HealthLive>("/api/health/live");
        if (active) setLive(true);
        const next = await api<HealthReady>("/api/health/ready");
        if (active) setReady(next);
      } catch {
        if (active) {
          setLive(false);
          setReady(null);
        }
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);

  const backend = live ? "connected" : "offline";
  const database = ready?.database ?? "unknown";
  const model = ready?.ollama ?? "unknown";
  const warmup = ready?.warmup ?? "unknown";
  const mount = ready?.mount?.status ?? "unknown";
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs" role="status" aria-label="HostAtom status">
      <span className="rounded-sm border border-line px-2 py-1">Backend: {backend}</span>
      <span className="rounded-sm border border-line px-2 py-1">DB: {database}</span>
      <span className="rounded-sm border border-line px-2 py-1">Ollama: {model}</span>
      <span className="rounded-sm border border-line px-2 py-1">Warmup: {warmup}</span>
      <span className="rounded-sm border border-line px-2 py-1">Mount: {mount}</span>
    </div>
  );
}

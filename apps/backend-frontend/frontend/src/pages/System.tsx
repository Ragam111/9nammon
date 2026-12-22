import { useEffect, useState } from "react";
import { getTelemetry, type Telemetry } from "../api";

export function System() {
  const [telemetry, setTelemetry] = useState<Telemetry | null>(null);

  useEffect(() => {
    let active = true;
    const refresh = async () => {
      try {
        const next = await getTelemetry();
        if (active) setTelemetry(next);
      } catch {
        if (active) setTelemetry(null);
      }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);

  return (
    <section className="grid gap-4" aria-labelledby="system-title">
      <h1 id="system-title" className="text-xl font-semibold text-fg">HostAtom System Monitor</h1>
      {!telemetry && <p className="text-sm text-muted">กำลังโหลดสถานะระบบ...</p>}
      {telemetry && (
        <>
          <div className="grid gap-3 sm:grid-cols-3">
            <article className="rounded-md border border-line bg-surface p-4">
              <div className="text-xs text-muted">Plan</div>
              <div className="text-lg font-semibold">Plan {telemetry.active_plan}</div>
            </article>
            <article className="rounded-md border border-line bg-surface p-4">
              <div className="text-xs text-muted">Queue depth</div>
              <div className="text-lg font-semibold">{telemetry.queue_depth}</div>
            </article>
            <article className="rounded-md border border-line bg-surface p-4">
              <div className="text-xs text-muted">PID</div>
              <div className="text-lg font-semibold">{telemetry.pid}</div>
            </article>
          </div>
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            {Object.entries(telemetry.layers).map(([layer, status]) => (
              <article key={layer} className="rounded-md border border-line bg-surface p-3">
                <div className="text-xs text-muted">Layer {layer}</div>
                <div className="text-sm font-medium">{status}</div>
              </article>
            ))}
          </div>
          <section className="grid gap-2" aria-label="Fallback events">
            <h2 className="text-sm font-semibold">Fallback events</h2>
            {telemetry.fallback_events.length === 0 && (
              <p className="text-sm text-muted">ยังไม่มีเหตุการณ์ fallback</p>
            )}
            {telemetry.fallback_events.map((event) => (
              <article key={event.id} className="rounded-md border border-line bg-surface p-3 text-sm">
                <span className="text-muted">Layer {event.layer_id}</span>
                <span> · {event.event_type} · {event.message}</span>
              </article>
            ))}
          </section>
        </>
      )}
    </section>
  );
}

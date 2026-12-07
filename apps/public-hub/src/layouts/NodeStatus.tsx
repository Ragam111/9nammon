import type { NodeHealth } from "../lib/coreApi";
import { href } from "../lib/router";
import { healthLine } from "../lib/statusView";
import { Badge, type BadgeTone } from "../ui";

const TONE: Record<string, BadgeTone> = { ok: "ok", warn: "warn", bad: "bad", muted: "neutral" };

/** "เครื่อง LCA: ออนไลน์" as a badge that links to the status page. Text carries the state. */
export function NodeStatus({ health, configured }: { health: NodeHealth | "checking"; configured: boolean }) {
  const line = healthLine(health, configured);
  return (
    <a href={href("status")} title={line.detail} className="rounded-pill">
      <Badge tone={TONE[line.tone]} dot>
        <span className="sr-only">เครื่อง LCA: </span>
        {line.label}
      </Badge>
    </a>
  );
}

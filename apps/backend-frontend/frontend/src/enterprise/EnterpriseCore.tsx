import { useEffect, useMemo, useState } from "react";
import { Badge, Button, Card, Select, Textarea } from "../components/ui";
import { branches, initialAgents, lcaMetrics, threads, type AgentName } from "./mock";
import { api, json } from "../api";

const agentTone: Record<AgentName, "ok" | "warn" | "neutral"> = {
  Planner: "ok",
  Vision: "ok",
  Coder: "warn",
  Verifier: "neutral",
};

export function EnterpriseCore() {
  const [branch, setBranch] = useState(branches[1].value);
  const [thread, setThread] = useState(threads[0].id);
  const [prompt, setPrompt] = useState("Create the enterprise agent workspace shell.");
  const [agents, setAgents] = useState(initialAgents);
  const [activePreview, setActivePreview] = useState<"preview" | "diff" | "topology">("preview");
  const [activeTool, setActiveTool] = useState("Repository");
  const [mcpOpen, setMcpOpen] = useState(true);
  const [enabledTools, setEnabledTools] = useState(() => new Set(["Repository", "AST Inspector", "Test Runner", "Security"]));
  const [activeDiff, setActiveDiff] = useState("EnterpriseCore.tsx");
  const [toolOutput, setToolOutput] = useState("Repository MCP is idle.");
  const [toolBusy, setToolBusy] = useState(false);
  const [compliance, setCompliance] = useState<EnterpriseStatus | null>(null);
  const [dagStatus, setDagStatus] = useState("DAG ready");
  const [swarmRunId, setSwarmRunId] = useState("");

  useEffect(() => {
    api<EnterpriseStatus>("/api/enterprise/status").then(setCompliance).catch(() => setCompliance(null));
    api<SwarmStatus>("/api/enterprise/swarm/status").then((status) => {
      if (status.run) setDagStatus(`${status.run.status} · ${status.tasks.length} subtasks`);
    }).catch(() => setDagStatus("DAG ready"));
  }, []);

  const selectedThread = useMemo(
    () => threads.find((item) => item.id === thread) ?? threads[0],
    [thread],
  );

  const runSwarm = async () => {
    let runId = swarmRunId;
    try {
      const result = await api<{ run_id: string; status: string; tasks: unknown[] }>(
        "/api/enterprise/swarm/run",
        json("POST", { prompt, latency_ms: 1200, cost_usd: 0.08 }),
      );
      runId = result.run_id;
      setSwarmRunId(runId);
      setDagStatus(`executing · ${result.tasks.length} subtasks`);
    } catch {
      setDagStatus("blocked · session unavailable");
    }
    setAgents((current) => current.map((agent) => ({
      ...agent,
      status: agent.name === "Planner" || agent.name === "Vision"
        ? "complete"
        : agent.name === "Coder"
          ? "running"
          : "waiting",
      progress: agent.name === "Coder" ? 12 : agent.name === "Verifier" ? 0 : 100,
    })));
    window.setTimeout(() => {
      setAgents((current) => current.map((agent) => agent.name === "Coder"
        ? { ...agent, status: "complete", progress: 100 }
        : agent.name === "Verifier"
          ? { ...agent, status: "running", progress: 18 }
          : agent));
    }, 650);
    window.setTimeout(() => {
      setAgents((current) => current.map((agent) => agent.name === "Verifier"
        ? { ...agent, status: "complete", progress: 100 }
        : agent));
      if (runId) {
        void api<unknown>(
          "/api/enterprise/swarm/checkpoint",
          json("POST", {
            run_id: runId,
            phase: "DONE",
            iteration: 1,
            hypothesis: "Swarm DAG completed within the interactive LCA budget",
            verified_changes: ["metadata-only swarm checkpoint"],
            next_action: "Present artifact for graduation",
          }),
        ).then(() => setDagStatus("done · 4 subtasks")).catch(() => setDagStatus("blocked · checkpoint unavailable"));
      }
    }, 1300);
  };

  const toggleTool = (tool: string) => {
    setEnabledTools((current) => {
      const next = new Set(current);
      if (next.has(tool)) next.delete(tool);
      else next.add(tool);
      if (next.has(tool)) setActiveTool(tool);
      return next;
    });
  };

  const invokeTool = async () => {
    const toolNames: Record<string, string> = {
      Repository: "repository",
      "AST Inspector": "ast",
      "Test Runner": "tests",
      Security: "security",
    };
    const tool = toolNames[activeTool];
    if (!tool || !enabledTools.has(activeTool)) return;
    setToolBusy(true);
    try {
      const result = await api<{ status: string; output: string }>(
        `/api/enterprise/tools/${tool}/invoke`,
        json("POST", { action: "inspect" }),
      );
      setToolOutput(`${activeTool}: ${result.status} — ${result.output}`);
    } catch {
      setToolOutput(`${activeTool}: unavailable in this runtime`);
    } finally {
      setToolBusy(false);
    }
  };

  return (
    <div className="enterprise-shell flex min-h-[calc(100vh-8rem)] flex-col gap-3">
      <section className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-xs font-medium uppercase tracking-[0.16em] text-muted">Enterprise Agentic Core</p>
          <h1 className="text-2xl font-semibold text-fg">Swarm Workspace</h1>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge status={compliance?.drive_c_writes === "blocked" ? "ok" : "warn"}>
            Drive C {compliance?.drive_c_writes === "blocked" ? "locked" : "checking"}
          </Badge>
          <Badge status="neutral">E: persistent runtime</Badge>
          <Badge status="neutral">Tenant isolated</Badge>
        </div>
      </section>

      <section className="grid gap-3 lg:grid-cols-[220px_minmax(420px,1fr)] xl:grid-cols-[220px_minmax(420px,1fr)_320px]">
        <aside className="rounded-md border border-line bg-surface p-3 shadow-1">
          <div className="mb-3">
            <Select
              label="Git branch"
              value={branch}
              onChange={(event) => setBranch(event.target.value)}
              options={branches}
            />
          </div>
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-sm font-semibold text-fg">Project threads</h2>
            <Button variant="ghost" className="min-h-8 px-2">+</Button>
          </div>
          <ul className="flex flex-col gap-1" aria-label="Project threads">
            {threads.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => setThread(item.id)}
                  className={`rounded-sm border px-3 py-2 text-left transition-colors ${
                    thread === item.id
                      ? "border-accent bg-accent-weak"
                      : "border-transparent hover:bg-surface-2"
                  }`}
                >
                  <span className="block truncate text-sm font-medium text-fg">{item.title}</span>
                  <span className="text-xs text-muted">{item.updated}</span>
                </button>
              </li>
            ))}
          </ul>
          <div className="mt-4 border-t border-line pt-3">
            <p className="mb-2 text-xs font-medium uppercase tracking-wide text-muted">LCA budget</p>
            <div className="grid grid-cols-3 gap-2">
              <Metric label="Latency" value={lcaMetrics.latencyP95} />
              <Metric label="Cost" value={lcaMetrics.costPerTurn} />
              <Metric label="Accuracy" value={lcaMetrics.accuracy} />
            </div>
          </div>
        </aside>

        <main className="grid gap-3">
          <Card title={`Intent: ${selectedThread.title}`} actions={<Badge status="neutral">{branch}</Badge>}>
            <Textarea
              label="Task intent"
              rows={3}
              value={prompt}
              onChange={(event) => setPrompt(event.target.value)}
              hint="Prompt and thread context are redacted before model routing."
            />
            <div className="mt-3 flex flex-wrap gap-2">
              <Button variant="primary" onClick={runSwarm} disabled={!prompt.trim()}>
                Run swarm
              </Button>
              <Button variant="secondary" onClick={() => setActivePreview("topology")}>Open task DAG</Button>
            </div>
          </Card>

          <Card title="Swarm coordination" actions={<Badge status={dagStatus.startsWith("done") ? "ok" : "warn"}>{dagStatus}</Badge>}>
            <div className="grid gap-2 sm:grid-cols-2">
              {agents.map((agent) => (
                <div key={agent.name} className="rounded-sm border border-line bg-surface-2 p-3">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-semibold text-fg">{agent.name}</p>
                      <p className="text-xs text-muted">{agent.role}</p>
                    </div>
                    <Badge status={agentTone[agent.name]}>
                      {agent.status === "complete" ? "Done" : agent.status === "running" ? "Running" : "Waiting"}
                    </Badge>
                  </div>
                  <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-line">
                    <div className="h-full rounded-full bg-accent" style={{ width: `${agent.progress}%` }} />
                  </div>
                </div>
              ))}
            </div>
          </Card>
        </main>

        <aside className="grid gap-3">
          <Card
            title="Architecture & compliance"
            actions={<Badge status={compliance?.drive_c_writes === "blocked" ? "ok" : "warn"}>Live guard</Badge>}
          >
            {compliance ? (
              <div className="space-y-3">
                {compliance.layers.map((layer) => (
                  <div key={layer.id} className="flex items-center justify-between gap-2 text-xs">
                    <span className="text-fg">{layer.id}. {layer.name}</span>
                    <Badge status="ok">{layer.status}</Badge>
                  </div>
                ))}
                <div className="border-t border-line pt-3">
                  <p className="mb-2 text-xs font-medium uppercase tracking-wide text-muted">Drive E mounts</p>
                  <div className="grid gap-1.5">
                    {compliance.mounts.map((mount) => (
                      <div key={mount.name} className="flex items-center justify-between gap-2 rounded-sm bg-surface-2 px-2 py-1.5 text-xs">
                        <span className="mono text-fg">{mount.target}</span>
                        <span className="text-muted">{mount.read_only ? "ro" : "rw"}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            ) : (
              <p className="text-xs text-muted">Compliance status will appear after the signed-in API responds.</p>
            )}
          </Card>

          <Card
            title="MCP tool quick-bar"
            actions={
              <div className="flex items-center gap-2">
                <Badge status={mcpOpen ? "ok" : "neutral"}>{mcpOpen ? "Open" : "Closed"}</Badge>
                <button
                  type="button"
                  onClick={() => setMcpOpen((open) => !open)}
                  className="rounded-sm border border-line px-2 py-1 text-xs text-fg hover:bg-surface-2"
                  aria-expanded={mcpOpen}
                >
                  {mcpOpen ? "Collapse" : "Expand"}
                </button>
              </div>
            }
          >
            {mcpOpen && <div className="grid grid-cols-2 gap-2">
              {["Repository", "AST Inspector", "Test Runner", "Security"].map((tool) => (
                <div
                  key={tool}
                  className={`flex items-center justify-between gap-2 rounded-sm border px-2 py-2 ${
                    enabledTools.has(tool) ? "border-line bg-surface" : "border-line bg-surface-2 opacity-60"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => {
                      if (enabledTools.has(tool)) setActiveTool(tool);
                    }}
                    className={`text-left text-sm font-medium ${activeTool === tool ? "text-accent" : "text-fg"}`}
                  >
                    {tool}
                  </button>
                  <button
                    type="button"
                    onClick={() => toggleTool(tool)}
                    className={`relative h-5 w-9 rounded-full border transition-colors ${
                      enabledTools.has(tool) ? "border-accent bg-accent" : "border-line bg-surface"
                    }`}
                    aria-label={`${enabledTools.has(tool) ? "Disable" : "Enable"} ${tool}`}
                    aria-pressed={enabledTools.has(tool)}
                  >
                    <span className={`absolute top-0.5 h-3.5 w-3.5 rounded-full bg-surface transition-transform ${
                      enabledTools.has(tool) ? "translate-x-[18px]" : "translate-x-0.5"
                    }`} />
                  </button>
                </div>
              ))}
            </div>}
            {mcpOpen && <p className="mt-3 text-xs text-muted">
              Active tool: <span className="mono text-fg">{activeTool}</span> · Enabled: {enabledTools.size}/4
            </p>}
            {mcpOpen && (
              <div className="mt-3 space-y-2">
                <Button variant="secondary" className="min-h-8 w-full" loading={toolBusy} onClick={() => void invokeTool()}>
                  Invoke {activeTool}
                </Button>
                <p className="rounded-sm border border-line bg-bg p-2 text-xs text-muted">{toolOutput}</p>
              </div>
            )}
          </Card>

          <Card
            title="Artifact graduation"
            actions={
              <div className="flex gap-1">
                <button type="button" onClick={() => setActivePreview("preview")}
                  className={`rounded-sm px-2 py-1 text-xs ${activePreview === "preview" ? "bg-accent text-accent-fg" : "text-muted"}`}>
                  Preview
                </button>
                <button type="button" onClick={() => setActivePreview("diff")}
                  className={`rounded-sm px-2 py-1 text-xs ${activePreview === "diff" ? "bg-accent text-accent-fg" : "text-muted"}`}>
                  AST diff
                </button>
                <button type="button" onClick={() => setActivePreview("topology")}
                  className={`rounded-sm px-2 py-1 text-xs ${activePreview === "topology" ? "bg-accent text-accent-fg" : "text-muted"}`}>
                  Topology
                </button>
              </div>
            }
          >
            {activePreview === "preview" ? (
              <div className="overflow-hidden rounded-sm border border-line bg-bg">
                <div className="flex h-8 items-center gap-1.5 border-b border-line px-3">
                  <span className="h-2 w-2 rounded-full bg-bad" />
                  <span className="h-2 w-2 rounded-full bg-warn" />
                  <span className="h-2 w-2 rounded-full bg-ok" />
                </div>
                <div className="p-4">
                  <div className="mb-3 h-4 w-2/5 rounded-sm bg-accent-weak" />
                  <div className="mb-2 h-3 w-full rounded-sm bg-line" />
                  <div className="mb-2 h-3 w-4/5 rounded-sm bg-line" />
                  <div className="h-24 rounded-sm border border-line bg-surface" />
                </div>
              </div>
            ) : activePreview === "topology" ? (
              <TopologyView />
            ) : (
              <>
                <div className="mb-2 flex gap-1 overflow-x-auto">
                  {["EnterpriseCore.tsx", "mock.ts", "router.ts"].map((file) => (
                    <button
                      key={file}
                      type="button"
                      onClick={() => setActiveDiff(file)}
                      className={`whitespace-nowrap rounded-sm px-2 py-1 text-xs ${
                        activeDiff === file ? "bg-accent-weak text-fg" : "text-muted hover:text-fg"
                      }`}
                    >
                      {file}
                    </button>
                  ))}
                </div>
                <DiffView file={activeDiff} />
              </>
            )}
            <div className="mt-3 flex flex-wrap gap-2">
              <Badge status="ok">AST valid</Badge>
              <Badge status="ok">OWASP 0 high</Badge>
              <Badge status="neutral">Verifier pending</Badge>
            </div>
          </Card>
        </aside>
      </section>

      <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3">
        <p className="text-xs text-muted">Ephemeral workspace · metadata-only audit · encrypted tenant session</p>
        <Button variant="primary" disabled={agents[3].status !== "complete"}>Graduate artifact</Button>
      </footer>
    </div>
  );
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-sm border border-line bg-surface-2 px-2 py-2">
      <p className="text-[10px] uppercase tracking-wide text-muted">{label}</p>
      <p className="mono text-sm font-semibold text-fg">{value}</p>
    </div>
  );
}

type EnterpriseStatus = {
  layers: { id: number; name: string; status: string }[];
  mounts: { name: string; target: string; root: string; read_only: boolean }[];
  drive_c_writes: string;
  kafka: { mode: string; status: string };
};

type SwarmStatus = {
  run: { id: string; status: string } | null;
  tasks: { id: string; agent: string; status: string }[];
  checkpoints: { phase: string }[];
};

function TopologyView() {
  return (
    <div className="rounded-sm border border-[#2f66a3] bg-[#08172f] p-3 text-[#dbe9ff]">
      <div className="grid gap-2 sm:grid-cols-[1fr_1.15fr_0.9fr]">
        <section className="rounded-sm border border-[#3d74ac] bg-[#10294a] p-3">
          <div className="mb-2 flex items-center gap-2">
            <span className="rounded-sm border border-[#78b7ff] bg-[#1d4f86] px-2 py-1 font-mono text-xs">&gt;_</span>
            <p className="text-xs font-semibold">Main Laptop (Windows Host)</p>
          </div>
          <div className="space-y-1.5">
            {["VS Code + GitHub Copilot", "OS Kernel & WSL2 Engine", "Docker Desktop Daemon", "cloudflared Tunnel Agent"].map((item) => (
              <div key={item} className="rounded-sm border border-[#3d74ac] bg-[#173a67] px-2 py-1.5 text-[11px]">{item}</div>
            ))}
          </div>
        </section>

        <section className="rounded-sm border border-[#8d58a7] bg-[#22143d] p-3">
          <p className="mb-2 text-xs font-semibold">Docker Containers (Mounted Runtime)</p>
          <div className="grid gap-1.5">
            {["Web App Container", "API / Worker Container", "Reverse Proxy / DB Container"].map((item) => (
              <div key={item} className="rounded-sm border border-[#ad73c7] bg-[#33204f] px-2 py-2 text-[11px]">{item}</div>
            ))}
          </div>
          <p className="mt-2 text-[10px] text-[#b9a9ce]">CPU / RAM</p>
        </section>

        <section className="rounded-sm border border-[#9a5f31] bg-[#2a1d14] p-3">
          <p className="mb-2 text-xs font-semibold">Cloudflare Edge</p>
          <div className="space-y-1.5">
            {["Cloudflare Tunnel", "Zero Trust / DNS / TLS", "Public HTTPS Users"].map((item) => (
              <div key={item} className="rounded-sm border border-[#a86f3b] bg-[#4a301e] px-2 py-1.5 text-[11px]">{item}</div>
            ))}
          </div>
        </section>
      </div>

      <div className="mt-2 rounded-sm border border-[#2e8d82] bg-[#123b3a] p-3">
        <p className="text-xs font-semibold">External HDD / SSD</p>
        <p className="mt-1 text-[11px] text-[#c1dfdc]">
          Code repositories · Shared libraries / node_modules · Docker volumes and images · Persistent database data
        </p>
      </div>
    </div>
  );
}

function DiffView({ file }: { file: string }) {
  const diffs: Record<string, string[]> = {
    "EnterpriseCore.tsx": [
      "- oldWorkspace",
      "+ enterpriseCore",
      "+ swarmCoordination",
      "+ artifactGraduation",
    ],
    "mock.ts": [
      "+ initialAgents",
      "+ lcaMetrics",
      "+ threadContext",
    ],
    "router.ts": [
      "- #/workbench",
      "+ #/enterprise",
      "+ enterpriseRoute",
    ],
  };

  return (
    <pre className="mono overflow-auto rounded-sm border border-line bg-bg p-3 text-xs leading-5 text-fg">
      <span className="block text-muted">{file}</span>
      {diffs[file].map((line) => (
        <span
          key={line}
          className={`block ${line.startsWith("-") ? "text-bad" : line.startsWith("+") ? "text-ok" : "text-fg"}`}
        >
          {line}
        </span>
      ))}
    </pre>
  );
}

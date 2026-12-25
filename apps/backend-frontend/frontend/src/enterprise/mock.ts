export type AgentName = "Planner" | "Vision" | "Coder" | "Verifier";

export type AgentState = {
  name: AgentName;
  role: string;
  status: "complete" | "running" | "waiting";
  progress: number;
};

export const branches = [
  { value: "main", label: "main" },
  { value: "feature/agentic-core", label: "feature/agentic-core" },
  { value: "review/ast-diff", label: "review/ast-diff" },
];

export const threads = [
  { id: "thread-204", title: "Add enterprise agent workspace", updated: "2m ago" },
  { id: "thread-198", title: "Fix MCP tool permissions", updated: "18m ago" },
  { id: "thread-193", title: "Add SOC2 retention badges", updated: "1h ago" },
];

export const initialAgents: AgentState[] = [
  { name: "Planner", role: "Task DAG and budget routing", status: "complete", progress: 100 },
  { name: "Vision", role: "UI structure and design tokens", status: "complete", progress: 100 },
  { name: "Coder", role: "Minimal source patch", status: "running", progress: 72 },
  { name: "Verifier", role: "AST, tests, and security", status: "waiting", progress: 0 },
];

export const lcaMetrics = {
  latencyP95: "1.42s",
  costPerTurn: "$0.064",
  accuracy: "96.8%",
};

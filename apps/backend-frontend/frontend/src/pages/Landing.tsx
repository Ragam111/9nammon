import { useState } from "react";
import { Button, Select } from "../components/ui";
import { BiomeCanvas } from "./BiomeCanvas";

type WorkspaceRole = "Admin" | "Engineer" | "Auditor" | "Viewer";

const readWorkspaceRole = (): WorkspaceRole => {
  const role = window.localStorage.getItem("lca-workspace-role");
  return role === "Admin" || role === "Engineer" || role === "Auditor" || role === "Viewer"
    ? role
    : "Engineer";
};

export function Landing({ onLogin }: { onLogin: () => void }) {
  const [role, setRole] = useState<WorkspaceRole>(readWorkspaceRole);
  const [menuOpen, setMenuOpen] = useState(false);

  return (
    <main className="relative min-h-screen overflow-hidden bg-[#07151a] text-[#edf7f3]">
      <BiomeCanvas />
      <div className="absolute inset-0 bg-gradient-to-r from-[#07151a]/90 via-[#07151a]/45 to-[#07151a]/15" />
      <header className="relative z-20 mx-auto flex max-w-[1600px] items-center px-5 py-5 lg:px-10">
        <button type="button" onClick={() => setMenuOpen(false)} className="rounded-sm text-xl font-semibold tracking-[0.18em]">LCA</button>
        <nav className="ml-auto flex items-center gap-2" aria-label="Landing actions">
          <div className="hidden md:block">
            <Select
              label="Workspace"
              value={role}
              onChange={(event) => {
                const nextRole = event.target.value as WorkspaceRole;
                setRole(nextRole);
                window.localStorage.setItem("lca-workspace-role", nextRole);
              }}
              options={["Admin", "Engineer", "Auditor", "Viewer"].map((value) => ({ value, label: value }))}
              className="min-h-10 w-36 border-white/10 bg-[#0b1d21]/80 text-[#edf7f3]"
            />
          </div>
          <Button variant="secondary" onClick={onLogin}>Login</Button>
          <button
            type="button"
            className="grid h-10 w-10 place-items-center rounded-sm border border-white/10 bg-[#0b1d21]/80 text-xl"
            aria-label="Open system menu"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((open) => !open)}
          >
            <span aria-hidden="true">☰</span>
          </button>
        </nav>
      </header>

      {menuOpen && (
        <aside className="absolute right-4 top-20 z-30 w-[min(22rem,calc(100vw-2rem))] rounded-md border border-white/10 bg-[#0b1d21]/95 p-3 shadow-2xl backdrop-blur-xl">
          <p className="mb-2 text-xs uppercase tracking-[0.16em] text-[#96aaa4]">System</p>
          {[
            ["Documentation", "#/enterprise"],
            ["Runtime status", "#/enterprise"],
            ["Audit console", "#/history"],
            ["Admin views", "#/settings"],
          ].map(([item, href]) => (
            <a key={item} href={href} className="block rounded-sm px-3 py-2 text-left text-sm text-[#edf7f3] no-underline hover:bg-white/5">
              {item}
            </a>
          ))}
        </aside>
      )}

      <section className="relative z-10 mx-auto flex min-h-[calc(100vh-96px)] max-w-[1600px] items-center px-5 pb-16 lg:px-10">
        <div className="max-w-3xl">
          <p className="mb-5 text-xs font-semibold uppercase tracking-[0.22em] text-[#93cbb7]">Local-first agentic workspace</p>
          <h1 className="max-w-[760px] text-5xl font-semibold leading-[1.02] tracking-[-0.035em] sm:text-6xl lg:text-[76px]">
            Build with an agentic operating system.
          </h1>
          <p className="mt-7 max-w-xl text-lg leading-8 text-[#b9cbc5]">
            Route work across governed swarms, MCP tools, and auditable infrastructure from one isolated workspace.
          </p>
          <div className="mt-9 flex flex-wrap items-center gap-3">
            <Button variant="primary" className="min-h-12 px-6" onClick={onLogin}>Enter workspace</Button>
            <span className="rounded-sm border border-white/10 bg-[#0b1d21]/60 px-3 py-2 text-xs text-[#aebfb9]">
              Selected: {role}
            </span>
          </div>
        </div>
      </section>
    </main>
  );
}

"""Governance agent's budget check.

``evaluate(summary, budget)`` turns a ``TelemetryStore.summary`` into findings.
Each finding carries a ``directive``: a short instruction the orchestrator hands
to the Prompt Engineer before the next cycle. It never edits prompts itself.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Budget:
    max_tokens_per_cycle: int = 200_000
    max_usd_per_window: Decimal = Decimal("5.00")
    max_input_output_ratio: float = 20.0   # input much larger than output = prompt bloat
    max_failure_rate: float = 0.2
    max_ram_pct: float = 90.0              # 8GB box: stop adding load near the ceiling
    min_calls_for_rates: int = 5

    def as_dict(self) -> dict:
        d = asdict(self)
        d["max_usd_per_window"] = str(self.max_usd_per_window)
        return d


def evaluate(summary: dict, budget: Budget = Budget()) -> list[dict]:
    findings: list[dict] = []
    total = summary["total"]

    def add(code: str, scope: str, value, limit, directive: str):
        findings.append({"code": code, "scope": scope, "value": value, "limit": limit, "directive": directive})

    tokens = total["tokens_in"] + total["tokens_out"]
    if summary.get("cycle") and tokens > budget.max_tokens_per_cycle:
        add("cycle_tokens", "all", tokens, budget.max_tokens_per_cycle,
            "Cut the next cycle's context: send diffs and file excerpts, not whole files.")

    usd = Decimal(total["usd"])
    if usd > budget.max_usd_per_window:
        add("spend", "all", str(usd), str(budget.max_usd_per_window),
            "Route the next cycle to a local Ollama model unless a step needs a cloud model.")

    for a in summary["agents"]:
        scope = a["agent"]
        if a["calls"] >= budget.min_calls_for_rates:
            ratio = a["tokens_in"] / max(1, a["tokens_out"])
            if ratio > budget.max_input_output_ratio:
                add("prompt_bloat", scope, round(ratio, 1), budget.max_input_output_ratio,
                    f"Compress {scope}'s instructions: drop repeated context and restate only what changed.")
            rate = a["failures"] / a["calls"]
            if rate > budget.max_failure_rate:
                add("failures", scope, round(rate, 2), budget.max_failure_rate,
                    f"Add a state check before {scope} acts, and stop retrying the same failing step.")
        if a["ram_pct_max"] is not None and a["ram_pct_max"] > budget.max_ram_pct:
            add("ram", scope, a["ram_pct_max"], budget.max_ram_pct,
                f"Run {scope}'s work one task at a time until RAM drops below {budget.max_ram_pct:g}%.")
    return findings

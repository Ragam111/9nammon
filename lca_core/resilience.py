"""Plan A/B/C model routing for the local, resource-bounded LCA runtime.

This is orchestration only. It does not bind sockets, pull models, or claim
quantum-hardware support.
"""

from __future__ import annotations

PRIMARY_MODEL = "qwen2.5-coder:1.5b"
FALLBACK_MODEL = "qwen2.5-coder:0.5b"
ALLOWED_MODELS = frozenset((PRIMARY_MODEL, FALLBACK_MODEL))

PRIMARY_RAM_MB = 2200
LATENCY_FALLBACK_MS = 3000


def plan_route(
    *,
    ollama_status: str,
    available_ram_mb: int | None,
    latency_ms: int | None,
    preferred: str | None = None,
    hard_stop: bool = False,
) -> dict:
    """Return a verified, JSON-safe route decision."""
    if hard_stop:
        return {
            "plan": "C",
            "model": None,
            "fallback": "hard_stop",
            "reason": "hard stop requested",
        }

    if preferred is not None and preferred not in ALLOWED_MODELS:
        return {
            "plan": "C",
            "model": None,
            "fallback": "model_not_allowed",
            "reason": "preferred model is outside the host allowlist",
        }

    status = (ollama_status or "").strip().lower()
    if status not in ("up", "ok"):
        return {
            "plan": "B",
            "model": None,
            "fallback": "deterministic_heuristic",
            "reason": "Ollama unavailable",
        }

    ram = int(available_ram_mb or 0)
    latency = int(latency_ms or 0)
    chosen = preferred or PRIMARY_MODEL

    if chosen not in ALLOWED_MODELS:
        chosen = FALLBACK_MODEL
    if ram < PRIMARY_RAM_MB or latency > LATENCY_FALLBACK_MS:
        return {
            "plan": "B",
            "model": FALLBACK_MODEL,
            "fallback": "small_model",
            "reason": "low RAM or high latency",
        }

    if chosen == FALLBACK_MODEL:
        return {
            "plan": "B",
            "model": FALLBACK_MODEL,
            "fallback": "small_model",
            "reason": "operator selected the fallback model",
        }

    return {
        "plan": "A",
        "model": PRIMARY_MODEL,
        "fallback": None,
        "reason": "healthy Ollama, sufficient RAM, and low latency",
    }

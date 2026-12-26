"""Phase 3 execution primitives: bounded inference, route planning, mount validation,
and post-execution verification. This module has no listener or browser dependencies.
"""

from __future__ import annotations

import asyncio
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from .db import Database


class InferenceQueueFull(RuntimeError):
    pass


class CircuitBreaker:
    """Small consecutive-failure circuit for local model execution."""

    def __init__(self, failure_threshold: int = 2):
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be at least 1")
        self.failure_threshold = failure_threshold
        self.failures = 0
        self.is_open = False

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.is_open = True

    def record_success(self) -> None:
        self.failures = 0
        self.is_open = False


class InferenceGate:
    """One local inference slot. A second request is rejected instead of queued."""

    def __init__(self, max_workers: int = 1, max_waiting: int = 1):
        if max_workers != 1:
            raise ValueError("local inference requires max_workers=1")
        if max_waiting < 0:
            raise ValueError("max_waiting cannot be negative")
        self.max_workers = max_workers
        self.max_waiting = max_waiting
        self.queue_depth = 0
        self._slot = asyncio.Semaphore(1)
        self._executor = ThreadPoolExecutor(
            max_workers=self.max_workers,
            thread_name_prefix="lca-inference",
        )

    async def acquire(self) -> None:
        if self._slot.locked():
            self.queue_depth = 1
            raise InferenceQueueFull("local inference queue is full")
        await self._slot.acquire()
        self.queue_depth = 0

    async def release(self) -> None:
        if self._slot.locked():
            self._slot.release()
        self.queue_depth = 0

    @property
    def active(self) -> bool:
        return self._slot.locked()

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True)


class MountStatus(BaseModel):
    configured: bool
    status: Literal["not_configured", "mounted", "mount_missing"]
    path: str = ""


def validate_model_mount(path: str | None) -> MountStatus:
    value = str(path or "").strip()
    if not value:
        return MountStatus(configured=False, status="not_configured")
    target = Path(value)
    if target.is_dir():
        return MountStatus(configured=True, status="mounted", path=str(target))
    return MountStatus(configured=True, status="mount_missing", path=str(target))


class VerificationResult(BaseModel):
    passed: bool
    checks: dict[str, bool]
    reason: str = ""


_SECRET_RE = re.compile(
    r"(?i)\b(?:lca_[A-Za-z0-9_.-]+|sk-[A-Za-z0-9_-]+|ghp_[A-Za-z0-9]+|"
    r"TUNNEL_TOKEN\s*[=:]\s*\S+)\b"
)


def verify_execution(text: str) -> VerificationResult:
    value = str(text or "").strip()
    checks = {
        "non_empty": bool(value),
        "length_bounded": len(value) <= 100_000,
        "no_secret_marker": _SECRET_RE.search(value) is None,
    }
    passed = all(checks.values())
    reason = "" if passed else "model output failed post-execution verification"
    return VerificationResult(passed=passed, checks=checks, reason=reason)


class LcaExecutionContract(BaseModel):
    contract_version: Literal["1"] = "1"
    execution_id: str
    request_id: str = ""
    active_plan: Literal["A", "B", "C"]
    status: Literal["ok", "fallback", "error"]
    text: str = ""
    verifier_passed: bool
    latency_ms: int = Field(default=0, ge=0)


class ExecutionPlan(BaseModel):
    active_plan: Literal["A", "B", "C"]
    status: Literal["ok", "fallback", "error"]
    model: str | None = None
    reason: str


def resolve_execution_plan(
    ollama_status: str,
    available_ram_mb: int,
    latency_ms: int,
) -> ExecutionPlan:
    if str(ollama_status or "").strip().lower() not in ("ok", "up"):
        return ExecutionPlan(
            active_plan="C",
            status="error",
            model=None,
            reason="Ollama unavailable: deterministic fallback",
        )
    ram = int(available_ram_mb or 0)
    latency = int(latency_ms or 0)
    if ram < 2200 or latency > 3000:
        plan = "B"
        status = "fallback"
        model = "qwen2.5-coder:0.5b"
        reason = "low RAM or high latency"
    else:
        plan = "A"
        status = "ok"
        model = "qwen2.5-coder:1.5b"
        reason = "healthy Ollama, sufficient RAM, and low latency"
    return ExecutionPlan(
        active_plan=plan,
        status=status,
        model=model,
        reason=reason,
    )


def record_verification(
    db: Database,
    execution_id: str,
    verifier: VerificationResult,
    active_plan: str,
    latency_ms: int,
) -> None:
    import json

    payload = json.dumps(verifier.checks, ensure_ascii=False)
    with db.session() as conn:
        conn.execute(
            "INSERT INTO verification_records "
            "(execution_id, layer_6_passed, domain_checks_json) VALUES (?, ?, ?)",
            (execution_id, 1 if verifier.passed else 0, payload),
        )
        conn.execute(
            "UPDATE execution_logs SET active_plan=?, latency_ms=? WHERE id=?",
            (active_plan, max(0, int(latency_ms)), execution_id),
        )


def record_system_event(
    db: Database,
    *,
    layer_id: int,
    event_type: str,
    message: str,
) -> None:
    if layer_id not in range(1, 9):
        raise ValueError("layer_id must be between 1 and 8")
    with db.session() as conn:
        conn.execute(
            "INSERT INTO system_events (layer_id, event_type, message) VALUES (?, ?, ?)",
            (layer_id, event_type, message),
        )

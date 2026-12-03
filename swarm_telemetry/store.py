"""SQLite ledger of agent token events. Parametrised SQL, one connection per call."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
import threading
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

MAX_AGENT = 64
MAX_TEXT = 128
MAX_TOKENS = 10_000_000  # one event; anything larger is a client bug

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL    NOT NULL,
    cycle       TEXT    NOT NULL,
    agent       TEXT    NOT NULL,
    domain      TEXT    NOT NULL,
    provider    TEXT    NOT NULL,
    model       TEXT    NOT NULL,
    tokens_in   INTEGER NOT NULL,
    tokens_out  INTEGER NOT NULL,
    latency_ms  INTEGER,
    ok          INTEGER NOT NULL,
    usd         TEXT,
    cpu_pct     REAL,
    ram_pct     REAL
);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS events_cycle ON events(cycle);
CREATE TABLE IF NOT EXISTS reports (
    cycle     TEXT PRIMARY KEY,
    ts        REAL NOT NULL,
    findings  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS reports_ts ON reports(ts);
"""
MAX_CARRIED = 8  # constraints carried into a new run; more would be prompt bloat itself

DOMAINS = ("A", "B", "-")


class EventError(ValueError):
    pass


def _text(value, name: str, limit: int, default: str | None = None) -> str:
    if value is None and default is not None:
        return default
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise EventError(f"{name} must be a non-empty string up to {limit} chars")
    return value.strip()


def _count(value, name: str, required: bool = True) -> int | None:
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_TOKENS:
        raise EventError(f"{name} must be an integer between 0 and {MAX_TOKENS}")
    return value


def _hw_sample() -> tuple[float | None, float | None]:
    """Non-blocking CPU/RAM reading. psutil is optional; missing means no numbers."""
    try:
        import psutil
    except ImportError:
        return None, None
    try:
        return float(psutil.cpu_percent(interval=None)), float(psutil.virtual_memory().percent)
    except Exception:  # noqa: BLE001 — telemetry must never break the caller
        return None, None


def _price(provider: str, model: str, tokens_in: int, tokens_out: int) -> str | None:
    try:
        from app.providers.pricing import estimate_cost
    except ImportError:
        return None
    usage = SimpleNamespace(input_tokens=tokens_in, output_tokens=tokens_out, estimated=False)
    try:
        est = estimate_cost(provider, model, usage)
    except Exception:  # noqa: BLE001 — an unpriced call is still logged
        return None
    return None if est.usd is None else str(est.usd)


class TelemetryStore:
    def __init__(self, path: Path | str, sync: bool = False, sample_hw=_hw_sample, price=_price):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._sync = "FULL" if sync else "NORMAL"
        self._sample_hw = sample_hw
        self._price = price
        self._lock = threading.Lock()
        with self._connect() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _connect(self):
        """One connection per call: commit on success, roll back on error, always close."""
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(f"PRAGMA synchronous={self._sync}")
            with db:
                yield db
        finally:
            db.close()

    def record(self, event: dict, now: float | None = None) -> dict:
        if not isinstance(event, dict):
            raise EventError("event must be a JSON object")
        row = {
            "ts": time.time() if now is None else now,
            "cycle": _text(event.get("cycle"), "cycle", MAX_TEXT, default="-"),
            "agent": _text(event.get("agent"), "agent", MAX_AGENT),
            "domain": _text(event.get("domain"), "domain", 1, default="-"),
            "provider": _text(event.get("provider"), "provider", MAX_TEXT, default="unknown").lower(),
            "model": _text(event.get("model"), "model", MAX_TEXT, default="unknown"),
            "tokens_in": _count(event.get("tokens_in"), "tokens_in"),
            "tokens_out": _count(event.get("tokens_out"), "tokens_out"),
            "latency_ms": _count(event.get("latency_ms"), "latency_ms", required=False),
            "ok": 0 if event.get("ok") is False else 1,
        }
        if row["domain"] not in DOMAINS:
            raise EventError("domain must be 'A', 'B' or omitted")
        row["usd"] = self._price(row["provider"], row["model"], row["tokens_in"], row["tokens_out"])
        row["cpu_pct"], row["ram_pct"] = self._sample_hw()
        cols = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        with self._lock, self._connect() as db:
            cur = db.execute(f"INSERT INTO events ({cols}) VALUES ({marks})", row)
            row["id"] = cur.lastrowid
        return row

    def recent(self, limit: int = 100) -> list[dict]:
        limit = max(1, min(int(limit), 1000))
        with self._connect() as db:
            rows = db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def summary(self, since: float = 0.0, cycle: str | None = None) -> dict:
        where, args = "ts >= ?", [since]
        if cycle:
            where += " AND cycle = ?"
            args.append(cycle)
        with self._connect() as db:
            rows = db.execute(
                f"SELECT agent, domain, COUNT(*) n, SUM(tokens_in) tin, SUM(tokens_out) tout, "
                f"SUM(1 - ok) failures, AVG(latency_ms) lat, GROUP_CONCAT(usd, '|') usds, "
                f"MAX(cpu_pct) cpu_max, MAX(ram_pct) ram_max "
                f"FROM events WHERE {where} GROUP BY agent, domain ORDER BY agent",
                args,
            ).fetchall()
        agents, total = [], {"calls": 0, "tokens_in": 0, "tokens_out": 0, "failures": 0, "usd": Decimal(0)}
        priced_all = True
        for r in rows:
            usds = [u for u in (r["usds"] or "").split("|") if u]
            usd = sum((Decimal(u) for u in usds), Decimal(0))
            priced = len(usds) == r["n"]
            priced_all &= priced
            agents.append({
                "agent": r["agent"], "domain": r["domain"], "calls": r["n"],
                "tokens_in": r["tin"], "tokens_out": r["tout"], "failures": r["failures"],
                "avg_latency_ms": None if r["lat"] is None else round(r["lat"]),
                "usd": str(usd), "usd_complete": priced,
                "cpu_pct_max": r["cpu_max"], "ram_pct_max": r["ram_max"],
            })
            total["calls"] += r["n"]
            total["tokens_in"] += r["tin"]
            total["tokens_out"] += r["tout"]
            total["failures"] += r["failures"]
            total["usd"] += usd
        total["usd"] = str(total["usd"])
        total["usd_complete"] = priced_all
        return {"since": since, "cycle": cycle, "total": total, "agents": agents}

    # --- governance reports: what the next run starts from ---------------------------------

    def save_report(self, cycle: str, findings: list[dict], now: float | None = None) -> None:
        """Keep the governance verdict for ``cycle``; re-evaluating a cycle replaces it."""
        cycle = _text(cycle, "cycle", MAX_TEXT)
        keep = [{k: f.get(k) for k in ("code", "scope", "severity", "directive")} for f in findings]
        with self._lock, self._connect() as db:
            db.execute("INSERT OR REPLACE INTO reports (cycle, ts, findings) VALUES (?, ?, ?)",
                       (cycle, time.time() if now is None else now, json.dumps(keep)))

    def carried_constraints(self, max_age_s: float = 86_400, now: float | None = None) -> dict:
        """Directives from the most recent report, if it is recent.

        Only the latest report counts: once a cycle comes back clean, nothing carries.
        """
        now = time.time() if now is None else now
        with self._connect() as db:
            row = db.execute("SELECT cycle, ts, findings FROM reports ORDER BY ts DESC, rowid DESC LIMIT 1"
                             ).fetchone()
        if row is None or now - row["ts"] > max_age_s:
            return {"cycle": None, "constraints": []}
        seen, out = set(), []
        for f in json.loads(row["findings"]):
            d = f.get("directive")
            if d and d not in seen:
                seen.add(d)
                out.append(f)
        return {"cycle": row["cycle"], "ts": row["ts"], "constraints": out[:MAX_CARRIED]}

"""Long, resumable map -> reduce jobs over very large inputs on a small local model.

A 1.5B model on a CPU sees a few thousand tokens at a time. To run one task ("find bugs",
"summarize the architecture", "write docs for each module") over a folder or corpus far larger
than that, this module:

1. **Plans** (streamed from disk, never all in RAM): walks the inputs, skips ignored and binary
   files, and cuts every file into chunks at line boundaries so that one chunk + the prompt + the
   answer fit in ``num_ctx``. Only byte offsets go into the state database, not the text.
2. **Maps**: one model call per chunk, the answer stored per chunk.
3. **Reduces in levels**: consecutive answers are grouped while they fit, each group merged by one
   call, level after level, until a single answer is left. Every level's outputs are kept.

State lives in one SQLite file (WAL). Every chunk has a status (pending / running / done /
failed), an attempt count, and its output. Re-running the same command after Ctrl-C, a crash or a
power cut continues where it stopped; a finished chunk is never sent again (see ``_finish``).

Safety on an 8 GB, CPU-only host:
- one model call at a time, each with a hard deadline (``OllamaClient.chat``)
- retries with exponential backoff and a maximum attempt count; a chunk that keeps failing is
  marked failed and the job goes on (listed in the report)
- connection refused = Ollama is down: the runner waits with backoff (no attempt is used) and
  gives up cleanly, resumable, after ``down_max_wait_s``
- before every call, RAM pressure (``app.resource_budget.ram_pressure``) pauses the job; with
  ``allow_fallback`` a long pressure switches to ``qwen2.5-coder:0.5b``
- the runner itself keeps bounded memory: chunk text is read only when it is sent, the answer is
  capped, and results are streamed from SQLite when reports are written

Talks to Ollama on 127.0.0.1 only. Standard library only (psutil is used through
``app.resource_budget`` when it is installed).
"""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import socket
import sqlite3
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import resource_budget  # noqa: E402
from app.chat_context import MESSAGE_OVERHEAD, SAFETY_MARGIN, estimate_tokens  # noqa: E402
from app.chat_rag import EXTRA_IGNORE  # noqa: E402
from app.context_manager import _is_ignored, load_ignore_patterns, scan_workspace  # noqa: E402
from app.providers.ollama import token_counts as ollama_token_counts  # noqa: E402
from app.trained_model import TAG as LCA_AI_TAG  # noqa: E402
from local_coder import get_tuning_options, with_keep_alive  # noqa: E402

HOST = "127.0.0.1"
DEFAULT_PORT = 11434
DEFAULT_MODEL = "qwen2.5-coder:1.5b"
FALLBACK_MODEL = "qwen2.5-coder:0.5b"
ALLOWED_MODELS = (DEFAULT_MODEL, FALLBACK_MODEL)

STATE_DB = "state.sqlite"
LOG_FILE = "longrun.log"
LOCK_FILE = "longrun.lock"
REPORT_MD = "report.md"
REPORT_JSON = "report.json"
LEVELS_DIR = "levels"

NOTHING = "(nothing relevant)"
NOTE_OVERHEAD = 12                # "--- notes N ---" header and blank lines around one note
MAX_CONSECUTIVE_FAILURES = 6      # systemic failed calls in a row (over 3+ items) that stop the job
BREAKER_MIN_ITEMS = 3
# JobConfig fields outside the fingerprint: a resume may change them.
TUNABLE_FIELDS = frozenset({"timeout_s", "max_attempts", "ram_threshold", "down_max_wait_s",
                            "max_consecutive_failures", "model", "port", "allow_fallback"})
# Error text that means the host ran out of memory, matched case-insensitively inside an
# in-stream {"error": ...} or an HTTP 5xx body. Why each one: "out of memory" is CUDA's and
# llama.cpp's wording ("CUDA error: out of memory"); "failed to allocate" is ggml's ("failed to
# allocate ... buffer"); "cannot allocate memory" is the C library's text for ENOMEM;
# "insufficient memory" and "not enough memory" are the generic forms; "more system memory" is
# Ollama's "model requires more system memory (...) than is available (...)". None of these was
# checked against a real Ollama: the exact wording can differ between versions. "llama runner
# process has terminated" is not here on purpose: one bad input can cause it too.
OOM_PATTERNS = ("out of memory", "failed to allocate", "cannot allocate memory",
                "insufficient memory", "not enough memory", "more system memory")
MAX_LINE_BYTES = 1 << 16          # one NDJSON line from Ollama is far smaller than this
BINARY_SNIFF = 8192
INSERT_BATCH = 2000               # plan rows per executemany / commit
COMMIT_INTERVAL_S = 5.0           # "running" marks are committed at most this often

# Throughput used by --dry-run before anything is measured. Measured on the operator's i3
# (docs/BENCHMARK_RESULTS.md, llama.cpp CPU): 0.5B prefill 93.9 tok/s, generation 19.7 tok/s.
# 1.5B generation ~10 tok/s (deploy/gateway/app_server.example.py, CHAT_MAX_TOKENS comment).
# 1.5B prefill was never measured in the repo: 0.5B's figure divided by 3 (3x the weights) is an
# assumption, and the status command switches to the measured speed as soon as calls finish.
PREFILL_TPS = {DEFAULT_MODEL: 31.0, FALLBACK_MODEL: 93.9}
DECODE_TPS = {DEFAULT_MODEL: 10.0, FALLBACK_MODEL: 19.7}

MAP_SYSTEM = (
    "You are a careful senior software engineer working through a very large input one part at "
    "a time. You see only one part. Do the task for this part only. Answer in short bullet "
    "points and name files and line numbers. If this part has nothing relevant to the task, "
    f"answer exactly: {NOTHING}"
)
REDUCE_SYSTEM = (
    "You merge notes that were written about consecutive parts of a very large input. Keep "
    "concrete findings with their file names and line numbers, remove duplicates, and answer in "
    "short bullet points."
)


# --------------------------------------------------------------------------- models / client


def model_allowed(model: str) -> bool:
    """CLAUDE.md: only qwen2.5-coder:1.5b / 0.5b and the repo's own lca-ai:* tags."""
    return model in ALLOWED_MODELS or bool(LCA_AI_TAG.match(model or ""))


class OllamaDown(Exception):
    """Nothing is listening on the Ollama port (connection refused)."""


class CallTimeout(Exception):
    """The call passed its hard deadline."""


class CallError(Exception):
    """Ollama answered, but not with a usable reply.

    ``systemic`` = the fault is in Ollama or the model, not in this input: HTTP 404 (model not
    pulled, also ``model_missing``), HTTP 5xx (runner crashed, out of memory), or a broken
    connection. An empty or useless answer is not systemic. An error inside the stream ("llama
    runner process has terminated") can come from one bad input, so it is not marked systemic:
    the runner counts it only when Ollama stops answering /api/version afterwards, unless its
    text matches ``OOM_PATTERNS`` (``oom``): running out of memory is the host's fault."""

    def __init__(self, message: str, systemic: bool = False, model_missing: bool = False,
                 oom: bool = False):
        super().__init__(message)
        self.systemic = systemic or model_missing or oom
        self.model_missing = model_missing
        self.oom = oom


def is_oom(text) -> bool:
    low = str(text or "").lower()
    return any(p in low for p in OOM_PATTERNS)


class OllamaUnavailable(Exception):
    """Ollama stayed down longer than the runner is allowed to wait."""


class CircuitOpen(Exception):
    """Many calls in a row failed: something is wrong with Ollama or the model, not the input."""


class JobBusy(Exception):
    """Another runner holds this job directory."""


class OllamaClient:
    """Minimal Ollama ``/api/chat`` client with a hard overall deadline.

    Not ``model_backend.OllamaBackend``: that one is fixed to ``localhost:11434`` (``OLLAMA_URL``),
    caps the timeout at 280 s for Cloudflare, and folds "down", "timeout" and "bad reply" into one
    BackendError. The runner needs the three told apart (down = wait without using an attempt)
    and a port tests can point at a fake server. Options and keep_alive come from local_coder,
    token counts from ``app.providers.ollama``, as in model_backend.
    """

    def __init__(self, port: int = DEFAULT_PORT, host: str = HOST):
        if host != HOST:
            raise ValueError("the long-run engine talks to Ollama on 127.0.0.1 only")
        self.host = host
        self.port = int(port)

    def healthy(self, timeout: float = 3.0) -> bool:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            conn.request("GET", "/api/version")
            resp = conn.getresponse()
            resp.read(4096)
            return resp.status == 200
        except (OSError, http.client.HTTPException):
            return False
        finally:
            conn.close()

    def chat(self, model: str, messages: list, num_ctx: int, num_predict: int,
             timeout_s: float) -> tuple[str, dict]:
        deadline = time.monotonic() + float(timeout_s)
        opts = get_tuning_options(num_ctx)
        opts.update({"num_predict": int(num_predict), "temperature": 0.2})
        body = json.dumps(with_keep_alive(
            {"model": model, "messages": messages, "stream": True, "options": opts}
        )).encode("utf-8")
        max_chars = max(2000, int(num_predict) * 8)
        conn = http.client.HTTPConnection(self.host, self.port, timeout=min(10.0, float(timeout_s)))
        # A socket timeout only bounds each recv: a server that sends one byte at a time would
        # never trip it. The watchdog shuts the socket at the deadline, whatever is being read.
        # The socket is kept here: http.client drops conn.sock when a response will close the
        # connection, while the response keeps reading from it.
        fired = threading.Event()
        held: dict = {}

        def expire():
            fired.set()
            sock = held.get("sock")
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        watchdog = threading.Timer(float(timeout_s), expire)
        watchdog.daemon = True
        watchdog.start()
        try:
            try:
                conn.request("POST", "/api/chat", body, {"Content-Type": "application/json"})
            except ConnectionRefusedError as e:
                raise OllamaDown(str(e)) from e
            held["sock"] = conn.sock
            if fired.is_set():           # the deadline passed while connecting
                raise CallTimeout("deadline passed")
            self._arm(held["sock"], deadline)
            resp = conn.getresponse()
            if resp.status != 200:
                detail = resp.read(300).decode("utf-8", "replace").strip()
                raise CallError(f"HTTP {resp.status}: {detail[:200]}",
                                systemic=resp.status >= 500, model_missing=resp.status == 404,
                                oom=resp.status >= 500 and is_oom(detail))
            parts: list[str] = []
            size = 0
            while True:
                self._arm(held["sock"], deadline)
                line = resp.readline(MAX_LINE_BYTES)
                if not line:
                    raise CallError("Ollama closed the stream before the answer ended",
                                    systemic=True)
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("error"):
                    raise CallError(f"Ollama error: {str(chunk['error'])[:200]}",
                                    oom=is_oom(chunk["error"]))
                message = chunk.get("message")
                piece = message.get("content") if isinstance(message, dict) else None
                if isinstance(piece, str) and piece:
                    parts.append(piece)
                    size += len(piece)
                if chunk.get("done") or size >= max_chars:
                    return "".join(parts)[:max_chars], ollama_token_counts(chunk)
        except (TimeoutError, socket.timeout) as e:
            raise CallTimeout(f"no complete answer within {timeout_s:g} s") from e
        except ConnectionRefusedError as e:
            raise OllamaDown(str(e)) from e
        except (OSError, http.client.HTTPException, CallError) as e:
            if fired.is_set():
                raise CallTimeout(f"no complete answer within {timeout_s:g} s") from e
            if isinstance(e, CallError):
                raise
            raise CallError(f"{type(e).__name__}: {e}", systemic=True) from e
        finally:
            watchdog.cancel()
            conn.close()

    @staticmethod
    def _arm(sock, deadline: float) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CallTimeout("deadline passed")
        if sock is not None:
            try:
                sock.settimeout(remaining)
            except OSError:
                pass                     # already shut by the watchdog; the read will fail


# --------------------------------------------------------------------------- helpers


def estimate_bytes(line: bytes) -> int:
    """``chat_context.estimate_tokens`` for one raw line (fast path for ASCII)."""
    if line.isascii():
        return -(-len(line) * 2 // 7)
    return estimate_tokens(line.decode("utf-8", "replace"))


def _cut_to_tokens(text: str, max_tokens: int) -> str:
    """``text`` shortened (head and tail kept) until ``estimate_tokens`` is <= ``max_tokens``."""
    if estimate_tokens(text) <= max_tokens:
        return text
    marker = "\n…[cut]…\n"
    keep = max(0, (max_tokens - estimate_tokens(marker)) * 2)   # 2 chars per token covers Thai
    while True:
        head = keep * 2 // 3
        out = f"{text[:head]}{marker}{text[len(text) - (keep - head):] if keep > head else ''}"
        if estimate_tokens(out) <= max_tokens or keep == 0:
            return out
        keep = keep * 9 // 10


def _is_nothing(text) -> bool:
    return (text or "").strip().lower().rstrip(".") == NOTHING


def _messages_tokens(messages: list) -> int:
    return sum(estimate_tokens(m["content"]) + MESSAGE_OVERHEAD for m in messages)


def atomic_write(path: Path, writer: Callable) -> None:
    """Write through ``writer(file)`` into a temp file, fsync, then replace ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        writer(f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def fmt_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m {seconds % 60}s"


def reduce_calls_estimate(n_outputs: int, out_tokens: int, budget: int) -> int:
    """Merge calls needed to bring ``n_outputs`` answers of ``out_tokens`` down to one."""
    per_group = max(2, budget // max(1, out_tokens))
    calls, n = 0, n_outputs
    while n > 1:
        n = -(-n // per_group)
        calls += n
    return calls


class JobLock:
    """OS file lock on the job directory: released by the OS if the process dies."""

    def __init__(self, path: Path):
        self.path = path
        self.f = None

    def acquire(self) -> None:
        self.f = open(self.path, "a+", encoding="ascii")
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            self.f.close()
            self.f = None
            raise JobBusy(f"another runner is using {self.path.parent}") from e

    def release(self) -> None:
        if self.f is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self.f.close()
        self.f = None


def set_low_priority() -> str:
    """Lower this process's CPU priority (the runner only; Ollama keeps its own)."""
    if hasattr(os, "nice"):
        try:
            os.nice(10)
            return "nice +10"
        except OSError as e:
            return f"nice failed: {e}"
    psutil = resource_budget.psutil
    if psutil is not None:
        try:
            psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
            return "below normal priority"
        except Exception as e:  # noqa: BLE001 - priority is best effort
            return f"priority change failed: {e}"
    return "no way to lower priority here"


# --------------------------------------------------------------------------- config / schema


@dataclass
class JobConfig:
    inputs: list
    task: str
    num_ctx: int = 4096
    answer_tokens: int = 0            # 0 = min(512, num_ctx // 6)
    model: str = DEFAULT_MODEL
    allow_fallback: bool = False
    timeout_s: float = 600.0
    max_attempts: int = 3
    backoff_s: float = 10.0
    backoff_max_s: float = 300.0
    ram_threshold: float = 85.0
    ram_pause_s: float = 15.0
    fallback_after_s: float = 120.0
    down_max_wait_s: float = 3600.0
    max_consecutive_failures: int = MAX_CONSECUTIVE_FAILURES   # 0 = never stop early
    port: int = DEFAULT_PORT
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        self.inputs = [str(Path(p).expanduser().resolve()) for p in self.inputs]
        self.task = (self.task or "").strip()
        self.num_ctx = int(self.num_ctx)
        if not self.answer_tokens:
            self.answer_tokens = min(512, self.num_ctx // 6)
        self.answer_tokens = int(self.answer_tokens)

    def validate(self) -> None:
        if not self.inputs:
            raise ValueError("give at least one --input")
        for p in self.inputs:
            if not Path(p).exists():
                raise ValueError(f"input not found: {p}")
        if not self.task:
            raise ValueError("give a --task")
        if not 1024 <= self.num_ctx <= 32768:
            raise ValueError("--num-ctx must be between 1024 and 32768")
        if not model_allowed(self.model):
            raise ValueError(f"model not allowed on this host: {self.model} "
                             f"(use {DEFAULT_MODEL}, {FALLBACK_MODEL} or an lca-ai:* tag)")
        if self.max_attempts < 1:
            raise ValueError("--max-attempts must be at least 1")
        if self.timeout_s <= 0:
            raise ValueError("--timeout must be positive")
        if isinstance(self.port, bool) or not isinstance(self.port, int) \
                or not 1 <= self.port <= 65535:
            raise ValueError(f"--port must be a whole number from 1 to 65535 (got {self.port!r})")
        overhead = map_overhead(self.task, "x" * 60)
        if overhead + self.answer_tokens > self.num_ctx // 2:
            raise ValueError(f"the task is too long for num_ctx {self.num_ctx}: shorten it "
                             f"or raise --num-ctx")

    def fingerprint(self) -> str:
        key = json.dumps([sorted(self.inputs), self.task, self.num_ctx, self.answer_tokens],
                         ensure_ascii=False)
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def map_messages(task: str, part: int, total: int, rel: str, lo: int, hi: int,
                 text: str) -> list:
    user = (f"Task: {task}\n\nPart {part} of {total}: {rel} (lines {lo}-{hi})\n"
            f"```\n{text}\n```")
    return [{"role": "system", "content": MAP_SYSTEM}, {"role": "user", "content": user}]


def reduce_messages(task: str, first: int, last: int, notes: list, final: bool) -> list:
    body = "\n\n".join(f"--- notes {i} ---\n{t}" for i, t in notes)
    ask = ("Write the final answer to the task from these notes." if final
           else "Merge these notes into one shorter set of notes.")
    user = f"Task: {task}\n\nNotes on parts {first}-{last}:\n\n{body}\n\n{ask}"
    return [{"role": "system", "content": REDUCE_SYSTEM}, {"role": "user", "content": user}]


def map_overhead(task: str, rel: str) -> int:
    return _messages_tokens(map_messages(task, 999999, 999999, rel, 9999999, 9999999, "")) \
        + SAFETY_MARGIN


def reduce_overhead(task: str) -> int:
    return _messages_tokens(reduce_messages(task, 999999, 999999, [], True)) + SAFETY_MARGIN


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL, rel TEXT NOT NULL,
    size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY, level INTEGER NOT NULL, seq INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
    file_id INTEGER, start INTEGER, end INTEGER, line_lo INTEGER, line_hi INTEGER,
    in_lo INTEGER, in_hi INTEGER, est_tokens INTEGER,
    output TEXT, error TEXT, model TEXT, seconds REAL,
    prompt_tokens INTEGER, completion_tokens INTEGER, updated REAL,
    UNIQUE (level, seq));
CREATE INDEX IF NOT EXISTS items_todo ON items (status, level, id);
"""


def open_db(path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30.0, isolation_level="DEFERRED")
    conn.row_factory = sqlite3.Row
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
        # NORMAL in WAL: a commit survives a process crash; a power cut can lose only the last
        # few commits, never corrupt the file. No fsync per commit, so the HDD is not thrashed.
        conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def get_meta(conn, key: str, default=None):
    row = conn.execute("SELECT v FROM meta WHERE k = ?", (key,)).fetchone()
    return row["v"] if row else default


def set_meta(conn, key: str, value) -> None:
    conn.execute("INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                 (key, str(value)))


# --------------------------------------------------------------------------- planning


def iter_input_files(inputs: list, exclude: Optional[Path] = None) -> Iterator[tuple[Path, str]]:
    """(path, display name) for every readable text file, in a stable order."""
    exclude = exclude.resolve() if exclude else None
    for raw in inputs:
        root = Path(raw)
        if root.is_file():
            patterns = [p for p in load_ignore_patterns(root.parent) + list(EXTRA_IGNORE)
                        if p != "*.log"]           # a log named explicitly is wanted
            if not _is_ignored(root.name, patterns):
                yield root, root.name
            continue
        patterns = list(EXTRA_IGNORE)
        found = scan_workspace(root)               # honours DEFAULT_IGNORE_PATTERNS + .lcaignore
        for path in sorted(found, key=lambda p: p.relative_to(root).as_posix()):
            rel = path.relative_to(root).as_posix()
            if _is_ignored(rel, patterns):
                continue
            if exclude is not None:
                try:
                    path.resolve().relative_to(exclude)
                    continue                       # never read the job's own state
                except ValueError:
                    pass
            yield path, f"{root.name}/{rel}"


def _is_binary(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return b"\0" in f.read(BINARY_SNIFF)
    except OSError:
        return True


def chunk_file(path: Path, budget: int) -> Iterator[tuple[int, int, int, int, int]]:
    """Yield (start, end, line_lo, line_hi, est_tokens) byte ranges of at most ``budget`` tokens.

    Reads one line at a time, a long line in pieces of at most ``3 * budget`` bytes (that many
    bytes never estimate above ``budget``), and never splits a UTF-8 character."""
    cap = max(64, budget * 3)
    with open(path, "rb") as f:
        start = pos = 0
        line_no = lo = 1          # line_no: the line that the next byte belongs to
        tokens = 0
        ended_nl = False
        while True:
            line = f.readline(cap)
            if not line:
                break
            if len(line) == cap and not line.endswith(b"\n"):
                i = len(line) - 1
                while i > 0 and (line[i] & 0xC0) == 0x80 and len(line) - i < 4:
                    i -= 1
                lead = line[i]
                need = 1 if lead < 0x80 else 2 if lead < 0xE0 else 3 if lead < 0xF0 else 4
                if len(line) - i < need and i > 0:
                    f.seek(i - len(line), os.SEEK_CUR)
                    line = line[:i]
            t = estimate_bytes(line)
            if tokens and tokens + t > budget:
                yield start, pos, lo, line_no - 1 if ended_nl else line_no, tokens
                start, tokens, lo = pos, 0, line_no
            tokens += t
            pos += len(line)
            ended_nl = line.endswith(b"\n")
            if ended_nl:
                line_no += 1
        if tokens:
            yield start, pos, lo, line_no - 1 if ended_nl else line_no, tokens


def plan(conn: sqlite3.Connection, cfg: JobConfig, exclude: Optional[Path] = None,
         log: Callable = print) -> dict:
    """Write the level-0 plan (files + chunk byte ranges) into ``conn``. Restartable."""
    conn.execute("DELETE FROM items")
    conn.execute("DELETE FROM files")
    conn.commit()
    files = chunks = tokens = skipped = 0
    rows: list = []
    seq = 0
    for path, rel in iter_input_files(cfg.inputs, exclude):
        try:
            st = path.stat()
        except OSError:
            skipped += 1
            continue
        if st.st_size == 0 or _is_binary(path):
            skipped += 1
            continue
        budget = cfg.num_ctx - cfg.answer_tokens - map_overhead(cfg.task, rel)
        cur = conn.execute("INSERT INTO files (path, rel, size, mtime_ns) VALUES (?, ?, ?, ?)",
                           (str(path), rel, st.st_size, st.st_mtime_ns))
        file_id = cur.lastrowid
        files += 1
        try:
            for start, end, lo, hi, est in chunk_file(path, budget):
                rows.append((0, seq, file_id, start, end, lo, hi, est))
                seq += 1
                chunks += 1
                tokens += est
                if len(rows) >= INSERT_BATCH:
                    _insert_chunks(conn, rows)
        except OSError as e:
            log(f"[plan] cannot read {rel}: {e}")
        if files % 500 == 0:
            log(f"[plan] {files} files, {chunks} chunks so far")
    _insert_chunks(conn, rows)
    summary = {"files": files, "chunks": chunks, "est_tokens": tokens, "skipped_files": skipped}
    set_meta(conn, "plan", json.dumps(summary))
    set_meta(conn, "plan_done", "1")
    conn.commit()
    return summary


def _insert_chunks(conn, rows: list) -> None:
    if rows:
        conn.executemany(
            "INSERT INTO items (level, seq, file_id, start, end, line_lo, line_hi, est_tokens) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.commit()
        rows.clear()


def estimate_plan(cfg: JobConfig, summary: dict) -> dict:
    """Rough call count and time from the plan and the throughput constants above."""
    n = summary["chunks"]
    prefill = PREFILL_TPS.get(cfg.model, PREFILL_TPS[DEFAULT_MODEL])
    decode = DECODE_TPS.get(cfg.model, DECODE_TPS[DEFAULT_MODEL])
    map_prompt = summary["est_tokens"] + n * map_overhead(cfg.task, "x" * 40)
    map_s = map_prompt / prefill + n * cfg.answer_tokens / decode
    budget = cfg.num_ctx - cfg.answer_tokens - reduce_overhead(cfg.task)
    r_calls = reduce_calls_estimate(n, cfg.answer_tokens, budget // 2 * 2)
    per_reduce = (cfg.num_ctx - cfg.answer_tokens) / prefill + cfg.answer_tokens / decode
    total = map_s + r_calls * per_reduce
    return {"map_calls": n, "reduce_calls": r_calls, "est_seconds": round(total),
            "prefill_tps": prefill, "decode_tps": decode}


# --------------------------------------------------------------------------- runner


class Runner:
    """Runs one job directory to the end (or until interrupted). One model call at a time."""

    def __init__(self, job_dir, cfg: Optional[JobConfig] = None, *, client=None,
                 ram_check: Optional[Callable[[], bool]] = None,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 echo: bool = True, retry_failed: bool = False,
                 overrides: Optional[dict] = None):
        self.retry_failed = retry_failed
        self._streak_calls = 0
        self._streak_items: set = set()
        self.stop_note = ""
        self.job_dir = Path(job_dir).expanduser().resolve()
        self.job_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.job_dir / STATE_DB
        self.conn = open_db(self.db_path)
        stored = get_meta(self.conn, "config")
        if cfg is None:
            if stored is None:
                raise ValueError(f"no job in {self.job_dir}: give --input and --task")
            cfg = JobConfig(**json.loads(stored))
        elif stored is not None:
            old = JobConfig(**json.loads(stored))
            if old.fingerprint() != cfg.fingerprint():
                raise ValueError(
                    f"{self.job_dir} holds a different job (inputs, task, num_ctx or answer "
                    "size changed). Use a new --job-dir, or delete this one to start over.")
        for key, value in (overrides or {}).items():
            if key not in TUNABLE_FIELDS:
                raise ValueError(f"{key} cannot change on an existing job")
            setattr(cfg, key, value)
        cfg.validate()
        self.cfg = cfg
        self.client = client or OllamaClient(cfg.port)
        self.ram_check = ram_check or (lambda: resource_budget.ram_pressure(cfg.ram_threshold))
        self.sleep = sleep
        self.clock = clock
        self.model = cfg.model
        self.lock = JobLock(self.job_dir / LOCK_FILE)
        self.log = self._make_logger(echo)
        self._last_commit = 0.0
        self.calls = 0

    # ---- plumbing

    def _make_logger(self, echo: bool) -> logging.Logger:
        logger = logging.getLogger(f"lca.longrun.{id(self)}")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        handler = logging.FileHandler(self.job_dir / LOG_FILE, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        logger.addHandler(handler)
        if echo:
            logger.addHandler(logging.StreamHandler(sys.stderr))
        return logger

    def close(self) -> None:
        try:
            self.conn.commit()
        except sqlite3.Error:
            pass
        self.conn.close()
        for h in list(self.log.handlers):
            h.close()
            self.log.removeHandler(h)
        self.lock.release()

    def _commit(self, force: bool = False) -> None:
        now = self.clock()
        if force or now - self._last_commit >= COMMIT_INTERVAL_S:
            self.conn.commit()
            self._last_commit = now

    # ---- main loop

    def run(self) -> dict:
        self.lock.acquire()
        set_meta(self.conn, "config", json.dumps(asdict(self.cfg), ensure_ascii=False))
        self.conn.commit()
        if get_meta(self.conn, "plan_done") != "1":
            self.log.info("[plan] scanning inputs (streamed from disk)")
            summary = plan(self.conn, self.cfg, exclude=self.job_dir, log=self.log.info)
            self.log.info(f"[plan] {summary['files']} files -> {summary['chunks']} chunks, "
                          f"~{summary['est_tokens']:,} tokens")
        # An interrupted call did not finish: give its attempt back, as Ctrl-C does.
        reset = self.conn.execute("UPDATE items SET status = 'pending', "
                                  "attempts = MAX(0, attempts - 1) WHERE status = 'running'")
        if reset.rowcount:
            self.log.info(f"[resume] {reset.rowcount} interrupted item(s) back to pending")
        if self.retry_failed:
            self._reset_failed()
        # A failed merge holds the notes of many chunks: always try it again on a new run.
        merges = self.conn.execute("UPDATE items SET status = 'pending', attempts = 0 "
                                   "WHERE level > 0 AND status = 'failed'")
        if merges.rowcount:
            self.log.info(f"[resume] retrying {merges.rowcount} failed merge(s)")
        self.conn.commit()
        self._choose_start_model()
        try:
            while True:
                row = self.conn.execute(
                    "SELECT * FROM items WHERE status = 'pending' ORDER BY level, id LIMIT 1"
                ).fetchone()
                if row is None:
                    if self._advance_level():
                        continue
                    break
                self._attempt(row)
        except KeyboardInterrupt:
            self.conn.execute("UPDATE items SET status = 'pending', attempts = MAX(0, attempts - 1) "
                              "WHERE status = 'running'")
            self._commit(force=True)
            self.log.info("[stop] interrupted; run the same command again to continue")
            self.write_reports(complete=False)
            raise
        except (OllamaUnavailable, CircuitOpen) as e:
            self._commit(force=True)
            self.stop_note = f"{e}. Fix that, then run the same command again."
            self.log.info(f"[stop] {self.stop_note}")
            self.write_reports(complete=False)
            raise
        self._commit(force=True)
        return self.write_reports(complete=True)

    def _reset_failed(self) -> None:
        """--retry-failed: failed items back to pending. Merge levels built on top of them are
        dropped (they lack those notes) and rebuilt; map answers are kept."""
        low = self.conn.execute("SELECT MIN(level) FROM items WHERE status = 'failed'").fetchone()[0]
        if low is None:
            return
        self.conn.execute("DELETE FROM items WHERE level > ?", (low,))
        self.conn.execute("DELETE FROM meta WHERE k IN ('final_text', 'final_level', 'final_done')")
        n = self.conn.execute("UPDATE items SET status = 'pending', attempts = 0, error = NULL "
                              "WHERE status = 'failed'").rowcount
        self.log.info(f"[retry-failed] {n} failed item(s) at level {low} back to pending")
        self._remove_level_files(above=low)

    def _remove_level_files(self, above: int) -> None:
        """Delete levels/level_N.md for N > ``above`` (left from an earlier, longer run)."""
        folder = self.job_dir / LEVELS_DIR
        if not folder.is_dir():
            return
        for path in folder.glob("level_*.md"):
            try:
                n = int(path.stem.split("_", 1)[1])
            except ValueError:
                continue
            if n > above:
                try:
                    path.unlink()
                except OSError:
                    pass

    def _choose_start_model(self) -> None:
        if not self.cfg.allow_fallback or self.model != DEFAULT_MODEL:
            return
        avail = resource_budget.available_ram()
        if avail > 0 and not resource_budget.fits(DEFAULT_MODEL, avail):
            self.model = FALLBACK_MODEL
            self.log.info(f"[ram] {avail / resource_budget.GB:.1f} GB free is not enough for "
                          f"{DEFAULT_MODEL}; using {FALLBACK_MODEL} (--allow-fallback)")

    def _wait_for_ram(self) -> None:
        if not self.ram_check():
            return
        started = self.clock()
        delay = self.cfg.ram_pause_s
        self.log.info("[ram] memory pressure: pausing before the next model call")
        while self.ram_check():
            if (self.cfg.allow_fallback and self.model == DEFAULT_MODEL
                    and self.clock() - started >= self.cfg.fallback_after_s):
                self.model = FALLBACK_MODEL
                self.log.info(f"[ram] pressure for {self.clock() - started:.0f} s: switching to "
                              f"{FALLBACK_MODEL} (--allow-fallback)")
                return
            self._commit(force=True)
            self.sleep(delay)
            delay = min(delay * 2, 120.0)
        self.log.info(f"[ram] pressure gone after {self.clock() - started:.0f} s; continuing")

    def _wait_until_up(self) -> None:
        started = self.clock()
        delay = 5.0
        self._commit(force=True)
        while not self.client.healthy():
            waited = self.clock() - started
            if waited >= self.cfg.down_max_wait_s:
                raise OllamaUnavailable(
                    f"Ollama on 127.0.0.1:{self.cfg.port} did not answer for {waited:.0f} s")
            self.log.info(f"[ollama] not answering on 127.0.0.1:{self.cfg.port}; "
                          f"retry in {delay:.0f} s")
            self.sleep(delay)
            delay = min(delay * 2, 60.0)

    def _attempt(self, row: sqlite3.Row) -> None:
        item_id = row["id"]
        try:
            messages = self._build_messages(row)
        except SourceChanged as e:
            self._finish(item_id, "failed", error=str(e))
            self.log.info(f"[fail] item {item_id}: {e}")
            return
        self._wait_for_ram()
        self.conn.execute("UPDATE items SET status = 'running', attempts = attempts + 1, "
                          "updated = ? WHERE id = ?", (time.time(), item_id))
        # Committed before the call so no write transaction stays open while the model works.
        self._commit(force=True)
        attempts = row["attempts"] + 1
        t0 = time.monotonic()
        try:
            self.calls += 1
            text, usage = self.client.chat(self.model, messages, self.cfg.num_ctx,
                                           self.cfg.answer_tokens, self.cfg.timeout_s)
            if not text.strip():
                raise CallError("empty answer")
        except OllamaDown:
            self.conn.execute("UPDATE items SET status = 'pending', attempts = attempts - 1 "
                              "WHERE id = ?", (item_id,))
            self._wait_until_up()
            self.sleep(1.0)              # refused yet "healthy": never spin on the port
            return
        except (CallTimeout, CallError) as e:
            seconds = time.monotonic() - t0
            healthy = self.client.healthy()
            self._count_failure(item_id, e, healthy)
            if attempts >= self.cfg.max_attempts:
                self._finish(item_id, "failed", error=str(e), seconds=seconds)
                self.log.info(f"[fail] {self._label(row)} after {attempts} attempt(s): {e}")
            else:
                self.conn.execute("UPDATE items SET status = 'pending', error = ? WHERE id = ?",
                                  (str(e), item_id))
                self._commit(force=True)
                wait = min(self.cfg.backoff_s * 2 ** (attempts - 1), self.cfg.backoff_max_s)
                self.log.info(f"[retry] {self._label(row)} attempt {attempts} failed ({e}); "
                              f"retry in {wait:.0f} s")
                self.sleep(wait)
            if not healthy:
                self._wait_until_up()
            return
        self._streak_calls = 0
        self._streak_items.clear()
        seconds = time.monotonic() - t0
        self._finish(item_id, "done", output=text.strip(), seconds=seconds, usage=usage)
        self.log.info(f"[done] {self._label(row)} in {seconds:.1f} s; {self.progress_line()}")

    def _count_failure(self, item_id: int, e: Exception, healthy: bool) -> None:
        """Circuit breaker. Only systemic failures count: Ollama unhealthy after the call, or a
        CallError marked systemic. A content failure (empty answer, a timeout while Ollama is
        healthy) proves Ollama works, so it resets the streak; that chunk just uses its
        attempts and is marked failed like any other."""
        if getattr(e, "model_missing", False):
            # HTTP 404: the model is not in Ollama. Every call would fail the same way, so stop
            # at once (even with --max-consecutive-failures 0), never mark a chunk failed, and
            # give this call's attempt back.
            self.conn.execute("UPDATE items SET status = 'pending', attempts = MAX(0, attempts - 1) "
                              "WHERE id = ?", (item_id,))
            self._commit(force=True)
            other = FALLBACK_MODEL if self.model != FALLBACK_MODEL else DEFAULT_MODEL
            raise CircuitOpen(
                f"model {self.model} is not in Ollama on 127.0.0.1:{self.cfg.port} ({e}). "
                f"Operator step: `ollama pull {self.model}` (only {DEFAULT_MODEL} or "
                f"{FALLBACK_MODEL} on this host; lca-ai:* tags are created locally, not pulled), "
                f"or run again with --model {other}") from e
        systemic = not healthy or getattr(e, "systemic", False)
        if not systemic:
            self._streak_calls = 0
            self._streak_items.clear()
            return
        self._streak_calls += 1
        self._streak_items.add(item_id)
        limit = self.cfg.max_consecutive_failures
        if (limit and self._streak_calls >= limit
                and len(self._streak_items) >= BREAKER_MIN_ITEMS):
            prev = set(json.loads(get_meta(self.conn, "breaker_items") or "[]"))
            if healthy and not getattr(e, "oom", False) and prev & self._streak_items:
                # The same parts failed again right after the last stop, and Ollama answers:
                # they are bad input, not a broken Ollama. Stop giving their attempts back, or
                # every re-run would stop on them forever.
                set_meta(self.conn, "breaker_items", "[]")
                self._commit(force=True)
                self.log.info(f"[breaker] parts {sorted(prev & self._streak_items)} failed again "
                              "after the last stop while Ollama answers: treating them as bad "
                              "input")
                self._streak_calls = 0
                self._streak_items.clear()
                return
            # Not the input's fault: give every item of this streak its attempts back.
            ids = sorted(self._streak_items)
            set_meta(self.conn, "breaker_items", json.dumps(ids))
            self.conn.execute(
                f"UPDATE items SET status = 'pending', attempts = 0 WHERE id IN "
                f"({','.join('?' * len(ids))})", ids)
            self._commit(force=True)
            kind = "Ollama stopped answering /api/version" if not healthy else type(e).__name__
            raise CircuitOpen(
                f"{self._streak_calls} model calls in a row over {len(ids)} parts failed in "
                f"Ollama or the model, not in the input (last: {kind}: {e}). Check `ollama list` "
                "and free memory; --max-consecutive-failures 0 turns this stop off"
                + (f". Ollama ran out of memory: run again with --model {FALLBACK_MODEL}, start a "
                   "new --job-dir with a smaller --num-ctx, or (operator) free RAM or raise "
                   "OLLAMA_MEM_LIMIT" if getattr(e, "oom", False) else "")) from e

    def _finish(self, item_id: int, status: str, *, output=None, error=None, seconds=None,
                usage=None) -> None:
        usage = usage or {}
        self.conn.execute(
            "UPDATE items SET status = ?, output = ?, error = ?, seconds = ?, model = ?, "
            "prompt_tokens = ?, completion_tokens = ?, updated = ? WHERE id = ?",
            (status, output, error, seconds, self.model, usage.get("prompt_tokens"),
             usage.get("completion_tokens"), time.time(), item_id))
        # Every finished item is committed at once: one WAL append (no fsync, see open_db) per
        # model call that took seconds to minutes, so a crash never costs a finished answer.
        self._commit(force=True)

    def _label(self, row) -> str:
        if row["level"] == 0:
            total = self._count(0)
            return f"map {row['seq'] + 1}/{total}"
        return f"merge L{row['level']} {row['seq'] + 1}/{self._count(row['level'])}"

    def _count(self, level: int, status: Optional[str] = None) -> int:
        if status:
            return self.conn.execute("SELECT COUNT(*) FROM items WHERE level = ? AND status = ?",
                                     (level, status)).fetchone()[0]
        return self.conn.execute("SELECT COUNT(*) FROM items WHERE level = ?",
                                 (level,)).fetchone()[0]

    def progress_line(self) -> str:
        s = status_dict(self.conn)
        eta = f"ETA {fmt_duration(s['eta_seconds'])}" if s["eta_seconds"] is not None else ""
        return f"{s['done_calls']}/{s['done_calls'] + s['remaining_calls_est']} calls {eta}".strip()

    # ---- prompts

    def _build_messages(self, row) -> list:
        if row["level"] == 0:
            f = self.conn.execute("SELECT * FROM files WHERE id = ?", (row["file_id"],)).fetchone()
            path = Path(f["path"])
            try:
                st = path.stat()
            except OSError as e:
                raise SourceChanged(f"{f['rel']} is gone: {e}") from e
            if st.st_size != f["size"] or st.st_mtime_ns != f["mtime_ns"]:
                raise SourceChanged(f"{f['rel']} changed after planning")
            with open(path, "rb") as fh:
                fh.seek(row["start"])
                text = fh.read(row["end"] - row["start"]).decode("utf-8", "replace")
            return map_messages(self.cfg.task, row["seq"] + 1, self._count(0), f["rel"],
                                row["line_lo"], row["line_hi"], text.rstrip("\n"))
        notes = [(r["seq"] + 1, r["output"]) for r in self.conn.execute(
            "SELECT seq, output FROM items WHERE level = ? AND seq BETWEEN ? AND ? "
            "AND status = 'done' ORDER BY seq", (row["level"] - 1, row["in_lo"], row["in_hi"]))
            if not _is_nothing(r["output"])]
        cap = self._note_cap()
        notes = [(i, _cut_to_tokens(t, cap)) for i, t in notes]
        final = self._count(row["level"]) == 1
        return reduce_messages(self.cfg.task, row["in_lo"] + 1, row["in_hi"] + 1, notes, final)

    def _reduce_budget(self) -> int:
        return self.cfg.num_ctx - self.cfg.answer_tokens - reduce_overhead(self.cfg.task)

    def _note_cap(self) -> int:
        """Largest note in a merge prompt: any two capped notes always fit one prompt, so every
        merge level holds at most half (rounded up) the notes of the level below."""
        return self._reduce_budget() // 2 - NOTE_OVERHEAD

    def _advance_level(self) -> bool:
        """Group the finished top level into the next one. False = stop (final, or blocked)."""
        if get_meta(self.conn, "final_done") == "1":
            return False
        top = self.conn.execute("SELECT MAX(level) FROM items").fetchone()[0]
        if top is None:
            self._set_final(None, "No readable input was found.")
            return False
        failed = self._count(top, "failed")
        if top > 0 and failed:
            # A failed merge would drop the notes of every chunk under it: never go on (or call
            # anything final) without it. The next run retries it.
            errors = [r[0] or "" for r in self.conn.execute(
                "SELECT error FROM items WHERE level = ? AND status = 'failed'", (top,))]
            self.stop_note = (f"{failed} merge(s) at level {top} failed; run the same command "
                              "again to retry them")
            if any("within" in err or "deadline" in err for err in errors):
                self.stop_note += (f" (they timed out: add --timeout {int(self.cfg.timeout_s * 2)} "
                                   "to the command)")
            self.log.info(f"[stop] {self.stop_note}")
            return False
        # Streamed from SQLite: only seq numbers stay in memory, never all the notes at once.
        budget = self._reduce_budget()
        cap = self._note_cap()
        groups: list[list] = []
        used = useful = 0
        first_text = None
        for r in self.conn.execute(
                "SELECT seq, output FROM items WHERE level = ? AND status = 'done' ORDER BY seq",
                (top,)):
            if _is_nothing(r["output"]):
                continue
            useful += 1
            if first_text is None:
                first_text = r["output"]
            t = min(estimate_tokens(r["output"]), cap) + NOTE_OVERHEAD     # <= budget // 2
            if groups and used + t <= budget:
                groups[-1].append(r["seq"])
                used += t
            else:
                groups.append([r["seq"]])
                used = t
        if not useful:
            if self._count(top, "done"):
                self._set_final(None, f"{NOTHING} (all parts answered so)")
            else:
                self.stop_note = ("every part failed, so there is no answer; fix the cause and run "
                                  "again with --retry-failed")
                self.log.info(f"[stop] {self.stop_note}")
            return False
        if useful == 1:
            self._set_final(top, first_text)
            return False
        if len(groups) >= useful:        # cannot happen with the cap above; never loop anyway
            flat = [seq for g in groups for seq in g]
            groups = [flat[i:i + 2] for i in range(0, len(flat), 2)]
        level = top + 1
        rows = []
        for seq, g in enumerate(groups):
            rows.append((level, seq, g[0], g[-1]))
        self.conn.executemany("INSERT INTO items (level, seq, in_lo, in_hi) VALUES (?, ?, ?, ?)",
                              rows)
        # a group of one needs no call: carry its notes up unchanged
        for seq, g in enumerate(groups):
            if len(g) == 1 and len(groups) > 1:
                out = self.conn.execute("SELECT output FROM items WHERE level = ? AND seq = ?",
                                        (top, g[0])).fetchone()[0]
                self.conn.execute("UPDATE items SET status = 'done', output = ?, seconds = 0, "
                                  "model = '(carried)' WHERE level = ? AND seq = ?",
                                  (out, level, seq))
        self._commit(force=True)
        self.log.info(f"[merge] level {level}: {useful} notes -> {len(groups)} group(s)")
        return True

    def _set_final(self, level: Optional[int], text: str) -> None:
        set_meta(self.conn, "final_text", text)
        set_meta(self.conn, "final_level", "" if level is None else level)
        set_meta(self.conn, "final_done", "1")
        self._commit(force=True)
        self.log.info("[final] answer ready")

    # ---- reports

    def write_reports(self, complete: bool) -> dict:
        report = status_dict(self.conn)
        report.update({
            "complete": complete and get_meta(self.conn, "final_done") == "1",
            "stop_note": self.stop_note,
            "job_dir": str(self.job_dir),
            "task": self.cfg.task,
            "inputs": self.cfg.inputs,
            "num_ctx": self.cfg.num_ctx,
            "answer_tokens": self.cfg.answer_tokens,
            "final_answer": get_meta(self.conn, "final_text"),
            "failures": [dict(r) for r in self.conn.execute(
                "SELECT i.level, i.seq, i.attempts, i.error, f.rel, i.line_lo, i.line_hi "
                "FROM items i LEFT JOIN files f ON f.id = i.file_id "
                "WHERE i.status = 'failed' ORDER BY i.level, i.seq")],
            "level_files": [],
        })
        if report["complete"]:
            self._remove_level_files(above=len(report["levels"]) - 1)
            for lvl in range(len(report["levels"])):
                name = f"{LEVELS_DIR}/level_{lvl}.md"
                atomic_write(self.job_dir / name, lambda f, lvl=lvl: self._write_level(f, lvl))
                report["level_files"].append(name)
        atomic_write(self.job_dir / REPORT_JSON,
                     lambda f: json.dump(report, f, ensure_ascii=False, indent=2))
        atomic_write(self.job_dir / REPORT_MD, lambda f: f.write(render_markdown(report)))
        return report

    def _write_level(self, f, level: int) -> None:
        f.write(f"# Level {level} outputs\n\n")
        for r in self.conn.execute(
                "SELECT i.seq, i.status, i.output, i.error, i.in_lo, i.in_hi, f.rel, i.line_lo, "
                "i.line_hi FROM items i LEFT JOIN files f ON f.id = i.file_id "
                "WHERE i.level = ? ORDER BY i.seq", (level,)):
            where = (f"{r['rel']} lines {r['line_lo']}-{r['line_hi']}" if level == 0
                     else f"notes {r['in_lo'] + 1}-{r['in_hi'] + 1} of level {level - 1}")
            f.write(f"## {r['seq'] + 1}. {where} ({r['status']})\n\n")
            f.write((r["output"] or f"_{r['error'] or 'no output'}_") + "\n\n")


class SourceChanged(Exception):
    """The input file changed or vanished after planning."""


# --------------------------------------------------------------------------- status


def status_dict(conn: sqlite3.Connection) -> dict:
    cfg_raw = get_meta(conn, "config")
    cfg = JobConfig(**json.loads(cfg_raw)) if cfg_raw else None
    levels = []
    for r in conn.execute(
            "SELECT level, COUNT(*) AS total, SUM(status = 'done') AS done, "
            "SUM(status = 'failed') AS failed, SUM(status = 'pending') AS pending, "
            "SUM(status = 'running') AS running FROM items GROUP BY level ORDER BY level"):
        levels.append({k: (r[k] or 0) for k in ("level", "total", "done", "failed", "pending",
                                                  "running")})
    timed = conn.execute(
        "SELECT AVG(seconds), COUNT(*), SUM(seconds), SUM(prompt_tokens), SUM(completion_tokens) "
        "FROM items WHERE seconds > 0").fetchone()
    recent = conn.execute(
        "SELECT AVG(seconds) FROM (SELECT seconds FROM items WHERE seconds > 0 AND status = 'done' "
        "ORDER BY updated DESC LIMIT 50)").fetchone()[0]
    done_calls = timed[1] or 0
    final_done = get_meta(conn, "final_done") == "1"
    remaining = 0
    if levels and not final_done:
        top = levels[-1]
        remaining = top["pending"] + top["running"]
        if cfg is not None:
            budget = cfg.num_ctx - cfg.answer_tokens - reduce_overhead(cfg.task)
            outputs = top["total"] - top["failed"]
            remaining += reduce_calls_estimate(outputs, cfg.answer_tokens, budget)
    eta = None
    if recent and remaining:
        eta = round(recent * remaining)
    elif final_done:
        eta = 0
    plan_raw = get_meta(conn, "plan")
    return {
        "plan": json.loads(plan_raw) if plan_raw else None,
        "levels": levels,
        "done_calls": done_calls,
        "remaining_calls_est": remaining,
        "avg_call_seconds": round(recent, 1) if recent else None,
        "model_seconds": round(timed[2] or 0, 1),
        "prompt_tokens": timed[3] or 0,
        "completion_tokens": timed[4] or 0,
        "eta_seconds": eta,
        "final_done": final_done,
    }


def render_markdown(report: dict) -> str:
    lines = ["# Long-run report", ""]
    lines.append(f"- Status: {'complete' if report['complete'] else 'not finished (re-run to continue)'}")
    if report.get("stop_note"):
        lines.append(f"- Stopped: {report['stop_note']}")
    lines.append(f"- Task: {report['task']}")
    lines.append("- Inputs: " + ", ".join(f"`{p}`" for p in report["inputs"]))
    plan_ = report.get("plan") or {}
    if plan_:
        lines.append(f"- Plan: {plan_['files']} files, {plan_['chunks']} chunks, "
                     f"~{plan_['est_tokens']:,} tokens (estimate); {plan_['skipped_files']} "
                     "files skipped (empty, binary or unreadable)")
    lines.append(f"- num_ctx {report['num_ctx']}, answer up to {report['answer_tokens']} tokens")
    lines.append(f"- Model calls: {report['done_calls']} timed, {report['model_seconds']:,} s "
                 f"of model time")
    for lv in report["levels"]:
        name = "map" if lv["level"] == 0 else f"merge level {lv['level']}"
        lines.append(f"  - {name}: {lv['done']}/{lv['total']} done, {lv['failed']} failed")
    lines += ["", "## Answer", "", report.get("final_answer") or "_not finished yet_", ""]
    if report["failures"]:
        lines += [f"## Failures ({len(report['failures'])})", ""]
        for fl in report["failures"][:200]:
            where = (f"{fl['rel']} lines {fl['line_lo']}-{fl['line_hi']}" if fl["level"] == 0
                     else f"merge level {fl['level']} group {fl['seq'] + 1}")
            lines.append(f"- {where}: {fl['error']} ({fl['attempts']} attempts)")
        if len(report["failures"]) > 200:
            lines.append(f"- … {len(report['failures']) - 200} more in report.json")
        lines.append("")
    if report["level_files"]:
        lines += ["## Per-level outputs", ""]
        lines += [f"- `{name}`" for name in report["level_files"]]
        lines.append("")
    return "\n".join(lines)


def read_status(job_dir) -> dict:
    job_dir = Path(job_dir).expanduser().resolve()
    db = job_dir / STATE_DB
    if not db.exists():
        raise ValueError(f"no job in {job_dir}")
    conn = open_db(db)
    try:
        s = status_dict(conn)
        cfg_raw = get_meta(conn, "config")
        s["config"] = json.loads(cfg_raw) if cfg_raw else None
        s["failures"] = [dict(r) for r in conn.execute(
            "SELECT i.level, i.seq, i.attempts, i.error, f.rel FROM items i "
            "LEFT JOIN files f ON f.id = i.file_id WHERE i.status = 'failed' "
            "ORDER BY i.level, i.seq LIMIT 20")]
    finally:
        conn.close()
    lock = JobLock(job_dir / LOCK_FILE)
    try:
        lock.acquire()
        s["runner_active"] = False
        lock.release()
    except JobBusy:
        s["runner_active"] = True
    return s

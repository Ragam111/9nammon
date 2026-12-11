"""F4 middleware for the gateway: bounded workers, a token bucket per key, a fair chat queue.

Every ``/api/*`` route of ``app_server`` runs the same small steps in order:

  L1 authenticate   the Access Key (``AccessGate.check``)                -> 401/403
  L2 rate limit     a token bucket per key, sized by tier (this module)  -> 429 rate_limited
  L3 quota          the Hybrid Dual-Window Quota (``org_store``; chat)   -> 429 quota_*

and chat then waits its turn in ``FairSlots``: one queue per key, served round robin, so one key
sending many requests at once cannot starve the others. ``BoundedWorkersMixIn`` (mixed into the
gateway's server class in ``app_server``) caps the threads the gateway runs at all; past the cap and
a short queue a caller gets an immediate 503 instead of a new thread, so a burst of connections
cannot grow memory past the container's 512 MB.

Standard library only. Nothing here binds a port or starts a thread on import.
"""

from __future__ import annotations

import json
import math
import queue
import socket
import threading
import time
from collections import deque

# tier -> (bucket size, tokens refilled per second). One token per /api/* request.
# Chat is also bounded by the model slot and the token quota; this stops a script hammering the node.
RATE_LIMITS = {"free": (20, 0.5), "paid": (60, 2.0), "max": (60, 2.0)}   # free 30/min, paid/max 120/min
MAX_BUCKETS = 10_000
DEFAULT_WORKERS = 32
CHAT_MAX_WAITING = 16       # requests queued for the model slot, all keys together
CHAT_PER_KEY_WAITING = 2    # queued requests per key; more is that key's problem (429)


def caller_id(ident: dict | None, client: str = "") -> str:
    """The name buckets and queues use: the key id, else the user, else the client address."""
    ident = ident or {}
    if ident.get("key_id"):
        return "key:" + str(ident["key_id"])
    if ident.get("username"):
        return "user:" + str(ident["username"])
    return "client:" + client


class TokenBuckets:
    """A token bucket per caller. ``take`` answers 0.0 when allowed, else seconds to wait."""

    def __init__(self, limits: dict | None = None, max_entries: int = MAX_BUCKETS, clock=time.monotonic):
        self.limits = dict(RATE_LIMITS if limits is None else limits)
        self.max_entries = max_entries
        self.clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[float, float]] = {}   # caller -> (tokens, last refill time)

    def _limit(self, tier: str | None) -> tuple[float, float]:
        return self.limits.get(tier or "free") or self.limits["free"]

    def take(self, who: str, tier: str | None, cost: float = 1.0) -> float:
        size, rate = self._limit(tier)
        now = self.clock()
        with self._lock:
            tokens, at = self._buckets.get(who, (size, now))
            tokens = min(size, tokens + (now - at) * rate)
            if tokens >= cost:
                self._buckets[who] = (tokens - cost, now)
                wait = 0.0
            else:
                self._buckets[who] = (tokens, now)
                wait = (cost - tokens) / rate if rate > 0 else math.inf
            if len(self._buckets) > self.max_entries:
                self._prune(now)
        return wait

    def _prune(self, now: float) -> None:
        """Drop buckets that have refilled (idle callers): they would start full anyway."""
        full_after = max(size / rate for size, rate in self.limits.values() if rate > 0)
        for who, (_, at) in list(self._buckets.items()):
            if now - at >= full_after:
                del self._buckets[who]
        while len(self._buckets) > self.max_entries:   # still too many: drop the oldest
            del self._buckets[min(self._buckets, key=lambda w: self._buckets[w][1])]

    def __len__(self) -> int:
        return len(self._buckets)


class FairSlots:
    """Model slots handed out round robin across callers, first come first served per caller.

    ``acquire`` answers "ok" (the caller holds a slot and must ``release`` it), "full" (too many
    waiting in total), "too_many" (this caller already has ``per_key_waiting`` queued) or "timeout".
    """

    def __init__(self, slots: int = 1, max_waiting: int = CHAT_MAX_WAITING,
                 per_key_waiting: int = CHAT_PER_KEY_WAITING):
        self.slots = max(1, int(slots))
        self.max_waiting = max_waiting
        self.per_key_waiting = per_key_waiting
        self._cond = threading.Condition()
        self._free = self.slots
        self._queues: dict[str, deque] = {}   # caller -> tickets, oldest first
        self._turns: deque[str] = deque()     # callers with someone waiting, next to serve first
        self._granted: set = set()
        self.waiting = 0

    @property
    def in_use(self) -> int:
        return self.slots - self._free

    def acquire(self, who: str, timeout: float) -> str:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._cond:
            if self._free > 0 and not self._turns:
                self._free -= 1
                return "ok"
            if self.waiting >= self.max_waiting:
                return "full"
            queue = self._queues.get(who)
            if (len(queue) if queue else 0) >= self.per_key_waiting:
                return "too_many"
            ticket = object()
            if queue is None:
                queue = self._queues[who] = deque()
                self._turns.append(who)
            queue.append(ticket)
            self.waiting += 1
            while ticket not in self._granted:
                left = deadline - time.monotonic()
                if left <= 0:
                    self._withdraw(who, ticket)
                    return "timeout"
                self._cond.wait(left)
            self._granted.discard(ticket)
            return "ok"

    def _withdraw(self, who: str, ticket) -> None:
        queue = self._queues.get(who)
        if queue is None or ticket not in queue:
            return
        queue.remove(ticket)
        self.waiting -= 1
        if not queue:
            del self._queues[who]
            self._turns.remove(who)

    def admits(self, who: str) -> bool:
        """Cheap early check, before any quota work: False when ``who`` already has its full share
        queued. ``acquire`` still decides; this only keeps a greedy caller from tying up workers."""
        with self._cond:
            queue_ = self._queues.get(who)
            return (len(queue_) if queue_ else 0) < self.per_key_waiting

    def release(self) -> None:
        with self._cond:
            if self._free >= self.slots:
                raise ValueError("FairSlots released more than acquired")
            self._free += 1
            while self._free > 0 and self._turns:
                who = self._turns.popleft()
                queue = self._queues[who]
                self._granted.add(queue.popleft())
                self.waiting -= 1
                self._free -= 1
                if queue:
                    self._turns.append(who)   # back of the line: everyone else waiting goes first
                else:
                    del self._queues[who]
            self._cond.notify_all()


def _busy_response() -> bytes:
    body = json.dumps({"error": "busy", "detail": "the gateway is at its connection limit"}).encode()
    head = ("HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nRetry-After: 2\r\nCache-Control: no-store\r\n"
            "Connection: close\r\n\r\n")
    return head.encode("ascii") + body


class BoundedWorkersMixIn:
    """A ``socketserver`` mix-in: a fixed pool of ``max_workers`` handler threads.

    Accepted connections wait in a queue of ``max_queued`` for a free worker, so a short burst is
    served instead of refused. When the queue is full the connection is answered 503 at once on the
    accept thread and closed: no new thread, no queue that grows without end. Workers start on
    first use and stop on ``server_close``.
    """

    request_queue_size = 64
    BUSY = _busy_response()

    def __init__(self, server_address, handler_class, max_workers: int = DEFAULT_WORKERS,
                 max_queued: int | None = None, bind_and_activate: bool = True):
        self.max_workers = max(1, int(max_workers))
        self.max_queued = self.max_workers * 2 if max_queued is None else max(0, int(max_queued))
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._pool: list[threading.Thread] = []
        self._count_lock = threading.Lock()
        self._idle = 0          # workers waiting for a job
        self._pending = 0       # jobs handed in, not yet taken by a worker
        self.active = 0
        self.peak = 0
        self.refused = 0
        super().__init__(server_address, handler_class, bind_and_activate)

    @property
    def queued(self) -> int:
        """Connections waiting with no worker free for them."""
        return max(0, self._pending - self._idle)

    def process_request(self, request, client_address):
        with self._count_lock:
            if self._pending >= self._idle and len(self._pool) < self.max_workers:
                worker = threading.Thread(target=self._work, name=f"lca-worker-{len(self._pool)}", daemon=True)
                self._pool.append(worker)
                self._idle += 1
                worker.start()
            refuse = self._pending - self._idle >= self.max_queued
            if not refuse:
                self._pending += 1
                self._jobs.put((request, client_address))
        if refuse:
            self._refuse(request)

    def _refuse(self, request) -> None:
        with self._count_lock:
            self.refused += 1
        try:
            request.settimeout(0.2)
            request.sendall(self.BUSY)
            request.shutdown(socket.SHUT_WR)
            request.recv(65536)   # take the request off the wire so closing does not reset the reply
        except OSError:
            pass
        self.shutdown_request(request)

    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            with self._count_lock:
                self._pending -= 1
                self._idle -= 1
                self.active += 1
                self.peak = max(self.peak, self.active)
            request, client_address = job
            try:
                self.finish_request(request, client_address)
            except Exception:  # noqa: BLE001 — same as socketserver: log it, keep the worker
                self.handle_error(request, client_address)
            finally:
                self.shutdown_request(request)
                with self._count_lock:
                    self.active -= 1
                    self._idle += 1

    def server_close(self):
        super().server_close()
        for _ in self._pool:
            self._jobs.put(None)

"""Long-run engine (app/longrun.py, scripts/lca_longrun.py) against a fake Ollama on 127.0.0.1:0."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app import longrun  # noqa: E402
from localserver import EXCLUSIVE_BIND, LocalHTTPServer  # noqa: E402

SCRIPT = ROOT / "scripts" / "lca_longrun.py"
PART = re.compile(r"Part (\d+) of (\d+)")


class FakeOllama:
    """Ollama-shaped server: GET /api/version, POST /api/chat (NDJSON stream).

    ``behave(messages, n)`` returns ("ok", text), ("hang", seconds), ("error", status) or
    ("stream_error", text): HTTP 200, then {"error": text} inside the NDJSON stream."""

    def __init__(self, behave=None, port=0):
        self.behave = behave or (lambda messages, n: ("ok", "- note"))
        self.lock = threading.Lock()
        self.requests: list = []      # every chat request body
        self.completed: list = []     # bodies whose full answer was written
        self.release = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                body = b'{"version":"fake"}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with outer.lock:
                    outer.requests.append(data)
                    n = len(outer.requests)
                kind, arg = outer.behave(data["messages"], n)
                if kind == "hang":
                    outer.release.wait(arg)
                    self.close_connection = True
                    return
                if kind == "error":
                    self.send_response(arg)
                    self.send_header("Content-Length", "2")
                    self.end_headers()
                    self.wfile.write(b"no")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                lines = [{"message": {"content": arg[:3]}, "done": False},
                         {"message": {"content": arg[3:]}, "done": False},
                         {"done": True, "prompt_eval_count": 100, "eval_count": 10}]
                if kind == "stream_error":
                    lines = [{"error": arg}]
                try:
                    for obj in lines:
                        raw = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
                        self.wfile.write(b"%x\r\n%s\r\n" % (len(raw), raw))
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                except OSError:
                    return
                with outer.lock:
                    outer.completed.append(data)

        self.server = LocalHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda request, address: None   # client hung up: expected
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


def local_listener():
    """A raw listening socket on 127.0.0.1, bound exclusively on Windows like LocalHTTPServer."""
    import socket as _socket
    srv = _socket.socket()
    if EXCLUSIVE_BIND:
        srv.setsockopt(_socket.SOL_SOCKET, _socket.SO_EXCLUSIVEADDRUSE, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    return srv


def read_request(conn) -> bytes:
    """Read one whole HTTP request (headers and Content-Length body). Returns what arrived if
    the client hangs up first, instead of looping forever on recv() == b""."""
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(65536)
        if not chunk:
            return data
        data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    length = next((int(line.split(b":", 1)[1]) for line in head.split(b"\r\n")
                   if line.lower().startswith(b"content-length:")), 0)
    while len(body) < length:
        chunk = conn.recv(65536)
        if not chunk:
            break
        body += chunk
    return head + b"\r\n\r\n" + body


def serve_once(srv, response: bytes) -> None:
    """Answer one request on ``srv`` with ``response``, in a thread. The whole request is read
    first: closing with unread bytes makes Windows send a reset, which the client rightly
    reports as a broken (systemic) connection. SHUT_WR then ends the reply cleanly."""
    import socket as _socket

    def serve():
        conn, _ = srv.accept()
        try:
            read_request(conn)
            conn.sendall(response)
            conn.shutdown(_socket.SHUT_WR)
        except OSError:
            pass
        finally:
            conn.close()

    threading.Thread(target=serve, daemon=True).start()


def stream_error_reply(text: str) -> bytes:
    return (b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\nConnection: close\r\n\r\n"
            + json.dumps({"error": text}).encode("utf-8") + b"\n")


def parts_of(bodies) -> list:
    out = []
    for b in bodies:
        m = PART.search(b["messages"][-1]["content"])
        if m:
            out.append(int(m.group(1)))
    return out


def echo_part(messages, n, pad=0):
    m = PART.search(messages[-1]["content"])
    if m:
        return "ok", f"- note for part {m.group(1)}" + " finding" * pad
    return "ok", f"- merged {n}" + " finding" * pad


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.sleeps: list = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def make_tree(root: Path, files: int = 6, lines: int = 120) -> None:
    (root / "pkg").mkdir(parents=True, exist_ok=True)
    for i in range(files):
        body = "".join(f"def f{i}_{j}(x):\n    return x + {j}  # line {j}\n" for j in range(lines))
        (root / "pkg" / f"mod_{i}.py").write_text(body, encoding="utf-8")
    (root / ".env").write_text("SECRET=nope\n", encoding="utf-8")
    (root / "blob.bin").write_bytes(b"\0\1\2" * 100)


class LongrunBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lca longrun "))
        self.src = self.tmp / "src"
        self.job = self.tmp / "job dir"
        self.fake = None

    def tearDown(self):
        if self.fake:
            self.fake.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def cfg(self, **kw):
        base = dict(inputs=[str(self.src)], task="find bugs", num_ctx=1024, backoff_s=1.0,
                    port=self.fake.port if self.fake else 1)
        base.update(kw)
        return longrun.JobConfig(**base)

    def runner(self, cfg=None, **kw):
        clock = kw.pop("clock", None) or FakeClock()
        kw.setdefault("ram_check", lambda: False)
        r = longrun.Runner(self.job, cfg if cfg is not None else self.cfg(), sleep=clock.sleep,
                           clock=clock.now, echo=False, **kw)
        self.addCleanup(r.close)
        return r


class TestPlanAndReduce(LongrunBase):
    def test_hierarchical_reduce_gives_one_final_answer(self):
        make_tree(self.src, files=8, lines=200)
        self.fake = FakeOllama(lambda m, n: echo_part(m, n, pad=80))   # ~200-token notes
        report = self.runner().run()
        self.assertTrue(report["complete"])
        levels = report["levels"]
        self.assertGreaterEqual(len(levels), 3, levels)       # map + at least two merge levels
        self.assertEqual(levels[-1]["total"], 1)
        self.assertTrue(report["final_answer"].startswith("- merged"))
        # each map chunk asked exactly once, secrets and binaries never sent
        parts = parts_of(self.fake.requests)
        self.assertEqual(sorted(parts), list(range(1, levels[0]["total"] + 1)))
        sent = "".join(b["messages"][-1]["content"] for b in self.fake.requests)
        self.assertNotIn("SECRET=nope", sent)
        for lv in range(len(levels)):
            self.assertTrue((self.job / "levels" / f"level_{lv}.md").exists())
        md = (self.job / "report.md").read_text(encoding="utf-8")
        self.assertIn("## Answer", md)
        data = json.loads((self.job / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(data["final_answer"], report["final_answer"])
        # every prompt fits num_ctx by the repo's own estimator
        for b in self.fake.requests:
            est = longrun._messages_tokens(b["messages"])
            self.assertLessEqual(est + b["options"]["num_predict"], 1024)
            self.assertEqual(b["options"]["num_ctx"], 1024)

    def test_chunks_cover_file_exactly_utf8_thai_and_windows_safe_names(self):
        self.src.mkdir(parents=True)
        thai_line = "ฟังก์ชันนี้คำนวณภาษีมูลค่าเพิ่ม " * 400          # one very long Thai line
        text = "".join(f"# บรรทัด {i}: สวัสดีชาวโลก\n" for i in range(300)) + thai_line + "\nจบ"
        f = self.src / "โมดูล ทดสอบ.py"
        f.write_text(text, encoding="utf-8")
        pieces = list(longrun.chunk_file(f, 300))
        self.assertGreater(len(pieces), 5)
        raw = f.read_bytes()
        joined = b"".join(raw[s:e] for s, e, *_ in pieces)
        self.assertEqual(joined, raw)
        for s, e, lo, hi, est in pieces:
            raw[s:e].decode("utf-8")                          # never splits a character
            self.assertLessEqual(est, 300)
            self.assertLessEqual(lo, hi)
        self.assertEqual(pieces[0][2], 1)
        self.assertEqual(pieces[-1][3], 302)

        self.fake = FakeOllama(lambda m, n: ("ok", "- พบปัญหา: ตัวแปร ภาษี"))
        report = self.runner().run()
        self.assertTrue(report["complete"])
        sent = [b["messages"][-1]["content"] for b in self.fake.requests if "Part " in
                b["messages"][-1]["content"]]
        self.assertTrue(all("�" not in s for s in sent))
        self.assertIn("src/โมดูล ทดสอบ.py", sent[0])
        md = (self.job / "report.md").read_text(encoding="utf-8")
        self.assertIn("พบปัญหา", md)

    def test_parts_with_nothing_relevant_are_left_out_of_merges(self):
        make_tree(self.src, files=4, lines=150)

        def behave(messages, n):
            m = PART.search(messages[-1]["content"])
            if m and int(m.group(1)) % 2:
                return "ok", longrun.NOTHING
            return echo_part(messages, n)

        self.fake = FakeOllama(behave)
        report = self.runner().run()
        self.assertTrue(report["complete"])
        merges = [b["messages"][-1]["content"] for b in self.fake.requests
                  if "Notes on parts" in b["messages"][-1]["content"]]
        self.assertTrue(merges)
        self.assertTrue(all(longrun.NOTHING not in m for m in merges))

    def test_dry_run_calls_no_model(self):
        make_tree(self.src)
        self.fake = FakeOllama(echo_part)
        out = subprocess.run(
            [sys.executable, str(SCRIPT), "run", "--input", str(self.src), "--task", "find bugs",
             "--num-ctx", "1024", "--dry-run", "--port", str(self.fake.port)],
            capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("chunks at num_ctx 1024", out.stdout)
        self.assertIn("no model was called", out.stdout)
        self.assertEqual(self.fake.requests, [])
        self.assertFalse(self.job.exists())

    def test_model_allowlist_and_localhost_only(self):
        self.src.mkdir()
        with self.assertRaises(ValueError):
            self.cfg(model="qwen2.5-coder:7b").validate()
        self.cfg(model="lca-ai:latest").validate()
        with self.assertRaises(ValueError):
            longrun.OllamaClient(host="0.0.0.0")

    def test_different_job_in_same_dir_is_refused(self):
        make_tree(self.src, files=1, lines=10)
        self.fake = FakeOllama(echo_part)
        r = self.runner()
        r.run()
        r.close()
        with self.assertRaises(ValueError):
            longrun.Runner(self.job, self.cfg(task="write docs"), echo=False)


class TestFailures(LongrunBase):
    def test_hang_times_out_retries_then_fails_and_job_finishes(self):
        make_tree(self.src, files=3, lines=60)
        (self.src / "pkg" / "mod_1.py").write_text("HANGME = 1\n", encoding="utf-8")

        def behave(messages, n):
            if "HANGME" in messages[-1]["content"]:
                return "hang", 30
            return echo_part(messages, n)

        self.fake = FakeOllama(behave)
        clock = FakeClock()
        t0 = time.monotonic()
        report = self.runner(self.cfg(timeout_s=0.5, max_attempts=2), clock=clock).run()
        self.assertLess(time.monotonic() - t0, 20)
        self.assertTrue(report["complete"])
        self.assertEqual(len(report["failures"]), 1)
        fail = report["failures"][0]
        self.assertEqual(fail["attempts"], 2)
        self.assertIn("within 0.5 s", fail["error"])
        self.assertEqual(fail["rel"], "src/pkg/mod_1.py")
        hang_calls = [b for b in self.fake.requests if "HANGME" in b["messages"][-1]["content"]]
        self.assertEqual(len(hang_calls), 2)
        self.assertIn(1.0, clock.sleeps)                      # backoff before the retry
        self.assertIn("Failures (1)", (self.job / "report.md").read_text(encoding="utf-8"))

    def test_ollama_down_waits_without_using_attempts(self):
        make_tree(self.src, files=1, lines=10)
        probe = FakeOllama()
        port = probe.port
        probe.stop()                                          # nothing listens on the port now
        clock = FakeClock()
        holder = {}

        def sleep(s):
            clock.sleep(s)
            if len(clock.sleeps) == 2 and "fake" not in holder:
                holder["fake"] = FakeOllama(echo_part, port=port)

        clock_sleep = sleep
        r = longrun.Runner(self.job, self.cfg(port=port, max_attempts=1), ram_check=lambda: False,
                           sleep=clock_sleep, clock=clock.now, echo=False)
        try:
            report = r.run()
        finally:
            r.close()
            if "fake" in holder:
                holder["fake"].stop()
        self.assertTrue(report["complete"])
        self.assertEqual(report["failures"], [])
        self.assertEqual(clock.sleeps[:2], [5.0, 10.0])

    def test_ollama_down_too_long_stops_resumable(self):
        make_tree(self.src, files=1, lines=10)
        probe = FakeOllama()
        port = probe.port
        probe.stop()
        r = self.runner(self.cfg(port=port, down_max_wait_s=30))
        with self.assertRaises(longrun.OllamaUnavailable):
            r.run()
        row = r.conn.execute("SELECT status, attempts FROM items WHERE level = 0").fetchone()
        self.assertEqual((row["status"], row["attempts"]), ("pending", 0))

    def test_ram_pressure_pauses_and_fallback_only_when_allowed(self):
        make_tree(self.src, files=1, lines=10)
        self.fake = FakeOllama(echo_part)
        checks = []

        def pressure_then_free():
            checks.append(len(self.fake.requests))
            return len(checks) <= 3

        clock = FakeClock()
        report = self.runner(clock=clock, ram_check=pressure_then_free).run()
        self.assertTrue(report["complete"])
        self.assertEqual(checks[:4], [0, 0, 0, 0])            # no call while under pressure
        self.assertEqual(clock.sleeps[:2], [15.0, 30.0])
        self.assertEqual({b["model"] for b in self.fake.requests}, {longrun.DEFAULT_MODEL})
        self.assertIn("[ram] memory pressure", (self.job / "longrun.log").read_text("utf-8"))

    def test_ram_pressure_switches_to_fallback_with_allow_fallback(self):
        make_tree(self.src, files=1, lines=10)
        self.fake = FakeOllama(echo_part)
        state = {"n": 0}

        def pressure_for_a_while():
            state["n"] += 1
            return state["n"] <= 20

        report = self.runner(self.cfg(allow_fallback=True, fallback_after_s=100),
                             ram_check=pressure_for_a_while).run()
        self.assertTrue(report["complete"])
        self.assertEqual(self.fake.requests[0]["model"], longrun.FALLBACK_MODEL)


class TestResume(LongrunBase):
    def test_interrupt_in_process_then_resume_never_redoes_a_chunk(self):
        make_tree(self.src, files=4, lines=150)
        self.fake = FakeOllama(echo_part)

        def interrupt_after_five():
            if len(self.fake.completed) >= 5:
                raise KeyboardInterrupt
            return False

        r = self.runner(ram_check=interrupt_after_five)
        with self.assertRaises(KeyboardInterrupt):
            r.run()
        r.close()
        first = parts_of(self.fake.completed)
        self.assertEqual(len(first), 5)
        self.assertFalse(json.loads((self.job / "report.json").read_text("utf-8"))["complete"])
        report = self.runner(cfg=None).run()                 # resume from the stored config
        self.assertTrue(report["complete"])
        parts = parts_of(self.fake.completed)
        self.assertEqual(len(parts), len(set(parts)), "a finished chunk was sent again")
        self.assertEqual(len(parts), report["levels"][0]["total"])

    def test_killed_process_resumes_where_it_stopped(self):
        make_tree(self.src, files=4, lines=150)
        hang_at = 4

        def behave(messages, n):
            if n == hang_at:
                return "hang", 60
            return echo_part(messages, n)

        self.fake = FakeOllama(behave)
        cmd = [sys.executable, str(SCRIPT), "run", "--input", str(self.src), "--task", "find bugs",
               "--num-ctx", "1024", "--job-dir", str(self.job), "--port", str(self.fake.port)]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 60
            while len(self.fake.requests) < hang_at and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(len(self.fake.requests), hang_at)
            proc.kill()                                       # crash: no cleanup runs
            proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
        self.fake.release.set()
        before = parts_of(self.fake.completed)
        self.assertEqual(before, [1, 2, 3])
        out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        parts = parts_of(self.fake.completed)
        self.assertEqual(len(parts), len(set(parts)), "a finished chunk was sent again")
        status = subprocess.run([sys.executable, str(SCRIPT), "status", "--job-dir", str(self.job),
                                 "--json"], capture_output=True, text=True, encoding="utf-8",
                                timeout=60)
        s = json.loads(status.stdout)
        self.assertTrue(s["final_done"])
        self.assertEqual(s["levels"][0]["done"], s["levels"][0]["total"])
        self.assertEqual(len(parts), s["levels"][0]["total"])
        log = (self.job / "longrun.log").read_text("utf-8")
        for part in range(1, s["levels"][0]["total"] + 1):
            self.assertEqual(log.count(f"[done] map {part}/"), 1, log)


class FastFake:
    """In-process model for the memory test (no HTTP: 200 MB through a socket is just slow)."""

    def __init__(self):
        self.calls = 0

    def healthy(self):
        return True

    def chat(self, model, messages, num_ctx, num_predict, timeout_s):
        self.calls += 1
        return f"- note {self.calls}", {"prompt_tokens": 1, "completion_tokens": 1}


MEMORY_CHILD = r"""
import json, resource, sys, time
sys.path.insert(0, sys.argv[1])
from app import longrun
sys.path.insert(0, sys.argv[2])
from test_longrun import FastFake
cfg = longrun.JobConfig(inputs=[sys.argv[3]], task="summarize", num_ctx=32768, port=1)
r = longrun.Runner(sys.argv[4], cfg, client=FastFake(), ram_check=lambda: False, echo=False)
t = time.monotonic()
rep = r.run()
r.close()
# VmHWM is the peak RSS of this process image. ru_maxrss can carry the parent's peak across
# fork+exec on Linux, so it grew with the size of the test runner.
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
try:
    with open("/proc/self/status") as f:
        peak = next(int(x.split()[1]) for x in f if x.startswith("VmHWM:"))
except (OSError, StopIteration):
    pass
print(json.dumps({"rss_kb": peak,
                  "chunks": rep["levels"][0]["total"], "complete": rep["complete"],
                  "seconds": round(time.monotonic() - t, 1)}))
"""


class TestMemory(LongrunBase):
    @unittest.skipIf(os.name == "nt", "ru_maxrss is POSIX only")
    def test_large_input_keeps_peak_memory_bounded(self):
        mb = int(os.environ.get("LCA_LONGRUN_TEST_MB", "200"))
        self.src.mkdir(parents=True)
        line = b"x = compute(alpha, beta, gamma)  # " + b"z" * 44 + b"\n"   # 80 bytes
        block = line * 13107                                   # ~1 MiB
        with open(self.src / "big_corpus.txt", "wb") as f:
            for _ in range(mb):
                f.write(block)
        out = subprocess.run([sys.executable, "-c", MEMORY_CHILD, str(ROOT), str(ROOT / "tests"),
                              str(self.src), str(self.job)],
                             capture_output=True, text=True, timeout=900)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        info = json.loads(out.stdout.strip().splitlines()[-1])
        print(f"\n[longrun memory] {mb} MiB input: {info}", file=sys.stderr)
        self.assertTrue(info["complete"])
        self.assertGreater(info["chunks"], mb * 5)
        rss_mb = info["rss_kb"] / 1024 if sys.platform != "darwin" else info["rss_kb"] / 1048576
        self.assertLess(rss_mb, 120, f"peak RSS {rss_mb:.0f} MB for a {mb} MiB input")


class ScriptedClient:
    """In-process model: ``answer(messages)`` returns text or raises a longrun exception."""

    def __init__(self, answer, healthy=True):
        self.answer = answer
        self.is_healthy = healthy
        self.calls: list = []

    def healthy(self):
        return self.is_healthy

    def chat(self, model, messages, num_ctx, num_predict, timeout_s):
        self.calls.append(messages)
        return self.answer(messages), {}


class TestReviewFixes(LongrunBase):
    """Regressions from the PR #308 review (B1-B3, N1, N2, N5)."""

    def small_tree(self, files):
        self.src.mkdir(parents=True)
        for i in range(files):
            (self.src / f"f{i}.py").write_text("x = 1\n" * 50, encoding="utf-8")

    def test_b1_merge_levels_always_shrink_with_long_notes(self):
        self.small_tree(4)
        note = "ก" * 3500                                      # ~1750 estimated tokens
        client = ScriptedClient(lambda m: note)
        runner = self.runner(self.cfg(num_ctx=4096), client=client)
        original = runner._advance_level
        count = {"n": 0}

        def guarded():
            count["n"] += 1
            if count["n"] > 20:
                raise AssertionError("merge levels do not converge")
            return original()

        runner._advance_level = guarded
        report = runner.run()
        self.assertTrue(report["complete"])
        sizes = [lv["total"] for lv in report["levels"]]
        self.assertEqual(sizes[-1], 1)
        for a, b in zip(sizes, sizes[1:]):
            self.assertLess(b, a, sizes)
        for messages in client.calls:
            est = longrun._messages_tokens(messages)
            self.assertLessEqual(est + runner.cfg.answer_tokens, 4096)

    def test_b2_deadline_is_hard_even_when_bytes_trickle(self):
        import socket as _socket
        srv = _socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        self.addCleanup(srv.close)
        stop = threading.Event()
        self.addCleanup(stop.set)

        def serve():
            conn, _ = srv.accept()
            conn.recv(65536)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\n\r\n")
            for b in b'{"message":{"content":"' + b"x" * 1000:
                if stop.is_set():
                    break
                try:
                    conn.sendall(bytes([b]))
                except OSError:
                    break
                time.sleep(0.2)
            conn.close()

        threading.Thread(target=serve, daemon=True).start()
        client = longrun.OllamaClient(srv.getsockname()[1])
        result = {}

        def call():
            try:
                client.chat(longrun.DEFAULT_MODEL, [{"role": "user", "content": "hi"}], 2048, 64, 1.0)
            except Exception as e:  # noqa: BLE001
                result["error"] = e

        t = threading.Thread(target=call, daemon=True)
        t0 = time.monotonic()
        t.start()
        t.join(6)
        self.assertFalse(t.is_alive(), "chat() ran past its deadline")
        self.assertIsInstance(result.get("error"), longrun.CallTimeout)
        self.assertLess(time.monotonic() - t0, 3)

    def test_b3_failed_final_merge_is_not_final_and_retries_next_run(self):
        self.small_tree(3)
        state = {"fail": True}

        def answer(messages):
            if "Write the final answer" in messages[-1]["content"] and state["fail"]:
                raise longrun.CallTimeout("final merge timed out")
            return "- real finding in f.py line 1"

        r = self.runner(self.cfg(num_ctx=4096), client=ScriptedClient(answer))
        report = r.run()
        r.close()
        self.assertFalse(report["complete"])
        self.assertIsNone(report["final_answer"])
        state["fail"] = False
        report = self.runner(self.cfg(num_ctx=4096), client=ScriptedClient(answer)).run()
        self.assertTrue(report["complete"])
        self.assertEqual(report["final_answer"], "- real finding in f.py line 1")
        self.assertEqual(report["failures"], [])

    def test_b3_all_map_failures_are_not_final(self):
        self.small_tree(2)

        def answer(messages):
            raise longrun.CallError("HTTP 500")

        r = self.runner(self.cfg(max_attempts=1), client=ScriptedClient(answer))
        report = r.run()
        self.assertFalse(report["complete"])
        self.assertIsNone(longrun.get_meta(r.conn, "final_done"))

    def test_n1_circuit_breaker_stops_resumable_and_loses_no_chunk(self):
        self.small_tree(4)

        def answer(messages):
            raise longrun.CallError("HTTP 404: model not found", systemic=True)

        client = ScriptedClient(answer)
        r = self.runner(client=client)
        with self.assertRaises(longrun.CircuitOpen) as caught:
            r.run()
        # 3 attempts on part 1, 3 on part 2, then the first call on part 3 (3 distinct parts)
        self.assertEqual(len(client.calls), 7)
        self.assertIn("HTTP 404", str(caught.exception))
        self.assertIn("--max-consecutive-failures 0", str(caught.exception))
        rows = r.conn.execute("SELECT status, attempts FROM items").fetchall()
        self.assertTrue(all(row["status"] == "pending" and row["attempts"] == 0 for row in rows))

    def test_r1_content_failures_never_trip_the_breaker(self):
        """poison.py: one input always gets an empty answer while Ollama is healthy."""
        self.src.mkdir(parents=True)
        (self.src / "a_weird.txt").write_text(("z" * 200 + "\n") * 120, encoding="utf-8")
        for n in "bcde":
            (self.src / f"{n}.py").write_text("x = 1\n" * 20, encoding="utf-8")

        def answer(messages):
            if "a_weird.txt" in messages[-1]["content"]:
                raise longrun.CallError("empty answer")
            return "- finding"

        report = self.runner(self.cfg(num_ctx=4096), client=ScriptedClient(answer)).run()
        self.assertTrue(report["complete"])
        self.assertEqual(report["final_answer"], "- finding")
        weird = [f for f in report["failures"] if f["rel"] == "src/a_weird.txt"]
        self.assertEqual(len(weird), len(report["failures"]))
        self.assertGreaterEqual(len(weird), 2)
        self.assertTrue(all(f["attempts"] == 3 for f in weird))
        self.assertEqual(report["levels"][0]["done"], 4)

    def test_r1_timeouts_count_only_when_ollama_is_unhealthy(self):
        self.small_tree(4)

        def answer(messages):
            raise longrun.CallTimeout("no complete answer within 1 s")

        healthy = ScriptedClient(answer)
        report = self.runner(self.cfg(max_attempts=1), client=healthy).run()
        self.assertEqual(len(report["failures"]), 4)          # all used their attempts, no stop

    def test_retry_failed_removes_stale_level_files(self):
        self.small_tree(3)
        (self.job / "levels").mkdir(parents=True)
        (self.job / "levels" / "level_5.md").write_text("old", encoding="utf-8")
        report = self.runner(client=ScriptedClient(lambda m: "- finding")).run()
        self.assertTrue(report["complete"])
        self.assertFalse((self.job / "levels" / "level_5.md").exists())
        self.assertTrue((self.job / "levels" / "level_0.md").exists())

    def test_n1_retry_failed_resets_failed_items(self):
        self.small_tree(3)
        state = {"bad": True}

        def answer(messages):
            if state["bad"] and "f1.py" in messages[-1]["content"]:
                raise longrun.CallError("HTTP 500")
            return "- finding"

        r = self.runner(self.cfg(max_attempts=1), client=ScriptedClient(answer))
        report = r.run()
        r.close()
        self.assertEqual(len(report["failures"]), 1)
        state["bad"] = False
        r = longrun.Runner(self.job, None, client=ScriptedClient(answer), ram_check=lambda: False,
                           sleep=lambda s: None, echo=False, retry_failed=True)
        self.addCleanup(r.close)
        report = r.run()
        self.assertTrue(report["complete"])
        self.assertEqual(report["failures"], [])
        self.assertEqual(report["levels"][0]["done"], 3)

    def test_n2_resume_gives_back_the_attempt_of_an_interrupted_item(self):
        self.small_tree(1)
        r = self.runner(self.cfg(), client=ScriptedClient(lambda m: "- x"))
        longrun.plan(r.conn, r.cfg)
        r.conn.execute("UPDATE items SET status = 'running', attempts = 1")
        r.conn.commit()
        r.run()
        row = r.conn.execute("SELECT attempts FROM items WHERE level = 0").fetchone()
        self.assertEqual(row["attempts"], 1)

    def test_n5_refused_but_healthy_does_not_spin(self):
        self.small_tree(1)
        state = {"n": 0}

        def answer(messages):
            state["n"] += 1
            if state["n"] <= 2:
                raise longrun.OllamaDown("refused")
            return "- x"

        clock = FakeClock()
        self.runner(clock=clock, client=ScriptedClient(answer)).run()
        self.assertGreaterEqual(clock.sleeps.count(1.0), 2)


class TestFollowup(LongrunBase):
    """Follow-ups to PR #308: breaker stop/resume loop, settings on a bare resume."""

    def tree(self, files=10):
        self.src.mkdir(parents=True)
        for i in range(files):
            (self.src / f"f{i:02d}.py").write_text("x = 1\n" * 20, encoding="utf-8")

    def run_once(self, client):
        r = longrun.Runner(self.job, self.cfg(num_ctx=4096), client=client,
                           ram_check=lambda: False, sleep=lambda s: None, echo=False)
        try:
            return r.run()
        finally:
            r.close()

    def test_adjacent_crashing_chunks_stop_once_then_are_marked_failed(self):
        self.tree()

        def answer(messages):
            if any(f"f0{i}.py" in messages[-1]["content"] for i in range(3)):
                raise longrun.CallError("Ollama error: llama runner process has terminated",
                                        systemic=True)
            return "- note"

        with self.assertRaises(longrun.CircuitOpen):
            self.run_once(ScriptedClient(answer))      # looks systemic the first time
        report = self.run_once(ScriptedClient(answer))  # same parts again: bad input
        self.assertTrue(report["complete"])
        self.assertEqual(sorted(f["rel"] for f in report["failures"]),
                         ["src/f00.py", "src/f01.py", "src/f02.py"])
        self.assertEqual(report["levels"][0]["done"], 7)

    def test_missing_model_keeps_stopping_and_loses_no_chunk(self):
        self.tree()

        def answer(messages):
            raise longrun.CallError("HTTP 404: model not found", model_missing=True)

        for _ in range(2):
            with self.assertRaises(longrun.CircuitOpen):
                self.run_once(ScriptedClient(answer))
        conn = longrun.open_db(self.job / longrun.STATE_DB)
        self.addCleanup(conn.close)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM items WHERE status = 'failed'")
                         .fetchone()[0], 0)

    def test_in_stream_error_is_not_systemic_by_itself(self):
        srv = local_listener()
        self.addCleanup(srv.close)
        serve_once(srv, stream_error_reply("llama runner process has terminated"))
        client = longrun.OllamaClient(srv.getsockname()[1])
        with self.assertRaises(longrun.CallError) as caught:
            client.chat(longrun.DEFAULT_MODEL, [{"role": "user", "content": "hi"}], 2048, 64, 5)
        self.assertFalse(caught.exception.systemic)

        self.fake = FakeOllama(lambda m, n: ("error", 404))
        with self.assertRaises(longrun.CallError) as caught:
            longrun.OllamaClient(self.fake.port).chat(
                longrun.DEFAULT_MODEL, [{"role": "user", "content": "hi"}], 2048, 64, 5)
        self.assertTrue(caught.exception.model_missing)
        self.assertTrue(caught.exception.systemic)

    def test_bare_resume_applies_settings_given_on_the_command_line(self):
        make_tree(self.src, files=2, lines=10)
        self.fake = FakeOllama(echo_part)

        def cli(*args):
            return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True,
                                  text=True, encoding="utf-8", timeout=120)

        base = ["run", "--job-dir", str(self.job), "--port", str(self.fake.port)]
        out = cli(*base, "--input", str(self.src), "--task", "find bugs", "--num-ctx", "1024")
        self.assertEqual(out.returncode, 0, out.stderr)
        out = cli(*base, "--timeout", "5", "--max-attempts", "7", "--ram-threshold", "90",
                  "--max-down-wait", "60", "--max-consecutive-failures", "0")
        self.assertEqual(out.returncode, 0, out.stderr)
        out = cli(*base)                                   # nothing given: keep what is stored
        self.assertEqual(out.returncode, 0, out.stderr)
        status = cli("status", "--job-dir", str(self.job), "--json")
        cfg = json.loads(status.stdout)["config"]
        self.assertEqual((cfg["timeout_s"], cfg["max_attempts"], cfg["ram_threshold"],
                          cfg["down_max_wait_s"], cfg["max_consecutive_failures"]),
                         (5.0, 7, 90.0, 60.0, 0))
        with self.assertRaises(ValueError):
            longrun.Runner(self.job, None, overrides={"num_ctx": 2048}, echo=False)


class TestFollowup2(LongrunBase):
    """Follow-ups to PR #311: missing model on small jobs, --port range, in-stream OOM."""

    def tree(self, files=3):
        self.src.mkdir(parents=True)
        for i in range(files):
            (self.src / f"f{i:02d}.py").write_text("x = 1\n" * 20, encoding="utf-8")

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True,
                              text=True, encoding="utf-8", timeout=120)

    def stored_config(self):
        conn = longrun.open_db(self.job / longrun.STATE_DB)
        try:
            raw = longrun.get_meta(conn, "config")
        finally:
            conn.close()
        return json.loads(raw) if raw else None

    def run_job(self, client, **cfg):
        r = longrun.Runner(self.job, self.cfg(**cfg), client=client, ram_check=lambda: False,
                           sleep=lambda s: None, echo=False)
        try:
            with self.assertRaises(longrun.CircuitOpen) as caught:
                r.run()
            rows = [tuple(x) for x in r.conn.execute("SELECT status, attempts FROM items")]
        finally:
            r.close()
        return str(caught.exception), rows

    def test_missing_model_stops_on_the_first_call_even_on_a_tiny_job(self):
        def answer(messages):
            raise longrun.CallError("HTTP 404: model not found", model_missing=True)

        for limit in (longrun.MAX_CONSECUTIVE_FAILURES, 0):
            with self.subTest(max_consecutive_failures=limit):
                shutil.rmtree(self.src, ignore_errors=True)
                shutil.rmtree(self.job, ignore_errors=True)
                self.tree(3)
                client = ScriptedClient(answer)
                msg, rows = self.run_job(client, max_attempts=1, max_consecutive_failures=limit)
                self.assertEqual(len(client.calls), 1)
                self.assertEqual(rows, [("pending", 0)] * 3)
                self.assertIn(f"model {longrun.DEFAULT_MODEL}", msg)
                self.assertIn(f"ollama pull {longrun.DEFAULT_MODEL}", msg)
                self.assertIn(f"--model {longrun.FALLBACK_MODEL}", msg)

    def test_missing_model_cli_exit_3_on_a_three_chunk_job_with_one_attempt(self):
        self.tree(3)
        self.fake = FakeOllama(lambda m, n: ("error", 404))
        out = self.cli("run", "--input", str(self.src), "--task", "find bugs", "--num-ctx", "1024",
                       "--job-dir", str(self.job), "--port", str(self.fake.port),
                       "--max-attempts", "1")
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertIn(f"ollama pull {longrun.DEFAULT_MODEL}", out.stderr)
        self.assertEqual(len(self.fake.requests), 1)
        status = json.loads(self.cli("status", "--job-dir", str(self.job), "--json").stdout)
        self.assertEqual(status["levels"][0]["failed"], 0)
        self.assertEqual(status["levels"][0]["pending"], 3)

    def test_port_out_of_range_is_refused(self):
        self.tree(1)
        for port in (0, -1, 65536):
            with self.subTest(port=port), self.assertRaises(ValueError):
                self.cfg(port=port).validate()
        self.cfg(port=65535).validate()
        self.cfg(port=1).validate()

    def test_port_out_of_range_cli_new_job_exit_2_and_not_saved(self):
        self.tree(1)
        for port in ("0", "65536"):
            with self.subTest(port=port):
                out = self.cli("run", "--input", str(self.src), "--task", "find bugs",
                               "--num-ctx", "1024", "--job-dir", str(self.job), "--port", port)
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertIn("--port must be", out.stderr)
                if (self.job / longrun.STATE_DB).exists():
                    self.assertIsNone(self.stored_config())

    def test_port_out_of_range_cli_bare_resume_exit_2_and_not_saved(self):
        self.tree(2)
        self.fake = FakeOllama(echo_part)
        base = ["run", "--job-dir", str(self.job)]
        out = self.cli(*base, "--port", str(self.fake.port), "--input", str(self.src),
                       "--task", "find bugs", "--num-ctx", "1024")
        self.assertEqual(out.returncode, 0, out.stderr)
        for port in ("0", "70000"):
            with self.subTest(port=port):
                out = self.cli(*base, "--port", port)
                self.assertEqual(out.returncode, 2, out.stderr)
                self.assertIn("--port must be", out.stderr)
                self.assertEqual(self.stored_config()["port"], self.fake.port)

    def test_in_stream_oom_error_is_systemic(self):
        for text in ("CUDA error: out of memory", "ggml: failed to allocate buffer",
                     "model requires more system memory (5.0 GiB) than is available (3.0 GiB)",
                     "Insufficient Memory", "not enough memory", "Cannot allocate memory"):
            with self.subTest(text=text):
                srv = local_listener()
                self.addCleanup(srv.close)
                serve_once(srv, stream_error_reply(text))
                with self.assertRaises(longrun.CallError) as caught:
                    longrun.OllamaClient(srv.getsockname()[1]).chat(
                        longrun.DEFAULT_MODEL, [{"role": "user", "content": "hi"}], 2048, 64, 5)
                self.assertTrue(caught.exception.oom)
                self.assertTrue(caught.exception.systemic)
        self.assertFalse(longrun.is_oom("llama runner process has terminated"))
        self.assertFalse(longrun.is_oom("unexpected EOF"))

    def test_host_that_keeps_running_out_of_memory_stops_resumably_every_time(self):
        self.tree(4)

        def answer(messages):
            raise longrun.CallError("Ollama error: CUDA error: out of memory", oom=True)

        for _ in range(2):          # the same parts again after a stop: still not bad input
            msg, rows = self.run_job(ScriptedClient(answer, healthy=True), max_attempts=1,
                                     max_consecutive_failures=3)
            self.assertNotIn("failed", [status for status, _ in rows])
            self.assertIn(f"--model {longrun.FALLBACK_MODEL}", msg)
            self.assertIn("--num-ctx", msg)
            self.assertIn("OLLAMA_MEM_LIMIT", msg)

    def test_in_stream_oom_cli_exit_3_instead_of_failing_every_part(self):
        self.tree(3)
        self.fake = FakeOllama(lambda m, n: ("stream_error", "CUDA error: out of memory"))
        out = self.cli("run", "--input", str(self.src), "--task", "find bugs", "--num-ctx", "1024",
                       "--job-dir", str(self.job), "--port", str(self.fake.port),
                       "--max-attempts", "1", "--max-consecutive-failures", "3")
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertIn("OLLAMA_MEM_LIMIT", out.stderr)
        status = json.loads(self.cli("status", "--job-dir", str(self.job), "--json").stdout)
        self.assertEqual(status["levels"][0]["failed"], 0)

    def test_other_in_stream_errors_still_fail_the_part(self):
        self.tree(3)
        self.fake = FakeOllama(lambda m, n: ("stream_error", "llama runner process has terminated"))
        out = self.cli("run", "--input", str(self.src), "--task", "find bugs", "--num-ctx", "1024",
                       "--job-dir", str(self.job), "--port", str(self.fake.port),
                       "--max-attempts", "1", "--max-consecutive-failures", "3")
        self.assertEqual(out.returncode, 4, out.stderr)

    def test_read_request_returns_when_the_client_hangs_up(self):
        import socket as _socket
        for sent in (b"POST /api/chat HTTP/1.1\r\nHost: x\r\n",
                     b"POST /api/chat HTTP/1.1\r\nContent-Length: 100\r\n\r\nabc"):
            with self.subTest(sent=sent):
                srv = local_listener()
                self.addCleanup(srv.close)
                result = {}

                def serve():
                    conn, _ = srv.accept()
                    try:
                        result["data"] = read_request(conn)
                    finally:
                        conn.close()

                t = threading.Thread(target=serve, daemon=True)
                t.start()
                c = _socket.create_connection(srv.getsockname(), timeout=5)
                c.sendall(sent)
                c.close()
                t.join(5)
                self.assertFalse(t.is_alive(), "read_request looped after the client hung up")
                self.assertTrue(result["data"].startswith(b"POST"))


class TestExitCodes(LongrunBase):
    def cli(self, *extra):
        cmd = [sys.executable, str(SCRIPT), "run", "--input", str(self.src), "--task", "find bugs",
               "--num-ctx", "1024", "--job-dir", str(self.job), "--port", str(self.fake.port),
               *extra]
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=120)

    def test_exit_3_when_the_model_is_missing(self):
        make_tree(self.src, files=4, lines=10)
        self.fake = FakeOllama(lambda m, n: ("error", 404))
        out = self.cli("--max-attempts", "1", "--max-consecutive-failures", "3")
        self.assertEqual(out.returncode, 3, out.stderr)
        self.assertIn("HTTP 404", out.stderr)
        self.assertEqual(len(self.fake.requests), 1)    # a 404 stops on the first call

    def test_exit_4_when_the_final_merge_times_out_and_note_suggests_timeout(self):
        make_tree(self.src, files=4, lines=150)

        def behave(messages, n):
            if "Write the final answer" in messages[-1]["content"]:
                return "hang", 10
            return echo_part(messages, n)

        self.fake = FakeOllama(behave)
        out = self.cli("--max-attempts", "1", "--timeout", "1")
        self.assertEqual(out.returncode, 4, out.stderr)
        self.assertIn("--timeout 2", out.stderr)
        data = json.loads((self.job / "report.json").read_text("utf-8"))
        self.assertFalse(data["complete"])
        self.assertIsNone(data["final_answer"])


if __name__ == "__main__":
    unittest.main()

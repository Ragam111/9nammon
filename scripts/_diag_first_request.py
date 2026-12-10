"""Temporary diagnostic: where does the first request to a fresh test server spend its time on Windows?"""
import http.client, json, statistics, sys, tempfile, threading, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
from localserver import LocalHTTPServer
import server
from app import stats_store

def pct(xs):
    xs = sorted(xs); n = len(xs)
    return f"n={n} med={statistics.median(xs)*1000:.1f}ms p95={xs[int(n*.95)-1]*1000:.1f}ms max={xs[-1]*1000:.1f}ms"

N = int(sys.argv[1]) if len(sys.argv) > 1 else 150
first, second = [], []
for _ in range(N):
    with tempfile.TemporaryDirectory() as d:
        t = time.perf_counter(); stats_store.record(Path(d), "/x", 200); first.append(time.perf_counter() - t)
        t = time.perf_counter(); stats_store.record(Path(d), "/x", 200); second.append(time.perf_counter() - t)
print("record() fresh dir, 1st:", pct(first), flush=True)
print("record() fresh dir, 2nd:", pct(second), flush=True)

orig = stats_store.record
rec = []
def timed(*a, **k):
    t = time.perf_counter(); orig(*a, **k); rec.append(time.perf_counter() - t)
stats_store.record = timed
req = []
slow = 0
for _ in range(N):
    tmp = tempfile.TemporaryDirectory()
    h = server.make_handler(Path(tmp.name), None)
    httpd = LocalHTTPServer(("127.0.0.1", 0), h)
    th = threading.Thread(target=httpd.serve_forever, daemon=True); th.start()
    t = time.perf_counter()
    c = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=30)
    c.request("GET", "/api/version"); r = c.getresponse(); r.read(); c.close()
    dt = time.perf_counter() - t; req.append(dt)
    if dt > 1: slow += 1; print(f"slow first request {dt:.2f}s, record {rec[-1]:.2f}s", flush=True)
    httpd.shutdown(); httpd.server_close()
    try: tmp.cleanup()
    except Exception as e: print("cleanup:", e)
print("first GET /api/version:", pct(req), "slow>1s:", slow, flush=True)
print("record() inside it:", pct(rec), flush=True)

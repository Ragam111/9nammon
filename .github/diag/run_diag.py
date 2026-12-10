"""TEMPORARY diagnostic runner (removed before merge): runs the unittest suite and, when a
test's http.client request times out, dumps every live thread's stack plus timing."""
import faulthandler, http.client, sys, threading, time, traceback, unittest

_orig = http.client.HTTPConnection.getresponse

def getresponse(self, *a, **kw):
    t0 = time.perf_counter()
    try:
        return _orig(self, *a, **kw)
    except TimeoutError:
        dt = time.perf_counter() - t0
        out = [f"\n##### DIAG timeout after {dt:.2f}s on {self.host}:{self.port} #####"]
        names = {t.ident: t.name for t in threading.enumerate()}
        for ident, frame in sys._current_frames().items():
            out.append(f"--- thread {names.get(ident, '?')} ({ident}) ---")
            out.append("".join(traceback.format_stack(frame)))
        out.append("##### DIAG end #####")
        sys.__stderr__.write("\n".join(out) + "\n"); sys.__stderr__.flush()
        raise
    finally:
        dt = time.perf_counter() - t0
        if dt > 1.0:
            sys.__stderr__.write(f"##### DIAG slow getresponse {dt:.2f}s port {self.port}\n")

http.client.HTTPConnection.getresponse = getresponse
faulthandler.enable()
sys.path.insert(0, "tests")
pattern = sys.argv[1] if len(sys.argv) > 1 else "test*.py"
suite = unittest.defaultTestLoader.discover("tests", pattern=pattern)
res = unittest.TextTestRunner(verbosity=1).run(suite)
sys.exit(0 if res.wasSuccessful() else 1)

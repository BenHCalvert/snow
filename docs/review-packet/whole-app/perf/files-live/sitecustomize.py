# Measurement shim (not product code): run the image's own sitecustomize, then log every urllib request.
import runpy
runpy.run_path("/usr/local/lib/python3.13/sitecustomize.py", run_name="sitecustomize_orig")
import atexit, json, os, resource, threading, time, urllib.parse, urllib.request
_LOG = os.environ.get("SHIM_LOG")
_T0 = time.monotonic()
_lock = threading.Lock()
def _w(rec):
    if not _LOG: return
    with _lock, open(_LOG, "a") as f:
        f.write(json.dumps(rec) + "\n")
_orig = urllib.request.urlopen
class _Resp:
    def __init__(self, r, rec): self._r, self._rec, self._n = r, rec, 0
    def read1(self, n=-1):
        b = (self._r.read1 if hasattr(self._r, "read1") else self._r.read)(n); self._n += len(b)
        if not b: self._done()
        return b
    def read(self, n=-1):
        b = self._r.read(n); self._n += len(b)
        if not b or n in (-1, None): self._done()
        return b
    def _done(self):
        if self._rec.get("end") is None:
            self._rec["end"] = round(time.monotonic() - _T0, 3); self._rec["bytes"] = self._n; _w(self._rec)
    def __enter__(self): return self
    def __exit__(self, *a):
        self._done(); return self._r.__exit__(*a)
    def __getattr__(self, k): return getattr(self._r, k)
def urlopen(req, *a, **kw):
    url = req.full_url if hasattr(req, "full_url") else str(req)
    u = urllib.parse.urlsplit(url)
    rec = {"host": u.hostname, "path": u.path, "qlen": len(u.query), "start": round(time.monotonic() - _T0, 3),
           "timeout": kw.get("timeout", a[1] if len(a) > 1 else None), "end": None}
    try:
        r = _orig(req, *a, **kw)
    except Exception as e:
        rec["end"] = round(time.monotonic() - _T0, 3); rec["error"] = f"{type(e).__name__}: {e}"[:300]
        rec["status"] = getattr(e, "code", None)
        h = getattr(e, "headers", None)
        if h: rec["hdr"] = {k: v for k, v in h.items() if "limit" in k.lower() or "retry" in k.lower()}
        _w(rec); raise
    rec["status"] = r.status
    rec["hdr"] = {k: v for k, v in r.headers.items() if "limit" in k.lower() or "retry" in k.lower() or k.lower() in ("content-encoding",)}
    rec["ttfb"] = round(time.monotonic() - _T0 - rec["start"], 3)
    return _Resp(r, rec)
urllib.request.urlopen = urlopen
@atexit.register
def _bye():
    _w({"exit": True, "self_maxrss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024),
        "wall": round(time.monotonic() - _T0, 3)})

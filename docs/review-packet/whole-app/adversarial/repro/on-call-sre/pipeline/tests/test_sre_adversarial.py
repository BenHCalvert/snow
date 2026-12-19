"""On-call SRE adversarial tests (review packet, whole-app, pinned 46ea647).

Each test asserts what the spec (docs/review-packet/whole-app/specs.md) requires. A failing test is a
reproduction of a finding; the docstring names the spec item. No test touches a real upstream: network calls go
to injected openers, a local socket server, or a fake engine (tests/sre_fixtures/fake_engine.py).

Run:  python -m unittest pipeline.tests.test_sre_adversarial -v   (from the repo root)
  or: python -m unittest discover -s pipeline/tests -p 'test_sre_*.py' -v
"""
import gzip
import io
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import build_data as bd  # noqa: E402
import build_forecast as bf  # noqa: E402
import openmeteo as om  # noqa: E402
import snotel_api  # noqa: E402

ROOT = HERE.parents[1]
FAKE_ENGINE = HERE / "sre_fixtures" / "fake_engine.py"
REAL_ENGINE = next((p for p in (ROOT / "engine/target/release/snow-engine", ROOT / "engine/target/debug/snow-engine")
                    if p.exists()), None)
NOW = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)
JOB_TIMEOUT_S = 45 * 60          # deploy.yml:22
FORECAST_STEP_BUDGET_S = 10 * 60  # specs.md P10: build_forecast.py <= 10 min incl. the daily history fetch
DATA_STEP_BUDGET_S = 10 * 60      # specs.md P10: build_data.py <= 10 min
DAILY_CALLS = 10_000              # specs.md P12 / interim ruling Q2


def idaho(n=87):
    return [{"t": f"{1000 + i}:ID:SNTL", "name": f"S{i}", "st": "ID", "elev": 7000, "lat": 44.0 + i * 0.01,
             "lon": -115.0, "dDepth3": 0.0} for i in range(n)]


class VClock:
    """Virtual clock shared by the fake opener, the retry sleeps and the Open-Meteo minute budget."""

    def __init__(self):
        self.t = 0.0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s


def capturing_budget(vc):
    class B(om.Budget):
        last = None

        def __init__(self, per_minute=400, **_):
            super().__init__(per_minute, clock=vc.clock, sleep=vc.sleep)
            B.last = self
    return B


def ok_forecast_body(n):
    return [{"utc_offset_seconds": 0, "hourly": {"time": ["2026-12-18T00:00"], "precipitation_x": [0.0]}}] * n


def http_error(code, reason):
    body = io.BytesIO(json.dumps({"error": True, "reason": reason}).encode())
    return urllib.error.HTTPError("http://x", code, "err", {}, body)


class FakeEngineEnv:
    def __init__(self, mode="ok", capture=None):
        self.env = {"FAKE_ENGINE_MODE": mode}
        if capture:
            self.env["FAKE_ENGINE_CAPTURE"] = str(capture)

    def __enter__(self):
        self.p = mock.patch.dict(os.environ, self.env)
        self.p.start()

    def __exit__(self, *a):
        self.p.stop()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = pathlib.Path(self.tmp.name) / "data"
        self.cache = pathlib.Path(self.tmp.name) / "cache"
        self.out.mkdir()
        self.logs = []
        self._log, bf.log = bf.log, self.logs.append

    def tearDown(self):
        bf.log = self._log
        self.tmp.cleanup()

    def stations(self, sts):
        (self.out / "stations.json").write_text(json.dumps(sts))

    def index(self):
        return json.loads((self.out / "forecast.json").read_text())

    def seed_last_good(self, built, sites=("1000:ID:SNTL",)):
        lg = self.cache / "last-good"
        (lg / "forecast").mkdir(parents=True)
        (lg / "forecast.json").write_text(json.dumps({"status": "ok", "built": built,
                                                      "sites": {t: {} for t in sites}, "failed": {}}))
        for t in sites:
            a, b, _ = t.split(":")
            (lg / "forecast" / f"{a}_{b}.json").write_text("{}")


# --------------------------------------------------------------------------------------------------------------
# 1. Timeouts are per socket read, not per request (real local socket server)
# --------------------------------------------------------------------------------------------------------------
class TrickleServer:
    """Accepts one connection per request, sends headers, then one body byte every `gap` seconds."""

    def __init__(self, body=b"[]" + b" " * 0, gap=0.25, total=4.0):
        self.gap, self.total = gap, total
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.stop = False
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while not self.stop:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(c,), daemon=True).start()

    def handle(self, c):
        try:
            c.recv(65536)
            n = int(self.total / self.gap)
            body = b"[" + b" " * (n - 2) + b"]"
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                      + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n")
            for ch in body:
                c.sendall(bytes([ch]))
                time.sleep(self.gap)
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        self.stop = True
        self.sock.close()


class PerReadTimeout(unittest.TestCase):
    """specs.md F2 / P11: a slow upstream must fail fast or finish inside the budget. urllib's `timeout` bounds
    each socket read, so a server that drips one byte at a time keeps a request alive indefinitely."""

    def setUp(self):
        self.srv = TrickleServer(gap=0.25, total=4.0)
        self.url = f"http://127.0.0.1:{self.srv.port}/data"

    def tearDown(self):
        self.srv.close()

    def test_nrcs_get_json_has_no_overall_deadline(self):
        t0 = time.monotonic()
        snotel_api.get_json(self.url, timeout=1, tries=1)  # completes, slowly
        elapsed = time.monotonic() - t0
        # A 1 s timeout should bound the request near 1 s; it took ~4 s. Scale: 120 s timeout -> unbounded.
        self.assertLess(elapsed, 2.0, f"NRCS request with timeout=1 s ran {elapsed:.1f} s (per-read timeout only)")

    def test_open_meteo_get_has_no_overall_deadline(self):
        t0 = time.monotonic()
        om.get(self.url, {"latitude": "1", "longitude": "1", "hourly": "a", "models": "m"}, om.Budget(),
               tries=1, timeout=1)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 2.0, f"Open-Meteo request with timeout=1 s ran {elapsed:.1f} s")


# --------------------------------------------------------------------------------------------------------------
# 2. Worst-case wall time of the forecast step against a hung / limiting Open-Meteo (virtual clock, fake engine)
# --------------------------------------------------------------------------------------------------------------
class ForecastStepWallTime(Base):
    """specs.md P10 (build_forecast.py <= 10 min), P11 (overall deadline), F7/F11 + C30 ("never fails the
    deploy"): if the step overruns the 45-min job timeout, the job is cancelled and nothing deploys."""

    def run_build(self, opener):
        vc = VClock()
        B = capturing_budget(vc)
        self.stations(idaho(87))
        defaults = list(om.get.__defaults__)  # (tries, backoff, timeout, opener, sleep)
        defaults[3], defaults[4] = opener(vc), vc.sleep
        with mock.patch.object(om.get, "__defaults__", tuple(defaults)), mock.patch.object(om, "Budget", B), \
                FakeEngineEnv("ok"):
            status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, {"obs": lambda: {}})
        return status, vc.t, B.last

    @staticmethod
    def hang(apis):
        def make(vc):
            def op(req, timeout):
                if any(a in req.full_url for a in apis):
                    vc.t += timeout  # the full read timeout elapses, then the socket times out
                    raise TimeoutError("timed out")
                n = req.full_url.split("latitude=")[1].split("&")[0].count("%2C") + 1
                return io.BytesIO(json.dumps(ok_forecast_body(n)).encode())
            return op
        return make

    def test_forecast_api_hang_overruns_the_job(self):
        status, t, budget = self.run_build(self.hang([om.FORECAST_API]))
        self.assertEqual(status, "unavailable")
        print(f"\n  forecast API hung: step took {t / 60:.1f} virtual min (job limit 45)", file=sys.stderr)
        self.assertLessEqual(t, FORECAST_STEP_BUDGET_S, f"forecast step ran {t / 60:.1f} min against a hung API")

    def test_previous_runs_hang_overruns_the_job(self):
        status, t, budget = self.run_build(self.hang([om.PREVIOUS_RUNS_API]))
        print(f"\n  previous-runs API hung: step took {t / 60:.1f} virtual min", file=sys.stderr)
        self.assertLessEqual(t, FORECAST_STEP_BUDGET_S, f"forecast step ran {t / 60:.1f} min")

    def test_previous_runs_hourly_429_overruns_the_job(self):
        def make(vc):
            def op(req, timeout):
                if om.PREVIOUS_RUNS_API in req.full_url:
                    raise http_error(429, "Hourly API request limit exceeded. Please try again in the next hour.")
                n = req.full_url.split("latitude=")[1].split("&")[0].count("%2C") + 1
                return io.BytesIO(json.dumps(ok_forecast_body(n)).encode())
            return op
        status, t, budget = self.run_build(make)
        print(f"\n  previous-runs hourly 429: step took {t / 60:.1f} virtual min, "
              f"{budget.total:.0f} weighted calls sent", file=sys.stderr)
        self.assertLessEqual(t, FORECAST_STEP_BUDGET_S, f"forecast step ran {t / 60:.1f} min")

    def test_previous_runs_503_retries_amplify_calls_and_time(self):
        def make(vc):
            def op(req, timeout):
                if om.PREVIOUS_RUNS_API in req.full_url:
                    raise http_error(503, "")
                n = req.full_url.split("latitude=")[1].split("&")[0].count("%2C") + 1
                return io.BytesIO(json.dumps(ok_forecast_body(n)).encode())
            return op
        status, t, budget = self.run_build(make)
        print(f"\n  previous-runs 503: step took {t / 60:.1f} virtual min, {budget.total:.0f} weighted calls "
              f"sent in one run (nominal ~2,200)", file=sys.stderr)
        self.assertLessEqual(t, FORECAST_STEP_BUDGET_S, f"forecast step ran {t / 60:.1f} min")
        # P12: < 10,000/day including retries. Nothing is cached on total failure, so all 8 runs repeat this.
        self.assertLess(budget.total * 8, DAILY_CALLS, f"{budget.total:.0f} per run x 8 runs")


# --------------------------------------------------------------------------------------------------------------
# 3. Data step (build_data.py) against a hung NRCS data endpoint (threads, per-thread virtual time)
# --------------------------------------------------------------------------------------------------------------
class DataStepWallTime(unittest.TestCase):
    """specs.md F2: NRCS slow -> finish inside P10 or fail fast; never hit the 45-min kill."""

    def test_nrcs_data_hang_fails_only_after_two_full_retry_cycles(self):
        """Executor.map cancels queued batches once the first one raises, but the in-flight ones finish their four
        120 s tries first, so a hung data endpoint costs ~17 min before the step fails (P10 budget 10 min)."""
        vt, calls, lock = {}, [0], threading.Lock()

        def urlopen(req, timeout):
            time.sleep(0.005)  # let the 4 workers share the queue as they would in real time
            with lock:
                vt[threading.get_ident()] = vt.get(threading.get_ident(), 0) + timeout
                calls[0] += 1
            raise TimeoutError("timed out")

        def sleep(s):
            with lock:
                vt[threading.get_ident()] = vt.get(threading.get_ident(), 0) + s

        sts = [{"stationTriplet": f"{i}:CO:SNTL", "name": "x", "stateCode": "CO", "elevation": 9000,
                "latitude": 39.0, "longitude": -106.0} for i in range(840)]
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(bd, "stations", lambda st: sts if st == "CO" else []), \
                mock.patch.object(snotel_api.urllib.request, "urlopen", urlopen), \
                mock.patch.object(snotel_api, "time", types.SimpleNamespace(sleep=sleep)):
            with self.assertRaises(TimeoutError):
                bd.build(pathlib.Path(d), ["CO"])
        wall = max(vt.values())
        print(f"\n  NRCS data hung: {calls[0]} requests, failure surfaced after ~{wall / 60:.0f} virtual min",
              file=sys.stderr)
        self.assertLessEqual(wall, DATA_STEP_BUDGET_S, f"data step ran ~{wall / 60:.0f} min and {calls[0]} requests "
                                                      f"before failing")

    def test_any_deploy_requires_nrcs(self):
        """specs.md W1 rollback / Q15, K13: every deploy (push, dispatch, schedule) runs build_data.py first, and it
        fails closed. During an NRCS outage no hotfix or revert can be deployed. Documents current behavior."""
        def down(st):
            raise urllib.error.URLError("NRCS down")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(bd, "stations", down):
            with self.assertRaises(urllib.error.URLError):
                bd.build(pathlib.Path(d), ["ID"])


# --------------------------------------------------------------------------------------------------------------
# 4. Engine failure paths (fake engine)
# --------------------------------------------------------------------------------------------------------------
class EngineFailures(Base):
    """specs.md F13-F15, C30, interim ruling Q6: no forecast failure may fail the deploy; engine failures try
    last-good (<= 24 h) first."""

    def fetch(self, sts):
        return {"forecast": lambda: ({s["t"]: {"hourly": {}} for s in sts}, {}),
                "history": lambda: ({}, {}), "obs": lambda: {}}

    def test_engine_build_hang_falls_back_instead_of_raising(self):
        sts = idaho(3)
        self.stations(sts)
        self.seed_last_good((NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%MZ"))
        real_run = subprocess.run

        def capped(*a, **kw):  # same code path as timeout=600 against an engine that never returns
            kw["timeout"] = min(kw.get("timeout", 1), 1)
            return real_run(*a, **kw)
        with FakeEngineEnv("hang"), mock.patch.object(bf.subprocess, "run", capped):
            try:
                status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(sts))
            except subprocess.TimeoutExpired as e:
                self.fail(f"engine timeout escaped build(): {e!r}; the step fails and nothing deploys. "
                          f"forecast/ exists after: {(self.out / 'forecast').exists()}")
        self.assertEqual(status, "stale")

    def test_engine_models_failure_tries_last_good_first(self):
        self.stations(idaho(3))
        self.seed_last_good((NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%MZ"))
        with FakeEngineEnv("models_fail"):
            status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(idaho(3)))
        self.assertEqual(status, "stale", f"wrote {self.index()['status']} although a 3-hour-old last-good exists")

    def test_engine_nonzero_exit_republishes_last_good(self):  # held up
        sts = idaho(3)
        self.stations(sts)
        self.seed_last_good((NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%MZ"))
        with FakeEngineEnv("exit1"):
            self.assertEqual(bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(sts)), "stale")
        self.assertTrue((self.out / "forecast" / "1000_ID.json").exists())

    def test_engine_killed_by_signal_republishes_last_good(self):  # held up (OOM killer case)
        sts = idaho(3)
        self.stations(sts)
        self.seed_last_good((NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%MZ"))
        with FakeEngineEnv("sigkill"):
            self.assertEqual(bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(sts)), "stale")

    def test_forecast_outage_exits_zero_with_only_a_warning(self):
        """No spec item requires alerting; this documents that a forecast outage produces a green job."""
        self.stations(idaho(3))
        r = subprocess.run([sys.executable, str(ROOT / "pipeline" / "build_forecast.py"), "--out", str(self.out),
                            "--engine", "/nonexistent", "--cache", str(self.cache)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertIn("::warning::Forecast is unavailable", r.stdout)


# --------------------------------------------------------------------------------------------------------------
# 5. Last-good and history-cache integrity
# --------------------------------------------------------------------------------------------------------------
class CacheIntegrity(Base):
    def test_partial_history_failure_uses_yesterdays_history(self):
        """specs.md F11 (SOURCE: build_forecast.py:196) / inventory N4."""
        a, b = idaho(2)
        self.stations([a, b])
        yesterday = (NOW.date() - timedelta(days=1)).isoformat()
        self.cache.mkdir()
        (self.cache / f"history-{yesterday}.json.gz").write_bytes(gzip.compress(json.dumps(
            {a["t"]: {"y": 1}, b["t"]: {"y": 2}}).encode()))
        cap = pathlib.Path(self.tmp.name) / "engine-input.json"
        fetch = {"forecast": lambda: ({a["t"]: {"hourly": {}}, b["t"]: {"hourly": {}}}, {}),
                 "history": lambda: ({a["t"]: {"today": 1}}, {b["t"]: "HTTP 503"}), "obs": lambda: {}}
        with FakeEngineEnv("ok", capture=cap):
            bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, fetch)
        got = {s["t"]: s["history"] for s in json.loads(cap.read_text())["stations"]}
        self.assertEqual(got[b["t"]], {"y": 2}, "station whose history batch failed lost yesterday's history; "
                         f"cache now holds {sorted(p.name for p in self.cache.glob('history-*'))}")

    def test_history_cache_lost_each_run_breaks_daily_budget(self):
        """specs.md P12 / ruling Q2: < 10,000 calls/day INCLUDING the cache-miss case. actions/cache only saves on
        job success (actions/cache@v4 action.yml: post-if: success()), so a run that fails or times out after the
        forecast step leaves the next run to refetch history."""
        sts = idaho(87)
        models = ["m"] * 8
        fc = sum(om.query_weight(om.forecast_query(sts[i:i + 20], models)) for i in range(0, 87, 20))
        start, end = bf.history_window(NOW)
        hist = sum(om.query_weight(om.history_query(sts[i:i + 5], models, start, end)) for i in range(0, 87, 5))
        print(f"\n  per run: forecast {fc:.0f}, history {hist:.0f}; normal day {8 * fc + hist:.0f}; "
              f"cache lost every run {8 * (fc + hist):.0f}", file=sys.stderr)
        self.assertLess(8 * (fc + hist), DAILY_CALLS)

    @unittest.skipIf(REAL_ENGINE is None, "real engine not built")
    def test_all_stations_failing_does_not_replace_a_good_last_good(self):
        """specs.md F7/W4/W5: a run whose every station failed must not become the 24-hour fallback and wipe the
        previous good forecast (inventory N6; ruling Q7 is UNDECIDED for the partial case, this is the 0% case)."""
        import test_forecast as tf
        st = tf.STATION
        self.stations([st])
        good = {"forecast": lambda: ({st["t"]: tf.om_forecast(NOW)}, {}),
                "history": lambda: ({}, {}), "obs": lambda: {}}
        bf.log = lambda m: None
        self.assertEqual(bf.build(self.out, ["ID"], REAL_ENGINE, self.cache, NOW, good), "ok")
        self.assertIn(st["t"], self.index()["sites"])
        # 3 h later Open-Meteo answers 200 but every location is unusable (e.g. a schema change).
        broken = {"forecast": lambda: ({st["t"]: {"utc_offset_seconds": 0, "hourly": {"time": []}}}, {}),
                  "history": lambda: ({}, {}), "obs": lambda: {}}
        s2 = bf.build(self.out, ["ID"], REAL_ENGINE, self.cache, NOW + timedelta(hours=3), broken)
        idx2 = self.index()
        # 6 h after the good build Open-Meteo is down entirely.
        down = {"forecast": lambda: ({}, {st["t"]: "HTTP 503"}), "history": lambda: ({}, {}), "obs": lambda: {}}
        s3 = bf.build(self.out, ["ID"], REAL_ENGINE, self.cache, NOW + timedelta(hours=6), down)
        idx3 = self.index()
        print(f"\n  run2 status={s2} index.status={idx2['status']} sites={len(idx2['sites'])}; "
              f"run3 status={s3} sites={len(idx3.get('sites', {}))}", file=sys.stderr)
        self.assertNotEqual(idx2["status"], "ok", "a build with 0 of 1 stations published status ok")
        self.assertIn(st["t"], idx3.get("sites", {}), "the 6-hour-old good forecast was lost from last-good")


# --------------------------------------------------------------------------------------------------------------
# 6. build_data.py publishes whatever NRCS returns (no completeness gate)
# --------------------------------------------------------------------------------------------------------------
class DataCompleteness(unittest.TestCase):
    """specs.md T7 / F5 (ASSUMED; ruling Q12 UNDECIDED). These document what would deploy."""

    STS = [{"stationTriplet": f"{i}:{st}:SNTL", "name": "x", "stateCode": st, "elevation": 9000,
            "latitude": 40.0, "longitude": -110.0} for st in ("ID", "CO") for i in range(50)]

    def run_build(self, stations, daily):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(bd, "stations", stations), \
                mock.patch.object(bd, "daily", daily):
            bd.build(pathlib.Path(d), ["ID", "CO"])
            return (json.loads((pathlib.Path(d) / "meta.json").read_text()),
                    json.loads((pathlib.Path(d) / "stations.json").read_text()))

    def test_nrcs_200_with_empty_data_publishes_an_all_stale_site(self):
        meta, sts = self.run_build(lambda st: [s for s in self.STS if s["stateCode"] == st], lambda *a, **k: {})
        print(f"\n  NRCS data empty: build succeeded, meta={meta}", file=sys.stderr)
        self.assertGreater(meta["reporting"], 0.9 * meta["stations"], "deployable snapshot with 0 reporting stations")

    def test_a_state_returning_no_stations_is_dropped_silently(self):
        meta, sts = self.run_build(lambda st: [s for s in self.STS if s["stateCode"] == st and st != "CO"],
                                   lambda *a, **k: {})
        self.assertEqual({s["st"] for s in sts}, {"ID", "CO"}, f"published states: {sorted({s['st'] for s in sts})}")


if __name__ == "__main__":
    unittest.main()

"""The forecast step never fails the deploy, finishes well inside the job's 45 minutes, and falls back as documented
(specs F7, F11, F13-F15, F39, T13, P10/P11, interim ruling Q6 and the loop-1 rulings).

No network: upstreams are injected openers on a virtual clock, a local trickling server, or a fake engine
(tests/fixtures/fake_engine.py). A few tests use the real engine when it is built.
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
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import build_forecast as bf  # noqa: E402
import openmeteo as om  # noqa: E402
import snotel_api  # noqa: E402

ROOT = HERE.parents[1]
FAKE_ENGINE = HERE / "fixtures" / "fake_engine.py"
REAL_ENGINE = next((p for p in (ROOT / "engine/target/release/snow-engine", ROOT / "engine/target/debug/snow-engine")
                    if p.exists()), None)
NOW = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)
STEP_BUDGET_S = 10 * 60  # specs P10: build_forecast.py <= 10 min, including the once-a-day history fetch
DAILY_CALLS = 10_000  # specs P12 / ruling Q2


def idaho(n=87):
    return [{"t": f"{1000 + i}:ID:SNTL", "name": f"S{i}", "st": "ID", "elev": 7000, "lat": 44.0 + i * 0.01,
             "lon": -115.0, "dDepth3": 0.0} for i in range(n)]


def stamp(dt):
    return dt.strftime("%Y-%m-%dT%H:%MZ")


class VClock:
    """Virtual clock shared by the fake opener, the retry sleeps and the Open-Meteo budget."""

    def __init__(self):
        self.t = 0.0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s


def http_error(code, reason):
    return urllib.error.HTTPError("http://x", code, "err", {}, io.BytesIO(json.dumps({"error": True,
                                                                                          "reason": reason}).encode()))


class FakeEngine:
    def __init__(self, mode="ok", capture=None):
        env = {"FAKE_ENGINE_MODE": mode}
        if capture:
            env["FAKE_ENGINE_CAPTURE"] = str(capture)
        self.patch = mock.patch.dict(os.environ, env)

    def __enter__(self):
        self.patch.start()

    def __exit__(self, *a):
        self.patch.stop()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.out = self.dir / "data"
        self.cache = self.dir / "cache"
        self.out.mkdir()
        self._log, bf.log = bf.log, lambda m: None

    def tearDown(self):
        bf.log = self._log
        self.tmp.cleanup()

    def stations(self, sts):
        (self.out / "stations.json").write_text(json.dumps(sts))

    def trust_ledger(self, now=NOW):
        """Seed today's call ledger, as the Action's cache restores it (a run without one fetches no history)."""
        self.cache.mkdir(parents=True, exist_ok=True)
        (self.cache / "ledger.json").write_text(json.dumps({"day": now.date().isoformat(), "calls": 0,
                                                            "history_tries": 0}))

    def index(self):
        return json.loads((self.out / "forecast.json").read_text())

    def seed_last_good(self, built, sites=("1000:ID:SNTL",)):
        lg = self.cache / "last-good"
        (lg / "forecast").mkdir(parents=True)
        (lg / "forecast.json").write_text(json.dumps({"status": "ok", "built": built, "sites": {t: {} for t in sites},
                                                      "failed": {}}))
        for t in sites:
            a, b, _ = t.split(":")
            (lg / "forecast" / f"{a}_{b}.json").write_text("{}")

    @staticmethod
    def fetch(sts):
        return {"forecast": lambda: ({s["t"]: {"hourly": {}} for s in sts}, {}),
                "history": lambda: ({}, {}), "obs": lambda: {}}


class EngineFailures(Base):
    """F13-F15, C30, ruling Q6: engine trouble republishes last-good (<= 24 h) or writes unavailable; never raises."""

    def setUp(self):
        super().setUp()
        self.sts = idaho(3)
        self.stations(self.sts)
        self.seed_last_good(stamp(NOW - timedelta(hours=3)))

    def test_engine_build_hang_falls_back_instead_of_raising(self):  # SRE-2, F15
        real_run = subprocess.run

        def capped(*a, **kw):  # same code path as the real timeout against an engine that never returns
            kw["timeout"] = min(kw.get("timeout", 1), 1)
            return real_run(*a, **kw)
        with FakeEngine("hang"), mock.patch.object(bf.subprocess, "run", capped):
            status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(self.sts))
        self.assertEqual(status, "stale")
        self.assertEqual(self.index()["status"], "stale")
        self.assertTrue((self.out / "forecast" / "1000_ID.json").exists(), "detail files come back from last-good")

    def test_engine_models_failure_tries_last_good_first(self):  # F13, SA-9
        with FakeEngine("models_fail"):
            self.assertEqual(bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(self.sts)), "stale")

    def test_engine_nonzero_exit_republishes_last_good(self):  # F14
        with FakeEngine("exit1"):
            self.assertEqual(bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(self.sts)), "stale")
        self.assertTrue((self.out / "forecast" / "1000_ID.json").exists())

    def test_engine_killed_by_signal_republishes_last_good(self):  # the OOM-killer case
        with FakeEngine("sigkill"):
            self.assertEqual(bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(self.sts)), "stale")

    def test_zero_station_build_is_a_failure(self):  # SRE-3, SA-11, loop-1 ruling
        with FakeEngine("zero"):
            status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(self.sts))
        self.assertEqual(status, "stale")
        self.assertEqual(self.index()["status"], "stale")
        lg = json.loads((self.cache / "last-good" / "forecast.json").read_text())
        self.assertEqual(list(lg["sites"]), ["1000:ID:SNTL"], "a 0-station build replaced the good last-good")

    def test_missing_station_list_does_not_raise(self):  # Q6, N3
        (self.out / "stations.json").unlink()
        with FakeEngine("ok"):
            self.assertEqual(bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(self.sts)), "stale")

    def test_the_step_exits_zero_with_a_warning_when_the_forecast_is_unavailable(self):
        r = subprocess.run([sys.executable, str(ROOT / "pipeline" / "build_forecast.py"), "--out", str(self.out),
                            "--engine", "/nonexistent", "--cache", str(self.dir / "empty-cache")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("::warning::Forecast is unavailable", r.stdout)


class LastGood(Base):
    """T13, F39: the 24-hour fallback must be a trustworthy, recent good build."""

    def test_future_dated_last_good_is_not_republished(self):  # L2
        self.seed_last_good("2099-01-01T00:00Z")
        self.assertFalse(bf.publish_last_good(self.cache, self.out, "down", NOW + timedelta(days=30)))

    def test_last_good_without_a_time_zone_falls_back_instead_of_crashing(self):  # L2
        self.seed_last_good("2026-12-18T01:00")
        self.assertEqual(bf.fallback(self.cache, self.out, "down", NOW), "unavailable")

    def test_stale_reason_is_bounded(self):  # M4, T11
        self.seed_last_good(stamp(NOW - timedelta(hours=1)))
        self.assertEqual(bf.fallback(self.cache, self.out, "x" * 100_000, NOW), "stale")
        self.assertLessEqual(len(self.index()["staleReason"]), 200)


class HistoryFallback(Base):
    """F11 (build_forecast.py: "Yesterday's history is still a fine record of skill; better than priors alone.")."""

    def test_partial_history_failure_uses_yesterdays_history_all_day(self):  # SRE-7, SA-10
        a, b = idaho(2)
        self.stations([a, b])
        yesterday = (NOW.date() - timedelta(days=1)).isoformat()
        self.trust_ledger()
        (self.cache / f"history-{yesterday}.json.gz").write_bytes(gzip.compress(json.dumps(
            {a["t"]: {"y": 1}, b["t"]: {"y": 2}}).encode()))
        cap = self.dir / "engine-input.json"
        fetch = {"forecast": lambda: ({a["t"]: {"hourly": {}}, b["t"]: {"hourly": {}}}, {}),
                 "history": lambda: ({a["t"]: {"today": 1}}, {b["t"]: "HTTP 503"}), "obs": lambda: {}}
        for hours in (0, 3, 6):  # the failed station is retried once, then keeps using yesterday's
            with FakeEngine("ok", capture=cap):
                bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW + timedelta(hours=hours), fetch)
            got = {s["t"]: s["history"] for s in json.loads(cap.read_text())["stations"]}
            self.assertEqual(got, {a["t"]: {"today": 1}, b["t"]: {"y": 2}}, f"run at +{hours} h")


class StepDeadline(Base):
    """SRE-1, H4, U2, P10/P11, ruling Q6 and the loop-1 SRE ruling: whatever Open-Meteo does, the forecast step
    finishes inside its own budget and falls back, so the job reaches the deploy."""

    def run_build(self, opener):
        vc = VClock()
        real_budget, made = om.Budget, []

        def budget(**kw):
            made.append(real_budget(**kw, clock=vc.clock, sleep=vc.sleep))
            return made[-1]
        self.stations(idaho(87))
        self.trust_ledger()
        real_get = om.get

        def get(url, query, b, **kw):
            return real_get(url, query, b, **{**kw, "opener": opener(vc), "sleep": vc.sleep})
        with mock.patch.object(om, "get", get), mock.patch.object(om, "Budget", budget), FakeEngine("ok"):
            status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, {"obs": lambda: {}})
        return status, vc.t, made[-1]

    @staticmethod
    def answer(failing_api, fail):
        def make(vc):
            def op(req, timeout):
                if failing_api in req.full_url:
                    return fail(vc, timeout)
                n = req.full_url.split("latitude=")[1].split("&")[0].count("%2C") + 1
                return io.BytesIO(json.dumps([{"hourly": {"time": []}}] * n).encode())
            return op
        return make

    @staticmethod
    def hang(vc, timeout):
        vc.t += timeout  # the whole timeout elapses, then the request gives up
        raise TimeoutError("timed out")

    def test_forecast_api_hang(self):
        status, t, _ = self.run_build(self.answer(om.FORECAST_API, self.hang))
        self.assertEqual(status, "unavailable")
        self.assertLessEqual(t, STEP_BUDGET_S, f"forecast step ran {t / 60:.1f} min against a hung API")

    def test_previous_runs_api_hang(self):
        status, t, _ = self.run_build(self.answer(om.PREVIOUS_RUNS_API, self.hang))
        self.assertEqual(status, "ok")
        self.assertLessEqual(t, STEP_BUDGET_S, f"forecast step ran {t / 60:.1f} min")

    def test_previous_runs_hourly_limit(self):
        def limited(vc, timeout):
            raise http_error(429, "Hourly API request limit exceeded. Please try again in the next hour.")
        status, t, budget = self.run_build(self.answer(om.PREVIOUS_RUNS_API, limited))
        self.assertEqual(status, "ok")
        self.assertLess(t, 60, f"waited {t:.0f} s on an hourly limit that won't clear within the run")

    def test_previous_runs_5xx_is_bounded_in_time_and_calls(self):  # SRE-5
        def down(vc, timeout):
            raise http_error(503, "")
        status, t, budget = self.run_build(self.answer(om.PREVIOUS_RUNS_API, down))
        self.assertLessEqual(t, STEP_BUDGET_S, f"forecast step ran {t / 60:.1f} min")
        self.assertLess(budget.total * 8, DAILY_CALLS, f"{budget.total:.0f} calls per run x 8 runs")


class TrickleServer:
    """Sends headers, then a valid JSON body one byte every `gap` seconds (each byte well inside the timeout)."""

    def __init__(self, gap=0.25, total=4.0):
        self.gap, self.n = gap, int(total / gap)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/data"
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(c,), daemon=True).start()

    def handle(self, c):
        try:
            c.recv(65536)
            body = b"[" + b" " * (self.n - 2) + b"]"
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
        self.sock.close()


class RequestDeadline(unittest.TestCase):
    """SRE-8, H4, F2: `timeout` bounds the whole request, not each socket read."""

    def setUp(self):
        self.srv = TrickleServer()
        self.addCleanup(self.srv.close)

    def test_open_meteo_request(self):
        t0 = time.monotonic()
        with self.assertRaises(om.OpenMeteoError):
            om.get(self.srv.url, {"latitude": "1", "longitude": "1", "hourly": "a", "models": "m"}, om.Budget(),
                   tries=1, timeout=1)
        self.assertLess(time.monotonic() - t0, 2.5)

    def test_nrcs_request(self):
        t0 = time.monotonic()
        with self.assertRaises(TimeoutError):
            snotel_api.get_json(self.srv.url, timeout=1, tries=1)
        self.assertLess(time.monotonic() - t0, 2.5)

    def test_nrcs_retries_stop_at_the_overall_deadline(self):
        t0 = time.monotonic()
        with self.assertRaises(TimeoutError):
            snotel_api.get_json(self.srv.url, timeout=1, tries=4, seconds=2)
        self.assertLess(time.monotonic() - t0, 3.5)


@unittest.skipIf(REAL_ENGINE is None, "engine not built (cargo build --release in engine/)")
class RealEngine(Base):
    """The same rules against the real engine binary."""

    def setUp(self):
        super().setUp()
        self.trust_ledger()

    def om_forecast(self, now):
        import test_forecast as tf
        return tf.om_forecast(now)

    def test_all_stations_unusable_keeps_the_good_last_good(self):  # SRE-3
        import test_forecast as tf
        st = tf.STATION
        self.stations([st])
        good = {"forecast": lambda: ({st["t"]: self.om_forecast(NOW)}, {}), "history": lambda: ({}, {}),
                "obs": lambda: {}}
        self.assertEqual(bf.build(self.out, ["ID"], REAL_ENGINE, self.cache, NOW, good), "ok")
        # 3 h later Open-Meteo answers 200 but every location is unusable (e.g. a schema change).
        broken = {**good, "forecast": lambda: ({st["t"]: {"utc_offset_seconds": 0, "hourly": {"time": []}}}, {})}
        self.assertEqual(bf.build(self.out, ["ID"], REAL_ENGINE, self.cache, NOW + timedelta(hours=3), broken),
                         "stale")
        self.assertNotEqual(self.index()["status"], "ok")
        # 6 h after the good build Open-Meteo is down entirely: the good build is still there to fall back on.
        down = {**good, "forecast": lambda: ({}, {st["t"]: "HTTP 503"})}
        self.assertEqual(bf.build(self.out, ["ID"], REAL_ENGINE, self.cache, NOW + timedelta(hours=6), down), "stale")
        self.assertIn(st["t"], self.index()["sites"])

    def test_engine_timeout_falls_back(self):  # F15
        import test_forecast as tf
        self.stations([tf.STATION])
        f = {"forecast": lambda: ({tf.STATION["t"]: self.om_forecast(NOW)}, {}), "history": lambda: ({}, {}),
             "obs": lambda: {}}
        self.assertEqual(bf.build(self.out, ["ID"], REAL_ENGINE, self.cache, NOW, f), "ok")
        real_run = subprocess.run

        def run(args, *a, **kw):
            if "build" in [str(x) for x in args]:
                raise subprocess.TimeoutExpired(args, kw.get("timeout", 600))
            return real_run(args, *a, **kw)
        with mock.patch.object(bf.subprocess, "run", run):
            status = bf.build(self.out, ["ID"], REAL_ENGINE, self.cache, NOW + timedelta(hours=3), f)
        self.assertEqual((status, self.index()["status"]), ("stale", "stale"))


if __name__ == "__main__":
    unittest.main()

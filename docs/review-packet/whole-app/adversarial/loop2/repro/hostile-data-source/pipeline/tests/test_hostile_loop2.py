"""Loop-2 adversarial review (hostile data source). Each test is a reproduction: it asserts the behavior the spec asks
for, so a FAIL means the finding is confirmed. No network: upstreams are stubbed.
"""
import gzip
import http.server
import io
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_data as bd  # noqa: E402
import build_forecast as bf  # noqa: E402
import openmeteo as om  # noqa: E402
import snotel_api  # noqa: E402
from guards import no_workflow_commands  # noqa: E402

FAKE = pathlib.Path(__file__).parent / "fixtures" / "fake_engine.py"
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
A = {"t": "490:ID:SNTL", "name": "Galena Summit", "st": "ID", "elev": 8790, "lat": 43.87, "lon": -114.71}
B = {"t": "978:ID:SNTL", "name": "Bogus Basin", "st": "ID", "elev": 6340, "lat": 43.76, "lon": -116.1}


def forecast_for(*sts):
    return [{"latitude": s["lat"], "longitude": s["lon"], "hourly": {"time": ["2026-12-19T00:00"]}} for s in sts]


class Env:
    """A temp out dir with stations.json, a cache dir, and the fake engine."""

    def __init__(self, stations):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.out, self.cache = root / "out", root / "cache"
        self.out.mkdir()
        (self.out / "stations.json").write_text(json.dumps(stations))
        FAKE.chmod(0o755)
        self.engine = FAKE


class RetryAfter(unittest.TestCase):
    """F9 (429 -> back off and retry) / F12 (malformed -> that request fails cleanly): a hostile Retry-After header."""

    def http429(self, value):
        def fetch_json(opener, request, seconds):
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {"Retry-After": value}, io.BytesIO(b"{}"))
        return fetch_json

    def test_negative_or_nan_retry_after_fails_only_that_batch(self):
        for value in ("-1", "nan"):
            with self.subTest(retry_after=value), mock.patch.object(om, "fetch_json", self.http429(value)):
                # Production default sleep is time.sleep; pass it explicitly so the test shows what the job does.
                try:
                    out, failed = om.fetch_batched(om.FORECAST_API, [A], lambda c: om.forecast_query(c, ["gfs_seamless"]),
                                                   om.Budget(seconds=60), 20, log=lambda m: None, sleep=time.sleep)
                except om.OpenMeteoError:
                    self.fail("unexpected")
                except Exception as e:  # noqa: BLE001
                    self.fail(f"Retry-After: {value} escaped as {type(e).__name__}: {e} instead of failing the batch")
                self.assertIn(A["t"], failed)

    def test_hostile_retry_after_on_history_loses_the_whole_forecast(self):
        """Forecasts arrive fine; the history endpoint answers 429 with Retry-After: -1. Spec F11: history down ->
        yesterday's history or prior weights, forecast still built ("ok"). Actual: the whole step falls back."""
        env = Env([A, B])

        def fetch_json(opener, request, seconds):
            if "previous-runs" in request.full_url:
                raise urllib.error.HTTPError(request.full_url, 429, "Too Many", {"Retry-After": "-1"}, io.BytesIO(b"{}"))
            return forecast_for(A, B)

        argv = ["build_forecast.py", "--out", str(env.out), "--engine", str(env.engine), "--cache", str(env.cache)]
        err = io.StringIO()
        with mock.patch.object(om, "fetch_json", fetch_json), mock.patch.object(sys, "argv", argv), \
                redirect_stderr(err), redirect_stdout(io.StringIO()):
            bf.main()
        index = json.loads((env.out / "forecast.json").read_text())
        self.assertEqual(index["status"], "ok", f"forecast lost to one bad header: {index} / log: {err.getvalue()[-300:]}")


class HistoryErrorObjects(unittest.TestCase):
    """F11: Previous Runs partial failure -> yesterday's cached history, and the station is retried later that day.
    A per-location {"error": true} object inside a 200 answer is stored as that station's history instead."""

    def test_error_object_is_not_kept_as_history(self):
        env = Env([A])
        day = NOW.date().isoformat()
        yday = (NOW.date() - timedelta(days=1)).isoformat()
        env.cache.mkdir()
        yesterday_hist = {"hourly": {"time": ["2026-11-01T00:00"]}, "latitude": A["lat"], "longitude": A["lon"]}
        (env.cache / f"history-{yday}.json.gz").write_bytes(gzip.compress(json.dumps({A["t"]: yesterday_hist}).encode()))
        (env.cache / "ledger.json").write_text(json.dumps({"day": day, "calls": 0, "history_tries": 0}))

        # What fetch_batched returns for a 200 answer whose element is an error object (see the next test).
        calls = []

        def history():
            calls.append(1)
            return {A["t"]: {"error": True, "reason": "temporary"}}, {}

        captured = pathlib.Path(env.tmp.name) / "input.json"
        with mock.patch.dict(os.environ, {"FAKE_ENGINE_CAPTURE": str(captured)}), redirect_stderr(io.StringIO()):
            for _ in range(2):  # two scheduled runs on the same UTC day
                bf.build(env.out, ["ID"], env.engine, env.cache, now=NOW,
                         fetch={"forecast": lambda: ({A["t"]: forecast_for(A)[0]}, {}), "history": history,
                                "obs": lambda: {}})
        sent = json.loads(captured.read_text())["stations"][0]["history"]
        with self.subTest("engine gets yesterday's history, not the error object"):
            self.assertEqual(sent, yesterday_hist, f"engine got {sent} instead of yesterday's history")
        with self.subTest("the station is retried later that day"):
            self.assertEqual(len(calls), bf.HISTORY_TRIES_PER_DAY, "a failed station's history was not retried that day")

    def test_fetch_batched_returns_error_objects_as_results(self):
        out, failed = om.fetch_batched(
            om.PREVIOUS_RUNS_API, [A], lambda c: om.history_query(c, ["gfs_seamless"], "2026-10-19", "2026-12-19"),
            om.Budget(), 5, log=lambda m: None,
            opener=lambda req, timeout=None: io.BytesIO(json.dumps([{"error": True, "reason": "x"}]).encode()))
        self.assertIn(A["t"], out)  # the error object lands in the "got" dict, which build() caches as history
        self.assertEqual(failed, {})


def nrcs_station(t, **kw):
    st = t.split(":")[1]
    return {"stationTriplet": t, "stateCode": st, "name": "X", "latitude": 44.0, "longitude": -115.0,
            "elevation": 7000, **kw}


class NrcsMetadata(unittest.TestCase):
    def run_build(self, sts, values=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = pathlib.Path(tmp.name)
        vals = values or {}
        with mock.patch.object(bd, "stations", lambda st: [s for s in sts if s["stateCode"] == st]), \
                mock.patch.object(bd, "daily", lambda b, *a, **k: {t: vals.get(t, {}) for t in b}), \
                redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            bd.build(out, ["ID"], now=NOW)
        return out

    def test_overlong_triplet_is_skipped_not_fatal(self):
        """T5: a station with bad metadata is skipped and logged. A triplet of 300 digits passes the regex and then
        crashes the series write (file name too long), so the whole snapshot (and the deploy) fails."""
        long = "1" * 300 + ":ID:SNTL"
        try:
            out = self.run_build([nrcs_station("490:ID:SNTL"), nrcs_station(long)])
        except OSError as e:
            self.fail(f"one station's triplet failed the whole build: {type(e).__name__}: {str(e)[:80]}")
        self.assertEqual([r["t"] for r in json.loads((out / "stations.json").read_text())], ["490:ID:SNTL"])

    def test_future_dated_reading_is_not_published_as_current(self):
        """T6 (treat bad values as missing): a reading dated years ahead becomes the station's `asof`, so it is
        never stale and (web) the live overlay never replaces it (applyLive drops live data older than asof)."""
        vals = {"490:ID:SNTL": {"SNWD": {"2026-12-18": (40, None), "2099-01-01": (500, None)}}}
        out = self.run_build([nrcs_station("490:ID:SNTL")], vals)
        rec = json.loads((out / "stations.json").read_text())[0]
        self.assertNotEqual(rec["asof"], "2099-01-01", f"published {rec['depth']}\" as of {rec['asof']}")

    def test_tiny_median_is_not_fatal(self):
        """T6 (bad values treated as missing) / F4: a positive but subnormal SWE median makes value/median overflow;
        round(inf) raises OverflowError and the whole snapshot (and deploy) fails."""
        vals = {"490:ID:SNTL": {"WTEQ": {"2026-12-18": (12.0, 1e-307)}}}
        try:
            out = self.run_build([nrcs_station("490:ID:SNTL"), nrcs_station("978:ID:SNTL")], vals)
        except OverflowError as e:
            self.fail(f"one station's median failed the whole build: {e}")
        self.assertEqual(len(json.loads((out / "stations.json").read_text())), 2)


class _Reason(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(500, "Oops\r::warning title=NRCS::injected annotation")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


class WorkflowLog(unittest.TestCase):
    """Suspicion L-WF: the build_data step has no handler around NRCS errors, so Python prints the HTTPError (with
    the server's raw reason phrase) in the traceback. no_workflow_commands only splits on \\n."""

    def test_raw_carriage_return_reaches_the_log(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), _Reason)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        try:
            snotel_api.get_json(f"http://127.0.0.1:{srv.server_port}/x", tries=1)
        except urllib.error.HTTPError as e:
            text = str(e)
        self.assertIn("\r::warning", text)  # what the uncaught traceback in build_data.py prints
        self.assertIn("\r::warning", no_workflow_commands("x " + text))  # and the helper does not neutralize \r


if __name__ == "__main__":
    unittest.main()

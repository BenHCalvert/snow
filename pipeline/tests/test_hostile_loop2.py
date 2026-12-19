"""Hostile upstream input, loop 2 (H2-3, H2-4, H2-5, H2-6 and the carriage-return suspicion): a bad header, a
per-location error object, or one bad NRCS record fails only what it touches, and upstream text can't start a workflow
command in the Actions log. Specs T5, T6, T13, F9, F11, F12, L4. No network: upstreams are stubbed.
"""
import contextlib
import gzip
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import build_data as bd  # noqa: E402
import build_forecast as bf  # noqa: E402
import metrics  # noqa: E402
import openmeteo as om  # noqa: E402
from guards import no_workflow_commands  # noqa: E402
from test_failure_modes import FAKE_ENGINE, Base, FakeEngine, VClock  # noqa: E402

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
A = {"t": "490:ID:SNTL", "name": "Galena Summit", "st": "ID", "elev": 8790, "lat": 43.87, "lon": -114.71}
B = {"t": "978:ID:SNTL", "name": "Bogus Basin", "st": "ID", "elev": 6340, "lat": 43.76, "lon": -116.1}


def forecast_for(*sts):
    return [{"latitude": s["lat"], "longitude": s["lon"], "hourly": {"time": ["2026-12-19T00:00"]}} for s in sts]


def http429(url, retry_after):
    return urllib.error.HTTPError(url, 429, "Too Many Requests", {"Retry-After": retry_after}, io.BytesIO(b"{}"))


class RetryAfter(Base):
    """H2-3, F9/F12: a negative, NaN, infinite or huge Retry-After fails (at most) that batch; it never escapes as a
    ValueError that takes the whole forecast step down."""

    HOSTILE = ("-1", "nan", "inf", "-inf", "1e308", "")

    def test_hostile_retry_after_fails_only_that_batch(self):
        for value in self.HOSTILE:
            with self.subTest(retry_after=value), \
                    mock.patch.object(om, "fetch_json", lambda op, req, s: (_ for _ in ()).throw(
                        http429(req.full_url, value))):
                out, failed = om.fetch_batched(om.FORECAST_API, [A], lambda c: om.forecast_query(c, ["gfs_seamless"]),
                                               om.Budget(seconds=60), 20, log=lambda m: None, sleep=time.sleep)
                self.assertIn(A["t"], failed)

    def test_hostile_retry_after_never_sleeps_badly(self):
        for value in self.HOSTILE:
            with self.subTest(retry_after=value):
                wait = om._retry_after(http429("u", value))
                self.assertTrue(wait is None or 0 <= wait < float("inf"), wait)

    def test_hostile_retry_after_on_history_still_builds_the_forecast(self):
        """F11: history down -> prior weights (or yesterday's history); the forecast is still built."""
        self.stations([A, B])
        self.trust_ledger(NOW)
        vc = VClock()
        real_budget, real_get = om.Budget, om.get

        def sleep(s):  # as strict as time.sleep, on the virtual clock
            if not 0 <= s < float("inf"):
                raise ValueError(f"sleep length {s}")
            vc.sleep(s)

        def fetch_json(opener, request, seconds):
            if "previous-runs" in request.full_url:
                raise http429(request.full_url, "-1")
            return forecast_for(A, B)
        with mock.patch.object(om, "fetch_json", fetch_json), FakeEngine("ok"), \
                mock.patch.object(om, "Budget", lambda **kw: real_budget(**kw, clock=vc.clock, sleep=sleep)), \
                mock.patch.object(om, "get", lambda u, q, b, **kw: real_get(u, q, b, **{**kw, "sleep": sleep})):
            status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, {"obs": lambda: {}})
        self.assertEqual(status, "ok")


class HistoryErrorObjects(Base):
    """H2-4, F11: a per-location {"error": true} inside a 200 history answer is a failed station for that run: it isn't
    cached as the day's history, the station uses yesterday's history, and it is retried later that day."""

    def test_error_object_is_not_kept_as_history(self):
        self.stations([A])
        yday = (NOW.date() - timedelta(days=1)).isoformat()
        self.trust_ledger(NOW)
        yesterday_hist = {"hourly": {"time": ["2026-11-01T00:00"]}, "latitude": A["lat"], "longitude": A["lon"]}
        (self.cache / f"history-{yday}.json.gz").write_bytes(gzip.compress(json.dumps({A["t"]: yesterday_hist}).encode()))
        calls = []

        def history():
            calls.append(1)
            return {A["t"]: {"error": True, "reason": "temporary"}}, {}

        captured = self.dir / "input.json"
        for hours in (0, 3):  # two scheduled runs on the same UTC day
            with FakeEngine("ok", capture=captured):
                bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW + timedelta(hours=hours),
                         {"forecast": lambda: ({A["t"]: forecast_for(A)[0]}, {}), "history": history,
                          "obs": lambda: {}})
            sent = json.loads(captured.read_text())["stations"][0]["history"]
            self.assertEqual(sent, yesterday_hist, f"run at +{hours} h: the engine got {sent}")
        self.assertEqual(len(calls), bf.HISTORY_TRIES_PER_DAY, "a failed station's history is retried that day")
        self.assertFalse((self.cache / f"history-{NOW.date()}.json.gz").exists(), "nothing usable to cache")


def nrcs_station(t, **kw):
    return {"stationTriplet": t, "stateCode": t.split(":")[1], "name": "X", "latitude": 44.0, "longitude": -115.0,
            "elevation": 7000, **kw}


class NrcsRecords(unittest.TestCase):
    """H2-5, H2-6, T5/T6: one bad NRCS record is skipped or treated as missing; it never fails the whole snapshot."""

    def run_build(self, sts, values=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = pathlib.Path(tmp.name)
        vals = values or {}
        with mock.patch.object(bd, "stations", lambda st: [s for s in sts if s["stateCode"] == st]), \
                mock.patch.object(bd, "daily", lambda b, *a, **k: {t: vals.get(t, {}) for t in b}), \
                contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            bd.build(out, ["ID"], now=NOW)
        return out, json.loads((out / "stations.json").read_text())

    def test_overlong_triplet_is_skipped_not_fatal(self):
        _, recs = self.run_build([nrcs_station("490:ID:SNTL"), nrcs_station("1" * 300 + ":ID:SNTL")])
        self.assertEqual([r["t"] for r in recs], ["490:ID:SNTL"])

    def test_triplet_ids_are_short_ascii_numbers(self):  # the engine's valid_triplet: 1 to 10 ASCII digits
        self.assertTrue(metrics.valid_triplet("1234567890:ID:SNTL"))
        for bad in ("12345678901:ID:SNTL", "\u0661\u0662:ID:SNTL", ":ID:SNTL"):
            self.assertFalse(metrics.valid_triplet(bad), bad)

    def test_tiny_median_is_not_fatal(self):
        vals = {"490:ID:SNTL": {"WTEQ": {"2026-12-18": (12.0, 1e-307)}}}
        _, recs = self.run_build([nrcs_station("490:ID:SNTL"), nrcs_station("978:ID:SNTL")], vals)
        self.assertEqual(len(recs), 2)
        self.assertIsNone(recs[0]["pctMed"])

    def test_pct_of_median_never_overflows(self):
        for median in (1e-307, 5e-324):
            self.assertIsNone(metrics.pct_of_median(12.0, median))

    def test_future_dated_reading_is_not_published_as_current(self):
        vals = {"490:ID:SNTL": {"SNWD": {"2026-12-18": (40, None), "2099-01-01": (500, None)},
                                "WTEQ": {"2026-12-18": (10, 12), "2027-03-01": (99, 12)}}}
        out, recs = self.run_build([nrcs_station("490:ID:SNTL")], vals)
        self.assertEqual((recs[0]["depth"], recs[0]["swe"], recs[0]["asof"]), (40, 10, "2026-12-18"))
        series = json.loads((out / "series" / "490_ID.json").read_text())
        self.assertNotIn(500, series["cur"]["depth"])
        self.assertNotIn(99, series["cur"]["swe"])


class WorkflowLog(unittest.TestCase):
    """L4 and the carriage-return suspicion: GitHub may treat a bare CR as a line break, so upstream text with
    "\\r::command" must not reach the Actions log as a line that starts with "::"."""

    @staticmethod
    def lines(text):
        return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    def test_carriage_returns_cannot_start_a_workflow_command(self):
        for text in ("x\r::warning title=NRCS::injected", "x\r\n::add-mask::y", "x\r  ##[error]fake", "\r::error::z"):
            safe = no_workflow_commands(text)
            self.assertFalse([ln for ln in self.lines(safe) if ln.lstrip().startswith(("::", "##["))], repr(safe))

    def test_a_failing_snapshot_logs_upstream_text_safely_and_fails_the_step(self):
        def stations(st):
            raise urllib.error.HTTPError("https://nrcs", 500, "Oops\r::warning title=NRCS::injected annotation",
                                         {}, io.BytesIO(b""))
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(bd, "stations", stations), mock.patch.object(sys, "argv", ["build_data.py"]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                bd.main()
        self.assertNotEqual(cm.exception.code, 0, "an NRCS failure still fails the step (F1)")
        logged = out.getvalue() + err.getvalue()
        self.assertIn("injected annotation", logged, "the error is still logged")
        self.assertFalse([ln for ln in self.lines(logged) if ln.lstrip().startswith(("::", "##["))], logged)


if __name__ == "__main__":
    unittest.main()

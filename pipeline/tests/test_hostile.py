"""Malformed or malicious Open-Meteo responses in the forecast step (specs T9, T11, T13, T18, F12, F17, F40; loop-1
rulings on L5). No network: upstreams are stubbed, and the engine is the real one when built.
"""
import gzip
import io
import json
import pathlib
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_forecast as bf  # noqa: E402
import openmeteo as om  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
ENGINE = next((p for p in (ROOT / "engine/target/release/snow-engine", ROOT / "engine/target/debug/snow-engine")
               if p.exists()), None)
MODELS = ["ecmwf_ifs025", "gfs_seamless"]
GOOD = {"t": "490:ID:SNTL", "name": "Galena Summit", "st": "ID", "elev": 8790, "lat": 43.87, "lon": -114.71,
        "dDepth3": 2.0}
OTHER = {**GOOD, "t": "978:ID:SNTL", "name": "Bogus Basin", "lat": 43.76, "lon": -116.1}


def strict_json(text):
    """Parse like a browser's JSON.parse: NaN / Infinity / -Infinity are syntax errors."""
    def bad(tok):
        raise ValueError(f"not valid JSON: {tok}")
    return json.loads(text, parse_constant=bad)


def body(obj):
    return io.BytesIO(obj if isinstance(obj, bytes) else json.dumps(obj).encode())


class Client(unittest.TestCase):
    """openmeteo.get / fetch_batched against hostile responses."""

    def batched(self, stations, answer):
        lines = []
        out, failed = om.fetch_batched("http://x", stations, lambda c: om.forecast_query(c, MODELS), om.Budget(), 20,
                                       log=lambda m: lines.extend(m.splitlines()), opener=answer,
                                       sleep=lambda s: None)
        return out, failed, lines

    def test_out_of_range_numbers_read_as_missing(self):  # H2 (T9 "finite numbers")
        raw = b'[{"latitude": 43.87, "longitude": -114.71, "hourly": {"x": [1e999, NaN, -Infinity, 0.5]}}]'
        out, _, _ = self.batched([GOOD], lambda req, timeout=None: body(raw))
        self.assertEqual(out[GOOD["t"]]["hourly"]["x"], [None, None, None, 0.5])

    def test_responses_are_matched_to_the_station_they_describe(self):  # L5
        swapped = [{"latitude": 43.76, "longitude": -116.1}, {"latitude": 43.87, "longitude": -114.71}]
        out, failed, _ = self.batched([GOOD, OTHER], lambda req, timeout=None: body(swapped))
        self.assertEqual(out, {}, "a station was given another station's forecast")
        self.assertEqual(sorted(failed), sorted([GOOD["t"], OTHER["t"]]))

    def test_grid_snapping_is_not_a_mismatch(self):  # L5: Open-Meteo snaps to its grid (0.5 degree tolerance)
        snapped = [{"latitude": 43.85, "longitude": -114.69}]
        out, _, _ = self.batched([GOOD], lambda req, timeout=None: body(snapped))
        self.assertIn(GOOD["t"], out)

    def test_error_text_is_bounded(self):  # M4, T11
        reason = "lorem ipsum " * 100_000

        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, body({"error": True, "reason": reason}))
        _, failed, _ = self.batched([GOOD], opener)
        self.assertLessEqual(len(failed[GOOD["t"]]), 200)

    def test_per_location_error_text_is_bounded(self):  # M4: an error object inside a 200 response
        out, _, _ = self.batched([GOOD], lambda req, timeout=None: body([{"error": True, "reason": "x" * 10_000}]))
        self.assertLessEqual(len(out[GOOD["t"]]["reason"]), 200)

    def test_upstream_text_cannot_start_a_workflow_command(self):  # L4
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, body(
                {"error": True, "reason": "bad\n::error title=Deploy blocked::Rotate your secrets"}))
        _, _, lines = self.batched([GOOD], opener)
        self.assertTrue(lines)
        self.assertFalse([ln for ln in lines if ln.lstrip().startswith("::")], lines)

    def test_the_step_log_cannot_start_a_workflow_command(self):  # L4: engine stderr echoes upstream text
        printed = io.StringIO()
        saved, sys.stderr = sys.stderr, printed
        try:
            bf.log("forecast: 1 stations\n  failed 490:ID:SNTL: x\n::add-mask::secret\n  ##[error]fake")
        finally:
            sys.stderr = saved
        self.assertFalse([ln for ln in printed.getvalue().splitlines() if ln.lstrip().startswith(("::", "##["))])


@unittest.skipIf(ENGINE is None, "engine not built (cargo build --release in engine/)")
class Forecast(unittest.TestCase):
    NOW = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = pathlib.Path(self.tmp.name) / "data"
        self.cache = pathlib.Path(self.tmp.name) / "cache"
        self.out.mkdir()
        self.cache.mkdir()  # today's call ledger, as the Action's cache restores it (a run without one fetches no history)
        (self.cache / "ledger.json").write_text(json.dumps({"day": self.NOW.date().isoformat(), "calls": 0,
                                                            "history_tries": 0}))
        (self.out / "stations.json").write_text(json.dumps([GOOD, OTHER]))
        self._log, bf.log = bf.log, lambda m: None

    def tearDown(self):
        bf.log = self._log
        self.tmp.cleanup()

    def forecast(self):
        start = datetime(2026, 12, 17, tzinfo=timezone.utc)
        times = [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(216)]
        hourly = {"time": times}
        for m in MODELS:
            hourly[f"precipitation_{m}"] = [0.01] * 216
            hourly[f"temperature_2m_{m}"] = [20.0] * 216
        return {"utc_offset_seconds": 0, "hourly": hourly}

    def history(self):
        return {"utc_offset_seconds": 0, "hourly": {"time": ["2026-12-01T00:00"],
                                                     "precipitation_previous_day1_gfs_seamless": [0.1]}}

    def test_one_stations_out_of_range_number_does_not_sink_every_station(self):  # H2/M1 (pipeline side), T18
        bad = self.forecast()
        bad["hourly"]["precipitation_gfs_seamless"][5] = float("inf")
        fetch = {"forecast": lambda: ({GOOD["t"]: self.forecast(), OTHER["t"]: bad}, {}),
                 "history": lambda: ({}, {}), "obs": lambda: {}}
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, fetch), "ok")
        self.assertEqual(sorted(json.loads((self.out / "forecast.json").read_text())["sites"]),
                         sorted([GOOD["t"], OTHER["t"]]))

    def test_cached_history_is_strict_json(self):  # M2, T13/F17: nothing non-finite is kept for the rest of the day
        poisoned = self.history()
        poisoned["hourly"]["precipitation_previous_day1_gfs_seamless"] = [float("inf")]
        fetch = {"forecast": lambda: ({GOOD["t"]: self.forecast(), OTHER["t"]: self.forecast()}, {}),
                 "history": lambda: ({GOOD["t"]: self.history(), OTHER["t"]: poisoned}, {}), "obs": lambda: {}}
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, fetch), "ok")
        saved = gzip.decompress((self.cache / f"history-{self.NOW.date()}.json.gz").read_bytes()).decode()
        strict_json(saved)
        later = self.NOW + timedelta(hours=3)
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, later, fetch), "ok")

    def test_upstream_error_text_is_bounded_in_the_published_index(self):  # M4, T11, P4
        reason = "HTTP 400: " + "lorem ipsum " * 100_000
        fetch = {"forecast": lambda: ({GOOD["t"]: self.forecast()}, {OTHER["t"]: reason}),
                 "history": lambda: ({}, {}), "obs": lambda: {}}
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, fetch), "ok")
        index = strict_json((self.out / "forecast.json").read_text())
        self.assertLessEqual(len(json.dumps(index["failed"])), 400)


if __name__ == "__main__":
    unittest.main()

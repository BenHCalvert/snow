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
STATION = {"t": "490:ID:SNTL", "name": "Galena Summit", "st": "ID", "elev": 8790, "lat": 43.87, "lon": -114.71,
           "dDepth3": 2.0}


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class Weights(unittest.TestCase):
    def test_call_weight_counts_variables_and_days(self):
        self.assertEqual(om.call_weight(1, 4, 7), 1)
        self.assertEqual(om.call_weight(10, 16, 9), 16)
        self.assertAlmostEqual(om.call_weight(5, 48, 62), 5 * 4.8 * 62 / 14)

    def test_query_weight_reads_the_query(self):
        q = om.forecast_query([STATION] * 20, ["a"] * 8)
        self.assertAlmostEqual(om.query_weight(q), 20 * 4.0)  # 5 variables x 8 models
        h = om.history_query([STATION] * 5, ["a"] * 8, "2026-10-17", "2026-12-17")
        self.assertAlmostEqual(om.query_weight(h), 5 * 4.8 * 62 / 14)


class Queries(unittest.TestCase):
    def test_forecast_query(self):
        q = om.forecast_query([STATION, {**STATION, "lat": 43.76, "lon": -116.1, "elev": 6370}], MODELS)
        self.assertEqual(q["latitude"], "43.8700,43.7600")
        self.assertEqual(q["elevation"], "2679,1942")  # meters, so Open-Meteo downscales temperature
        self.assertEqual(q["models"], "ecmwf_ifs025,gfs_seamless")
        self.assertEqual((q["timezone"], q["past_days"], q["forecast_days"]), ("GMT", 1, 8))
        self.assertEqual((q["temperature_unit"], q["precipitation_unit"]), ("fahrenheit", "inch"))
        self.assertEqual(q["hourly"], "precipitation,temperature_2m,wind_speed_10m,wind_gusts_10m,wind_direction_10m")
        self.assertEqual(q["wind_speed_unit"], "mph")

    def test_daily_call_budget_stays_well_inside_the_free_tier(self):
        sts = [STATION] * 87
        forecast = om.query_weight(om.forecast_query(sts, ["a"] * 8)) * 8  # 8 scheduled runs a day
        history = om.query_weight(om.history_query(sts, ["a"] * 8, "2026-10-17", "2026-12-17"))  # once a day
        self.assertLess(forecast + history, 6000)  # free tier: 10,000 a day

    def test_history_query_asks_for_each_lead(self):
        q = om.history_query([STATION], MODELS, "2026-10-17", "2026-12-17", leads=3)
        self.assertEqual(q["hourly"], "precipitation_previous_day1,precipitation_previous_day2,"
                                      "precipitation_previous_day3,temperature_2m_previous_day1")
        self.assertEqual((q["start_date"], q["end_date"]), ("2026-10-17", "2026-12-17"))

    def test_history_window_covers_every_graded_local_day(self):
        start, end = bf.history_window(datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc))
        self.assertEqual((start, end), ("2026-10-18", "2026-12-18"))

    def test_only_configured_states_with_an_elevation(self):
        sts = [STATION, {**STATION, "t": "2:OR:SNTL", "st": "OR"}, {**STATION, "t": "3:ID:SNTL", "elev": 0}]
        self.assertEqual([s["t"] for s in bf.forecast_stations(sts, ["ID"])], ["490:ID:SNTL"])
        self.assertEqual(len(bf.forecast_stations(sts, ["ID", "OR"])), 2)

    def test_standard_time_offsets(self):
        self.assertEqual(bf.std_offset_hours("ID", 43.87, -114.7), -7)
        self.assertEqual(bf.std_offset_hours("ID", 47.4, -116.1), -8)  # panhandle
        self.assertEqual(bf.std_offset_hours("OR", 45.0, -121.7), -8)
        self.assertEqual(bf.std_offset_hours("OR", 44.0, -117.2), -7)
        self.assertEqual(bf.std_offset_hours("UT", 40.6, -111.6), -7)


class Budget(unittest.TestCase):
    def test_waits_when_a_minute_would_run_over(self):
        c = FakeClock()
        b = om.Budget(per_minute=100, clock=c.clock, sleep=c.sleep)
        b.wait_for(60)
        b.wait_for(30)
        self.assertEqual(c.slept, [])
        b.wait_for(30)
        self.assertEqual(c.slept, [60])
        self.assertEqual(b.total, 120)

    def test_a_single_oversized_request_still_goes(self):
        c = FakeClock()
        b = om.Budget(per_minute=10, clock=c.clock, sleep=c.sleep)
        b.wait_for(50)
        self.assertEqual(c.slept, [])


def http_error(code, reason):
    return urllib.error.HTTPError("u", code, "err", {}, io.BytesIO(json.dumps({"error": True, "reason": reason}).encode()))


class Opener:
    """Fake urlopen: pops one outcome per call (an exception to raise, or a body to return)."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.urls = []

    def __call__(self, req, timeout=None):
        self.urls.append(req.full_url)
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return io.BytesIO(json.dumps(o).encode())


class Get(unittest.TestCase):
    def setUp(self):
        self.c = FakeClock()
        self.budget = om.Budget(clock=self.c.clock, sleep=self.c.sleep)
        self.q = om.forecast_query([STATION], MODELS)

    def test_single_location_object_becomes_a_list(self):
        res = om.get("https://x", self.q, self.budget, opener=Opener({"hourly": {}}), sleep=self.c.sleep)
        self.assertEqual(res, [{"hourly": {}}])

    def test_retries_transient_errors_with_backoff(self):
        op = Opener(TimeoutError("slow"), http_error(502, ""), [{"a": 1}])
        res = om.get("https://x", self.q, self.budget, opener=op, sleep=self.c.sleep, backoff=5)
        self.assertEqual(res, [{"a": 1}])
        self.assertEqual(self.c.slept, [5, 15])

    def test_waits_out_a_minutely_limit(self):
        op = Opener(http_error(429, "Minutely API request limit exceeded"), [{}])
        om.get("https://x", self.q, self.budget, opener=op, sleep=self.c.sleep, backoff=5)
        self.assertEqual(self.c.slept, [60, 5])

    def test_daily_limit_is_not_retried(self):
        op = Opener(http_error(429, "Daily API request limit exceeded. Please try again tomorrow."))
        with self.assertRaisesRegex(om.OpenMeteoError, "Daily API request limit"):
            om.get("https://x", self.q, self.budget, opener=op, sleep=self.c.sleep)
        self.assertEqual(len(op.urls), 1)

    def test_gives_up_after_the_last_try(self):
        op = Opener(*[TimeoutError("slow")] * 3)
        with self.assertRaisesRegex(om.OpenMeteoError, "TimeoutError"):
            om.get("https://x", self.q, self.budget, opener=op, sleep=self.c.sleep, tries=3)


class FetchBatched(unittest.TestCase):
    def test_batches_and_maps_responses_in_order(self):
        sts = [{**STATION, "t": f"{i}:ID:SNTL"} for i in range(5)]
        op = Opener([{"i": 0}, {"i": 1}], [{"i": 2}, {"i": 3}], [{"i": 4}])
        c = FakeClock()
        out, failed = om.fetch_batched("https://x", sts, lambda b: om.forecast_query(b, MODELS),
                                       om.Budget(clock=c.clock, sleep=c.sleep), 2, log=lambda m: None,
                                       opener=op, sleep=c.sleep)
        self.assertEqual(failed, {})
        self.assertEqual(out["3:ID:SNTL"], {"i": 3})
        self.assertIn("latitude=43.8700%2C43.8700", op.urls[0])

    def test_daily_limit_fails_the_rest_without_calling(self):
        sts = [{**STATION, "t": f"{i}:ID:SNTL"} for i in range(5)]
        op = Opener([{}, {}], http_error(429, "Daily API request limit exceeded"))
        c = FakeClock()
        out, failed = om.fetch_batched("https://x", sts, lambda b: om.forecast_query(b, MODELS),
                                       om.Budget(clock=c.clock, sleep=c.sleep), 2, log=lambda m: None,
                                       opener=op, sleep=c.sleep)
        self.assertEqual(sorted(out), ["0:ID:SNTL", "1:ID:SNTL"])
        self.assertEqual(len(failed), 3)
        self.assertEqual(len(op.urls), 2)

    def test_a_short_response_fails_the_batch(self):
        op = Opener([{}])
        c = FakeClock()
        out, failed = om.fetch_batched("https://x", [STATION, {**STATION, "t": "2:ID:SNTL"}],
                                       lambda b: om.forecast_query(b, MODELS), om.Budget(clock=c.clock, sleep=c.sleep),
                                       2, log=lambda m: None, opener=op, sleep=c.sleep, tries=1)
        self.assertEqual(out, {})
        self.assertIn("expected 2", failed["2:ID:SNTL"])


def om_forecast(now):
    """Minimal Open-Meteo forecast response: two models, light snow every hour, 20°F."""
    start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=1)
    times = [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(216)]
    hourly = {"time": times}
    for m in MODELS:
        hourly[f"precipitation_{m}"] = [0.01] * 216
        hourly[f"temperature_2m_{m}"] = [20.0] * 216
    return {"utc_offset_seconds": 0, "hourly": hourly}


@unittest.skipIf(ENGINE is None, "engine not built (cargo build --release in engine/)")
class Build(unittest.TestCase):
    NOW = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = pathlib.Path(self.tmp.name) / "data"
        self.cache = pathlib.Path(self.tmp.name) / "cache"
        self.out.mkdir()
        self.cache.mkdir()  # today's call ledger, as the Action's cache restores it (a run without one fetches no history)
        (self.cache / "ledger.json").write_text(json.dumps({"day": self.NOW.date().isoformat(), "calls": 0,
                                                            "history_tries": 0}))
        (self.out / "stations.json").write_text(json.dumps([STATION, {**STATION, "t": "1:OR:SNTL", "st": "OR"}]))
        self.calls = []
        self._log, bf.log = bf.log, lambda m: None

    def tearDown(self):
        bf.log = self._log
        self.tmp.cleanup()

    def fetch(self, forecast=True, history=True):
        def fc():
            self.calls.append("forecast")
            return ({STATION["t"]: om_forecast(self.NOW)}, {}) if forecast else ({}, {STATION["t"]: "Daily limit"})

        def hist():
            self.calls.append("history")
            return ({STATION["t"]: {"utc_offset_seconds": 0, "hourly": {"time": ["2026-12-01T00:00"]}}}, {}) \
                if history else ({}, {STATION["t"]: "down"})

        return {"forecast": fc, "history": hist, "obs": lambda: {}}

    def index(self):
        return json.loads((self.out / "forecast.json").read_text())

    def test_builds_idaho_and_caches_history_for_the_day(self):
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch()), "ok")
        idx = self.index()
        self.assertEqual(idx["status"], "ok")
        self.assertEqual(list(idx["sites"]), ["490:ID:SNTL"])  # Oregon is out of scope for now
        self.assertTrue((self.out / "forecast" / "490_ID.json").exists())
        self.assertFalse((self.cache / "engine-input.json").exists())
        # Later the same day: history comes from the cache.
        self.calls.clear()
        bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW + timedelta(hours=3), self.fetch())
        self.assertEqual(self.calls, ["forecast"])

    def test_open_meteo_down_with_no_previous_build_is_unavailable(self):
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch(forecast=False)),
                         "unavailable")
        self.assertEqual(self.index()["status"], "unavailable")
        self.assertIn("Daily limit", self.index()["reason"])

    def test_open_meteo_down_republishes_a_recent_build_as_stale(self):
        bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch())
        later = self.NOW + timedelta(hours=6)
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, later, self.fetch(forecast=False)), "stale")
        self.assertEqual(self.index()["status"], "stale")
        self.assertTrue((self.out / "forecast" / "490_ID.json").exists())
        # A day later that build is too old to show.
        much_later = self.NOW + timedelta(hours=30)
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, much_later, self.fetch(forecast=False)),
                         "unavailable")

    def test_history_failure_still_builds_with_priors(self):
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch(history=False)), "ok")

    def test_missing_engine_is_unavailable_not_a_crash(self):
        self.assertEqual(bf.build(self.out, ["ID"], pathlib.Path("/nope"), self.cache, self.NOW, self.fetch()),
                         "unavailable")


if __name__ == "__main__":
    unittest.main()

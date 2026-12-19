"""Spec audit (docs/review-packet/whole-app/specs.md). Tests named `test_contradiction_*` encode a spec item the code
at 46ea647 does not meet, so they FAIL there; the rest encode items that held up.

    python3 -m unittest pipeline/tests/test_spec_audit.py -v
"""
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_data as bd  # noqa: E402
import build_forecast as bf  # noqa: E402
import metrics  # noqa: E402
import openmeteo as om  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
ENGINE = next((p for p in (ROOT / "engine/target/release/snow-engine", ROOT / "engine/target/debug/snow-engine")
               if p.exists()), None)
MODELS = ["ecmwf_ifs025", "gfs_seamless"]
ALL_MODELS = ["ncep_hrrr_conus", "ncep_rrfs_conus", "ncep_nbm_conus", "ecmwf_ifs025", "ecmwf_aifs025_single",
              "gfs_seamless", "icon_seamless", "gem_seamless"]
A = {"t": "490:ID:SNTL", "name": "Galena Summit", "st": "ID", "elev": 8790, "lat": 43.87, "lon": -114.71, "dDepth3": 2.0}
B = {**A, "t": "312:ID:SNTL", "name": "Bogus Basin", "lat": 43.76, "lon": -116.1, "elev": 6370}
IDAHO_STATIONS = 87  # DECISIONS.md:120 "87 stations"
RUNS_PER_DAY = 8  # deploy.yml:7 "17 */3 * * *"


def om_forecast(now):
    start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=1)
    times = [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(216)]
    hourly = {"time": times}
    for m in MODELS:
        hourly[f"precipitation_{m}"] = [0.01] * 216
        hourly[f"temperature_2m_{m}"] = [20.0] * 216
    return {"utc_offset_seconds": 0, "hourly": hourly}


HISTORY = {"utc_offset_seconds": 0, "hourly": {"time": ["2026-12-01T00:00"]}}


# ------------------------------------------------------------------------------------------------ P12 / P13 / Q2

class CallBudget(unittest.TestCase):
    """DECISIONS.md:113 "About 3,000 calls a day"; DECISIONS.md:146 "(~2,800 a day for Idaho)"; build_forecast.py:159
    "~2,800 a day at 8 runs". Interim ruling Q2: total under 10,000/day INCLUDING the cache-miss case."""

    def per_run_forecast(self):
        sts = [A] * IDAHO_STATIONS
        return sum(om.query_weight(om.forecast_query(sts[i:i + bf.FORECAST_BATCH], ALL_MODELS))
                   for i in range(0, len(sts), bf.FORECAST_BATCH))

    def per_fetch_history(self):
        sts = [A] * IDAHO_STATIONS
        start, end = bf.history_window(datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc))
        return sum(om.query_weight(om.history_query(sts[i:i + bf.HISTORY_BATCH], ALL_MODELS, start, end))
                   for i in range(0, len(sts), bf.HISTORY_BATCH))

    def test_p14_history_is_about_21_calls_per_station(self):
        self.assertAlmostEqual(self.per_fetch_history() / IDAHO_STATIONS, 21.3, delta=0.5)

    def test_p12_steady_state_is_under_the_free_tier(self):
        self.assertLess(self.per_run_forecast() * RUNS_PER_DAY + self.per_fetch_history(), 10_000)

    def test_contradiction_p13_steady_state_matches_the_documented_2800_to_3000(self):
        total = self.per_run_forecast() * RUNS_PER_DAY + self.per_fetch_history()
        self.assertLessEqual(total, 3_000, f"code arithmetic: {total:.0f} Open-Meteo calls/day before push/manual runs")

    def test_contradiction_q2_cache_miss_day_stays_under_10000(self):
        # actions/cache only saves when the job succeeds (deploy.yml:76-80); a day of failing jobs refetches history
        # on every run.
        total = (self.per_run_forecast() + self.per_fetch_history()) * RUNS_PER_DAY
        self.assertLess(total, 10_000, f"cache-miss day: {total:.0f} calls")


# ------------------------------------------------------------------------------------------------ F11 / F13 / F15

@unittest.skipIf(ENGINE is None, "engine not built")
class Fallbacks(unittest.TestCase):
    NOW = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.out = self.dir / "data"
        self.cache = self.dir / "cache"
        self.out.mkdir()
        (self.out / "stations.json").write_text(json.dumps([A, B]))
        self._log, bf.log = bf.log, lambda m: None
        self._run = bf.subprocess.run
        self.inputs = []

        def spy(args, **kw):
            if len(args) > 1 and args[1] == "build":
                self.inputs.append(json.loads(pathlib.Path(args[3]).read_text()))
            return self._run(args, **kw)
        bf.subprocess.run = spy

    def tearDown(self):
        bf.log = self._log
        bf.subprocess.run = self._run
        self.tmp.cleanup()

    def fetch(self, now, hist_ok=(A["t"], B["t"])):
        def fc():
            return {s["t"]: om_forecast(now) for s in (A, B)}, {}

        def hist():
            ok = {t: HISTORY for t in hist_ok}
            bad = {s["t"]: "HTTP 502" for s in (A, B) if s["t"] not in hist_ok}
            return ok, bad
        return {"forecast": fc, "history": hist, "obs": lambda: {}}

    def test_f39_last_good_republished_as_stale_within_24h(self):
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch(self.NOW)), "ok")
        down = {"forecast": lambda: ({}, {A["t"]: "down", B["t"]: "down"}), "obs": lambda: {}}
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW + timedelta(hours=23), down), "stale")
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW + timedelta(hours=25), down),
                         "unavailable")

    def test_contradiction_f11_partial_history_failure_uses_yesterdays_history(self):
        # build_forecast.py:337-340 "Yesterday's history is still a fine record of skill; better than priors alone."
        bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch(self.NOW))
        tomorrow = self.NOW + timedelta(days=1)
        bf.build(self.out, ["ID"], ENGINE, self.cache, tomorrow, self.fetch(tomorrow, hist_ok=(A["t"],)))
        sent = {s["t"]: s for s in self.inputs[-1]["stations"]}
        self.assertIsNotNone(sent[A["t"]]["history"])
        self.assertIsNotNone(sent[B["t"]]["history"], "B's history was in yesterday's cache but the engine got none")

    def test_contradiction_zero_station_build_is_not_ok(self):
        # Orchestrator ruling (loop 1): "a build with 0 stations ... never publish it as `ok` and never promote it to
        # last-good." Every forecast response is unusable, so the engine builds 0 stations and exits 0.
        bad = {"error": True, "reason": "Cannot initialize model"}
        fetch = {"forecast": lambda: ({A["t"]: bad, B["t"]: bad}, {}), "history": lambda: ({}, {}), "obs": lambda: {}}
        status = bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, fetch)
        idx = json.loads((self.out / "forecast.json").read_text())
        self.assertEqual(len(idx.get("sites", {})), 0)
        self.assertNotEqual(status, "ok", "0-station build published as ok")
        self.assertFalse((self.cache / "last-good").exists(), "0-station build promoted to last-good")

    def test_contradiction_f13_engine_models_failure_tries_last_good_first(self):
        # build_forecast.py:156-157 "If Open-Meteo or the engine fails, it republishes the last good forecast (if
        # under a day old) marked stale"; interim ruling Q6.
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch(self.NOW)), "ok")
        broken = self.dir / "broken-engine"
        broken.write_text("#!/bin/sh\nexit 1\n")
        broken.chmod(0o755)
        later = self.NOW + timedelta(hours=3)
        self.assertEqual(bf.build(self.out, ["ID"], broken, self.cache, later, self.fetch(later)), "stale")

    def test_contradiction_f15_engine_hang_falls_back_without_failing(self):
        # specs F15; README.md:97-98 "... or marks the forecast unavailable without failing the deploy."
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch(self.NOW)), "ok")
        real = bf.subprocess.run

        def hang(args, **kw):
            if args[1] == "build":
                raise subprocess.TimeoutExpired(args, kw.get("timeout"))
            return real(args, **kw)
        bf.subprocess.run = hang
        later = self.NOW + timedelta(hours=3)
        try:
            status = bf.build(self.out, ["ID"], ENGINE, self.cache, later, self.fetch(later))
        except subprocess.TimeoutExpired as e:
            self.fail(f"build raised {e!r}; the Action step fails and the deploy with it")
        self.assertIn(status, ("stale", "unavailable"))


# ------------------------------------------------------------------------------------------------ C37 / C53 / Q4

class Stale(unittest.TestCase):
    def test_c37_code_rule_is_more_than_two_calendar_days(self):
        today = date(2026, 12, 18)
        self.assertFalse(metrics.is_stale("2026-12-16", today))
        self.assertTrue(metrics.is_stale("2026-12-15", today))
        self.assertTrue(metrics.is_stale(None, today))

    def test_contradiction_c37_doc_says_two_or_more_days(self):
        # DECISIONS.md:37, PRODUCT.md:43, App.tsx:193 "haven't reported in 2+ days". Ruling Q4: keep `> 2`; doc fix.
        self.assertTrue(metrics.is_stale("2026-12-16", date(2026, 12, 18)))

    def test_contradiction_c37_snapshot_judges_staleness_by_the_utc_date(self):
        # build_data.py:76 `today = date.today()` runs on a UTC GitHub runner. At 01:17 UTC Dec 19 (the 01:17 run;
        # 6:17 PM MST Dec 18) a station last reported Dec 16 local is 2 days old in its own time zone, so `> 2`
        # says not stale (live.ts:100 with the browser's local date agrees), but the snapshot fades it.
        class RunnerDate(date):
            @classmethod
            def today(cls):
                return date(2026, 12, 19)

        st = {"stationTriplet": "490:ID:SNTL", "name": "Galena Summit", "stateCode": "ID", "elevation": 8790,
              "latitude": 43.87, "longitude": -114.71}
        data = {"490:ID:SNTL": {"SNWD": {"2026-12-16": (50, None)}, "WTEQ": {"2026-12-16": (12.0, 10.0)}}}
        saved = bd.date, bd.stations, bd.daily
        bd.date, bd.stations, bd.daily = RunnerDate, (lambda s: [st]), (lambda *a, **k: data)
        try:
            with tempfile.TemporaryDirectory() as d:
                bd.build(pathlib.Path(d), ["ID"])
                rec = json.loads((pathlib.Path(d) / "stations.json").read_text())[0]
        finally:
            bd.date, bd.stations, bd.daily = saved
        self.assertFalse(rec["stale"], "station faded a day early because the runner's date is UTC")


# ------------------------------------------------------------------------------------------------ C60 / % of median

class PctOfMedian(unittest.TestCase):
    def test_pct_of_median(self):
        self.assertEqual(metrics.pct_of_median(12.0, 10.0), 120)
        self.assertIsNone(metrics.pct_of_median(12.0, 0))
        self.assertIsNone(metrics.pct_of_median(None, 10.0))


if __name__ == "__main__":
    unittest.main()

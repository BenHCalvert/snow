"""Loop-2 upstream-good-citizen repros (review only; not product code).

Daily Open-Meteo totals from the scheduled job in cache-failure patterns the existing budget tests don't cover, and
the NRCS request pattern of build_data.py when the data endpoint is down or slow. Reuses the counting fakes in
test_budget.py; nothing here touches a real service. Each test asserts the spec (P12 / ruling Q2: < 10,000
Open-Meteo calls a day INCLUDING cache misses, push and manual runs), so a failing test is a finding.
"""
import io
import json
import pathlib
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
from datetime import timedelta
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_data as bd  # noqa: E402
import snotel_api  # noqa: E402
from test_budget import CRON_RUNS, DAY, LIMIT_DAY, Day, OpenMeteoFake, report  # noqa: E402


class CacheFailurePatterns(unittest.TestCase):
    def test_cache_save_failing_all_day_restores_yesterdays_ledger(self):
        """actions/cache/save fails (a warning, not an error) while restore still works: every run restores the
        last cache saved YESTERDAY. Its ledger is dated yesterday, so load_ledger() resets it to 0 calls and 0
        history tries instead of treating it as unknown (the cold-run cap never applies), and today's history file
        is never kept, so every run refetches the full verification history."""
        fake = OpenMeteoFake()
        d = Day(self, fake)  # warm: the cache holds yesterday's ledger
        yesterday = d.root / "yesterday"
        shutil.copytree(d.cache, yesterday)
        per_run = []
        for t in CRON_RUNS:
            shutil.rmtree(d.cache)
            shutil.copytree(yesterday, d.cache)  # restore = newest SUCCESSFUL save, i.e. yesterday's
            w0 = fake.weight()
            d.run(t)
            per_run.append(round(fake.weight() - w0))
        report("cache save failing all day (restore returns yesterday's cache)",
               [("calls per run", per_run), ("calls/day", f"{fake.weight():.0f}"), ("limit", LIMIT_DAY)])
        self.assertLess(fake.weight(), LIMIT_DAY)

    def test_cache_lost_three_times_in_a_day(self):
        """Intermittent misses cost more than a total outage: each miss is a cold run (<= 1,200) AND the next run
        starts a new ledger with a fresh 8,000 allowance and does the second history try."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        for i, t in enumerate(CRON_RUNS):
            if i in (2, 4, 6):
                d.lose_cache()
            d.run(t)
        report("8 cron runs, cache lost 3 times", [("calls/day", f"{fake.weight():.0f}"), ("limit", LIMIT_DAY)])
        self.assertLess(fake.weight(), LIMIT_DAY)

    def test_cache_service_down_all_day_plus_one_push(self):
        """The docs say "even 8 such runs stay under 10,000"; the workflow also runs on every push and dispatch."""
        fake = OpenMeteoFake()
        d = Day(self, fake, warm=False)
        runs = sorted(CRON_RUNS + [DAY.replace(hour=14, minute=5)])
        for t in runs:
            d.lose_cache()
            d.run(t)
        report("cache service down all day, 8 cron + 1 push", [("runs", len(runs)),
                                                                ("calls/day", f"{fake.weight():.0f}")])
        self.assertLess(fake.weight(), LIMIT_DAY)

    def test_one_cache_miss_on_a_busy_push_day(self):
        """The ledger is what holds many push runs to 8,000 (test_any_number_of_push_runs). One lost cache in the
        middle of a busy day makes the rest of the day start a new ledger at the cold run's spend."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        times = sorted(CRON_RUNS + [DAY.replace(hour=9, minute=0) + timedelta(minutes=5 * n) for n in range(30)])
        for i, t in enumerate(times):
            if i == 20:
                d.lose_cache()
            d.run(t)
        report("8 cron + 30 push runs, cache lost once", [("calls/day", f"{fake.weight():.0f}"),
                                                         ("limit", LIMIT_DAY)])
        self.assertLess(fake.weight(), LIMIT_DAY)


class NrcsDataEndpointDown(unittest.TestCase):
    """build_data.py when /data fails: how many requests, and for how long, with a slow (timing-out) NRCS."""

    PER_STATE = 72  # ~870 active SNTL in the 12 states, as test_budget.py

    def setUp(self):
        self.lock = threading.Lock()
        self.calls = []
        self.virtual_s = 0.0  # summed request time + sleeps per worker thread (4 threads)
        for p in (mock.patch("urllib.request.urlopen", self.urlopen),
                  mock.patch.object(snotel_api.time, "sleep", self.sleep)):
            p.start()
            self.addCleanup(p.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def sleep(self, s):
        with self.lock:
            self.virtual_s += s

    def urlopen(self, req, timeout=None):
        url = req.full_url
        with self.lock:
            self.calls.append(url)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        if "/stations?" in url:
            st = q["stationTriplets"].split(":")[1]
            body = [{"stationTriplet": f"{i}:{st}:SNTL", "name": f"{st}{i}", "stateCode": st, "elevation": 7000,
                     "latitude": 44.0, "longitude": -114.0} for i in range(self.PER_STATE)]
            return io.BytesIO(json.dumps(body).encode())
        with self.lock:
            self.virtual_s += timeout or 0  # a struggling server: every data request runs to the client timeout
        raise TimeoutError("timed out")

    def test_slow_data_endpoint(self):
        with self.assertRaises(Exception):
            bd.build(pathlib.Path(self.tmp.name), snotel_api.WESTERN_STATES)
        data = [c for c in self.calls if "/data?" in c]
        batches = -(-len(snotel_api.WESTERN_STATES) * self.PER_STATE // bd.BATCH)
        wall_min = self.virtual_s / 4 / 60  # 4 worker threads
        report("NRCS /data timing out", [("batches", batches), ("data requests sent", len(data)),
                                         ("approx. wall time (min, 4 threads)", f"{wall_min:.0f}"),
                                         ("job timeout (min)", 45)])
        # Held up: Executor.map cancels the batches not yet started once the first one raises, so a down or slow
        # NRCS sees about 2 rounds of 4 concurrent batches x 4 tries, not all 35 x 4, and the step fails well
        # inside the 45-minute job (F1, F2).
        self.assertLessEqual(len(data), 48)
        self.assertLess(wall_min, 45)


if __name__ == "__main__":
    unittest.main()


class CapReachedMidForecast(unittest.TestCase):
    def test_run_that_hits_the_daily_cap_mid_forecast_replaces_last_good_with_a_partial_forecast(self):
        """Near DAILY_CALLS_CAP the forecast fetch stops part-way (stop=True on the cap), the engine builds the
        stations that got a forecast, and that partial build is published as "ok" and promoted to last-good. Every
        later run that day is over the cap and republishes the partial build."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        statuses = [d.run(CRON_RUNS[0])[0]]
        full = len(json.loads((d.root / "out1" / "forecast.json").read_text())["sites"])
        led = json.loads((d.cache / "ledger.json").read_text())
        led["calls"] = 8_000 - 250  # a busy day: 250 calls left before the cap
        (d.cache / "ledger.json").write_text(json.dumps(led))
        statuses += [d.run(t)[0] for t in CRON_RUNS[1:4]]
        sites = [len(json.loads((d.root / f"out{i}" / "forecast.json").read_text()).get("sites", {}))
                 for i in range(1, 5)]
        last_good = len(json.loads((d.cache / "last-good" / "forecast.json").read_text())["sites"])
        report("daily cap reached mid-forecast", [("statuses", statuses), ("sites published per run", sites),
                                                  ("sites in last-good afterwards", f"{last_good} of {full}")])
        self.assertEqual(last_good, full, "a cap-truncated run replaced the complete last-good forecast")

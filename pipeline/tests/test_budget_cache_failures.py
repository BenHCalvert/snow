"""The Open-Meteo daily budget when the Actions cache misbehaves (spec P12, ruling Q2 and the loop-2 budget ruling:
under 10,000 calls a day INCLUDING cache misses, push and manual runs; a restored ledger from an earlier UTC day is
unknown spend, not 0, unless it was saved within LEDGER_TRUSTED_HOURS, and a run with an unknown ledger must not refetch
the full history). OR-2 decision (a) trusts an earlier day's ledger for 30 hours so history is refetched on the real
cron cadence; the one day that now passes 10,000, the cache save failing all day, is pinned below as a known limit.

Cases from the loop-2 reviews: upstream good citizen (UGC2-1, UGC2-2, UGC2-3), on-call SRE (SRE2-3) and spec auditor
(SA2-2). Every run goes through build_forecast.build() with the counting fake and virtual clock from test_budget.py;
nothing here touches a real service.
"""
import io
import json
import pathlib
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
from datetime import timedelta
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent))
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_data as bd  # noqa: E402
import build_forecast as bf  # noqa: E402
import snotel_api  # noqa: E402
from test_budget import CRON_RUNS, DAY, LIMIT_DAY, Day, OpenMeteoFake, report  # noqa: E402

HISTORY = "previous-runs-api.open-meteo.com"


class CacheFailureDays(unittest.TestCase):
    def assert_under_limit(self, fake, title):
        report(title, [("calls/day", f"{fake.weight():.0f}"), ("limit", LIMIT_DAY)])
        self.assertLess(fake.weight(), LIMIT_DAY)

    def test_cache_save_failing_all_day_restores_yesterdays_ledger(self):  # UGC2-1, SA2-2, OR-2
        """actions/cache/save fails (only a warning) while restore works: every run gets back the cache saved at
        yesterday's last run. That ledger is under LEDGER_TRUSTED_HOURS old all day, so every run takes it for a new
        day and fetches the full history. This is the known limit accepted for OR-2 (decision (a)): the day passes
        10,000, by a bounded amount (8 forecasts and 8 histories, about 17,600; DECISIONS #10 "Known limits"). A
        shorter trust window kept this day cheap but froze verification on the cadence GitHub delivers."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        yesterday = d.root / "yesterday"
        shutil.copytree(d.cache, yesterday)
        statuses = []
        for t in CRON_RUNS:
            shutil.rmtree(d.cache)
            shutil.copytree(yesterday, d.cache)
            statuses.append(d.run(t)[0])
        report("cache save failing all day (restore returns yesterday's cache)",
               [("calls/day", f"{fake.weight():.0f}"), ("limit", LIMIT_DAY)])
        self.assertEqual(fake.count(HISTORY), 18 * len(CRON_RUNS), "every run fetches the full history once")
        self.assertGreater(fake.weight(), LIMIT_DAY)
        self.assertLess(fake.weight(), 18_000, "the accepted cost: one forecast and one history per scheduled run")
        self.assertEqual(set(statuses), {"ok"})

    def test_cache_lost_three_times_in_a_day(self):  # UGC2-2
        fake = OpenMeteoFake()
        d = Day(self, fake)
        for i, t in enumerate(CRON_RUNS):
            if i in (2, 4, 6):
                d.lose_cache()
            d.run(t)
        self.assert_under_limit(fake, "8 cron runs, cache lost 3 times")

    def test_cache_lost_after_a_warm_morning(self):  # SA2-2
        fake = OpenMeteoFake()
        d = Day(self, fake)
        for i, t in enumerate(CRON_RUNS):
            if i in (1, 3, 5):
                d.lose_cache()
            d.run(t)
        self.assert_under_limit(fake, "8 cron runs, cache lost before runs 2, 4, 6")

    def test_cache_service_down_all_day_plus_one_push(self):  # UGC2-2, SRE2-3
        fake = OpenMeteoFake()
        d = Day(self, fake, warm=False)
        statuses = []
        for t in sorted(CRON_RUNS + [DAY.replace(hour=14, minute=5)]):
            d.lose_cache()
            statuses.append(d.run(t)[0])
        self.assert_under_limit(fake, "cache service down all day, 8 cron + 1 push")
        self.assertEqual(set(statuses), {"ok"}, "a run without the cache still publishes a forecast")
        self.assertEqual(fake.count(HISTORY), 0, "a run that can't know today's spend fetches no history")

    def test_cache_service_down_all_day_with_pushes_and_manual_runs(self):  # SA2-2, the realistic worst day
        fake = OpenMeteoFake()
        d = Day(self, fake, warm=False)
        others = [DAY.replace(hour=h, minute=40) for h in (8, 10, 13, 16, 19)]
        for t in sorted(CRON_RUNS + others):
            d.lose_cache()
            d.run(t)
        self.assert_under_limit(fake, "cache never restored, 8 cron + 5 push or manual runs")

    def test_one_cache_miss_on_a_busy_push_day(self):  # UGC2-2
        """The ledger holds many push runs to 8,000; one lost cache mustn't start a fresh 8,000 for the rest of it."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        times = sorted(CRON_RUNS + [DAY.replace(hour=9, minute=0) + timedelta(minutes=5 * n) for n in range(30)])
        statuses = []
        for i, t in enumerate(times):
            if i == 20:
                d.lose_cache()
            statuses.append(d.run(t)[0])
        self.assert_under_limit(fake, "8 cron + 30 push runs, cache lost once")
        self.assertNotIn("unavailable", statuses[:20], "before the loss, runs past the cap republish last-good")

    def test_a_lost_cache_still_leaves_the_days_scheduled_runs_their_forecasts(self):
        """The ledger an untrusted run leaves keeps room for every scheduled run still to come today."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        statuses = []
        for i, t in enumerate(CRON_RUNS):
            if i == 1:
                d.lose_cache()
            statuses.append(d.run(t)[0])
        self.assertEqual(statuses, ["ok"] * len(CRON_RUNS))

    def test_a_dropped_midnight_run_still_fetches_the_days_history(self):  # OR-2
        """GitHub often drops or delays scheduled runs (a median 10.3 h apart in practice). Yesterday's ledger, 6 hours
        old at 03:17, still starts a new day: that run fetches the day's history once and the day stays cheap."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        statuses = [d.run(t)[0] for t in CRON_RUNS[1:]]
        self.assertEqual(set(statuses), {"ok"})
        self.assertEqual(fake.count(HISTORY), 18, "the full history is fetched once, by the day's first run")
        self.assertLess(fake.weight(), LIMIT_DAY)


class LedgerTrust(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = pathlib.Path(self.tmp.name)
        self.now = DAY.replace(hour=0, minute=17)

    def ledger(self, **kw):
        (self.cache / "ledger.json").write_text(json.dumps({"day": "2026-12-18", "calls": 3000, "history_tries": 1,
                                                            **kw}))
        return bf.load_ledger(self.cache, self.now)

    def test_yesterdays_ledger_from_the_last_run_starts_a_new_day(self):
        self.assertEqual(self.ledger(saved=(self.now - timedelta(hours=3)).isoformat()),
                         {"day": "2026-12-19", "calls": 0.0, "history_tries": 0})

    def test_an_older_or_undated_ledger_from_an_earlier_day_is_unknown_spend(self):
        self.assertIsNone(self.ledger(saved=(self.now - timedelta(hours=bf.LEDGER_TRUSTED_HOURS + 1)).isoformat()))
        self.assertIsNone(self.ledger())  # written before ledgers carried the time
        self.assertIsNone(self.ledger(saved="2026-12-18T21:17:00"))  # no time zone
        self.assertIsNone(self.ledger(saved=(self.now + timedelta(hours=2)).isoformat()))  # in the future

    def test_todays_ledger_is_kept(self):
        self.assertEqual(self.ledger(day="2026-12-19"), {"day": "2026-12-19", "calls": 3000.0, "history_tries": 1})

    def test_runs_left_today(self):
        self.assertEqual([bf.runs_left_today(t) for t in CRON_RUNS], [8, 7, 6, 5, 4, 3, 2, 1])
        self.assertEqual(bf.runs_left_today(DAY.replace(hour=23, minute=59)), 1)


class CapReachedMidForecast(unittest.TestCase):
    def test_a_run_the_cap_would_cut_short_keeps_the_complete_last_good(self):  # UGC2-3
        """Near DAILY_CALLS_CAP a run would fetch only part of the forecast and replace the complete last-good one;
        it republishes last-good instead and sends nothing."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        statuses = [d.run(CRON_RUNS[0])[0]]
        full = len(json.loads((d.root / "out1" / "forecast.json").read_text())["sites"])
        led = json.loads((d.cache / "ledger.json").read_text())
        led["calls"] = bf.DAILY_CALLS_CAP - 250  # a busy day: 250 calls left before the cap
        (d.cache / "ledger.json").write_text(json.dumps(led))
        sent = fake.count()
        statuses += [d.run(t)[0] for t in CRON_RUNS[1:4]]
        last_good = len(json.loads((d.cache / "last-good" / "forecast.json").read_text())["sites"])
        self.assertEqual(last_good, full, "a cap-truncated run replaced the complete last-good forecast")
        self.assertEqual(statuses, ["ok", "stale", "stale", "stale"])
        self.assertEqual(fake.count(), sent, "nothing is spent on a forecast that can't be completed")

    def test_retries_that_run_into_the_cap_keep_the_complete_last_good(self):  # UGC2-3
        fake = OpenMeteoFake()
        d = Day(self, fake)
        d.run(CRON_RUNS[0])
        led = json.loads((d.cache / "ledger.json").read_text())
        led["calls"] = bf.DAILY_CALLS_CAP - 400  # room for the forecast, not for the forecast and its retries
        (d.cache / "ledger.json").write_text(json.dumps(led))
        tries = []

        def every_first_try_fails(host, n):
            tries.append(host)
            return urllib.error.URLError("reset") if len(tries) % 2 else None
        fake.fail = every_first_try_fails
        self.assertEqual(d.run(CRON_RUNS[1])[0], "stale")
        self.assertEqual(len(json.loads((d.cache / "last-good" / "forecast.json").read_text())["sites"]), 87)


class NrcsDataEndpointDown(unittest.TestCase):
    """build_data.py when /data times out on every request: the step fails well inside the 45-minute job (F1, F2) and
    NRCS sees a bounded number of requests (P16): once a batch has failed, batches not yet started send nothing, so
    only the (at most 4) batches already in flight use their tries."""

    PER_STATE = 72  # ~870 active SNTL in the 12 states, as test_budget.py

    def setUp(self):
        self.lock = threading.Lock()
        self.calls = []
        self.virtual_s = 0.0  # summed request time + sleeps over the 4 worker threads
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
        with self.assertRaises(Exception), mock.patch("builtins.print"):
            bd.build(pathlib.Path(self.tmp.name), snotel_api.WESTERN_STATES)
        data = [c for c in self.calls if "/data?" in c]
        self.assertLessEqual(len(data), 4 * 4)
        self.assertLess(self.virtual_s / 4 / 60, 45)


if __name__ == "__main__":
    unittest.main()

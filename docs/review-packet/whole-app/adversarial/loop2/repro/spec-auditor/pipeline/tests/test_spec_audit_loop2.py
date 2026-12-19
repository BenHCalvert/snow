"""Spec audit, loop 2: the Open-Meteo daily budget as documented (P12, ruling Q2, DECISIONS #10).

Ruling Q2: "total Open-Meteo calls stay under 10,000/day including the cache-miss case". P12: "< 10,000 calls/day
including history, retries, push and manual runs". DECISIONS #10: "A run that finds no cache can't know the day's
spend, so it may send at most 1,200 calls: even 8 such runs stay under 10,000." build_forecast.py docstring: "even a
day of cache misses stays under the free tier's 10,000".

Reuses the counting Open-Meteo fake and the run harness from test_budget.py. Nothing here touches a real service.
"""
import pathlib
import sys
import unittest
from datetime import timedelta

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from test_budget import CRON_RUNS, DAY, LIMIT_DAY, Day, OpenMeteoFake, report  # noqa: E402


class CacheMissDays(unittest.TestCase):
    def test_a_day_of_cache_misses_with_a_push_and_a_manual_run(self):
        """A day the cache never comes back (cache service outage) and the owner pushes once and runs the workflow
        by hand once: 10 runs, each a cold run held to 1,200 calls."""
        fake = OpenMeteoFake()
        d = Day(self, fake, warm=False)
        runs = CRON_RUNS + [DAY.replace(hour=13, minute=5), DAY.replace(hour=16, minute=40)]
        for t in sorted(runs):
            d.lose_cache()
            d.run(t)
        report("cache never restored, 8 cron + 2 other runs", [("calls/day", f"{fake.weight():.0f}")])
        self.assertLess(fake.weight(), LIMIT_DAY)

    def test_cache_lost_after_a_warm_morning(self):
        """Warm runs early in the day, then the cache is lost three times: each cold run starts a new ledger at 0,
        so the calls already sent today are forgotten and the next warm run refetches the rest of the history."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        for i, t in enumerate(CRON_RUNS):
            if i in (1, 3, 5):
                d.lose_cache()
            d.run(t)
        report("8 cron runs, cache lost before runs 2, 4, 6", [("calls/day", f"{fake.weight():.0f}")])
        self.assertLess(fake.weight(), LIMIT_DAY)


if __name__ == "__main__":
    unittest.main()

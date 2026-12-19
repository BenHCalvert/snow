"""OR-2 (orchestrator, final verification): verification history must be refetched on the cron cadence GitHub delivers.

Scheduled runs of this repo's workflow came a median 10.3 h apart (Nov 22 - Dec 19, 2026, GitHub API; max 26.2 h), and
the first run of 25 of 27 UTC days came more than 5 h after the previous run. When a ledger from an earlier day was
trusted only within 5 h, those days ran "cold": no history fetch all day, grading with the newest cached history
however old, so verification froze. LEDGER_TRUSTED_HOURS now covers the longest gap seen (decision (a), REPORT.md §10).
"""
import pathlib
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).parent))
sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_forecast as bf  # noqa: E402
from test_budget import DAY, Day, OpenMeteoFake  # noqa: E402

HISTORY = "previous-runs-api.open-meteo.com"
YESTERDAYS_LAST_RUN = DAY - timedelta(hours=2, minutes=43)  # 21:17, when Day's warm ledger was saved
MEDIAN_GAP = timedelta(hours=10.3)
LONGEST_GAP = timedelta(hours=26.2)


class HistoryFreezesWithRealCronGaps(unittest.TestCase):
    def test_first_run_of_a_day_10h_after_the_last_run_still_fetches_history(self):
        cache = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cache, True)
        last_run = datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)
        bf.save_ledger(cache, {"day": "2026-12-18", "calls": 4000.0, "history_tries": 1}, last_run)
        first_run_next_day = last_run + MEDIAN_GAP
        ledger = bf.load_ledger(cache, first_run_next_day)
        self.assertIsNotNone(ledger, "the day's first run treats a normal cron gap as unknown spend, so it fetches "
                                     "no history that day; with real gaps this happens almost every day")

    def test_the_longest_gap_seen_is_trusted(self):
        self.assertGreaterEqual(timedelta(hours=bf.LEDGER_TRUSTED_HOURS), LONGEST_GAP)

    def runs_fetching_history(self, times):
        """Runs build() at `times` (the cache restored from the previous run each time) and returns, per UTC day,
        how many runs fetched verification history."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        fetched = {}
        for t in times:
            before = fake.count(HISTORY)
            self.assertEqual(d.run(t)[0], "ok")
            day = t.date().isoformat()
            fetched[day] = fetched.get(day, 0) + (fake.count(HISTORY) > before)
        return fetched

    def test_history_is_refetched_every_day_at_the_median_gap(self):
        times = [YESTERDAYS_LAST_RUN + MEDIAN_GAP * n for n in range(1, 15)]  # about 6 days of runs
        fetched = self.runs_fetching_history(times)
        self.assertEqual(set(fetched.values()), {1}, f"runs that fetched history, per UTC day: {fetched}")

    def test_history_is_refetched_after_the_longest_gap_seen(self):
        fetched = self.runs_fetching_history([YESTERDAYS_LAST_RUN + LONGEST_GAP])
        self.assertEqual(fetched, {"2026-12-19": 1})

    def test_after_a_gap_longer_than_the_trust_window_history_returns_the_next_day(self):
        """Workflow disabled for two days: the first run back can't know today's spend and fetches none, but the
        ledger it leaves is trusted by the next day's first run, so grading is stale for at most that UTC day."""
        back = YESTERDAYS_LAST_RUN + timedelta(hours=bf.LEDGER_TRUSTED_HOURS + 20)
        times = [back + timedelta(hours=3) * n for n in range(8)]
        fetched = self.runs_fetching_history(times)
        days = sorted(fetched)
        self.assertEqual(fetched[days[0]], 0, "the first run back has unknown spend")
        self.assertEqual(fetched[days[-1]], 1, f"runs that fetched history, per UTC day: {fetched}")


if __name__ == "__main__":
    unittest.main()

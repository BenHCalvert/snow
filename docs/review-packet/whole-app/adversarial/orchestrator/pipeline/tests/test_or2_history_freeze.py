"""OR-2 (orchestrator, final verification): with the real cron cadence, history is never refetched.

Scheduled runs of this repo's workflow came a median 10.3 h apart (Nov 22 - Dec 19, 2026, GitHub API), and the first
run of 25 of 27 UTC days came more than 5 h after the previous run. A ledger from an earlier day is trusted only within
LEDGER_TRUSTED_HOURS (5), so those days run "cold": no history fetch all day. The newest cached history is reused
however old, so verification freezes.
"""
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_forecast as bf  # noqa: E402


class HistoryFreezesWithRealCronGaps(unittest.TestCase):
    def test_first_run_of_a_day_10h_after_the_last_run_still_fetches_history(self):
        cache = Path(tempfile.mkdtemp())
        last_run = datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)
        bf.save_ledger(cache, {"day": "2026-12-18", "calls": 4000.0, "history_tries": 1}, last_run)
        first_run_next_day = last_run + timedelta(hours=10.3)  # the median gap between scheduled runs
        ledger = bf.load_ledger(cache, first_run_next_day)
        self.assertIsNotNone(ledger, "the day's first run treats a normal cron gap as unknown spend, so it fetches "
                                     "no history that day; with real gaps this happens almost every day")


if __name__ == "__main__":
    unittest.main()

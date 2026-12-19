"""Perf review loop 2 only: Open-Meteo calls per run and per UTC day through the real build_forecast.build(),
in the cases the review asks about (normal, many runs a day, cache misses, lost cache saves, failing upstreams).

Reuses the counting fake, virtual clock and stand-in engine of tests/test_budget.py, so nothing touches a real
service. Run from pipeline/:  python3 -m unittest bench.bench_calls_day -v   (prints one table per scenario)
"""
import json
import pathlib
import shutil
import sys
import unittest
import urllib.error
from datetime import timedelta

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import build_forecast as bf  # noqa: E402
from tests.test_budget import CRON_RUNS, DAY, Day, OpenMeteoFake, http_error  # noqa: E402

FC, HIST = "api.open-meteo.com", "previous-runs-api.open-meteo.com"
PUSHES = [DAY.replace(hour=h, minute=40) for h in (13, 14, 15)]  # 3 extra runs: 11 a day, like 2026-12-18


def show(title, fake, statuses, slept=None, extra=()):
    ok = sum(1 for _, _, good in fake.requests if good)
    print(f"\n== {title}", file=sys.stderr)
    print(f"   runs {len(statuses)}: {dict((s, statuses.count(s)) for s in sorted(set(statuses)))}", file=sys.stderr)
    print(f"   requests {fake.count()} ({ok} answered); weight forecast {fake.weight(FC):.0f}, history "
          f"{fake.weight(HIST):.0f}, TOTAL {fake.weight():.0f} calls/day", file=sys.stderr)
    if slept is not None:
        print(f"   longest run's client-side waits (virtual clock): {max(slept):.0f} s", file=sys.stderr)
    for line in extra:
        print(f"   {line}", file=sys.stderr)


class Scenarios(unittest.TestCase):
    def day(self, fake, times, warm=True, before=None):
        d = Day(self, fake, warm=warm)
        statuses, slept = [], []
        for i, t in enumerate(times):
            if before:
                before(d, i)
            s, w = d.run(t)
            statuses.append(s)
            slept.append(w)
        return d, statuses, slept

    def test_a_normal_8(self):
        fake = OpenMeteoFake()
        _, st, sl = self.day(fake, CRON_RUNS)
        show("A. 8 cron runs, cache kept", fake, st, sl)

    def test_b_push_heavy_11(self):
        fake = OpenMeteoFake()
        _, st, sl = self.day(fake, sorted(CRON_RUNS + PUSHES))
        show("B. 11 runs (8 cron + 3 push), cache kept", fake, st, sl)

    def test_c_cold_first_run(self):
        fake = OpenMeteoFake()
        _, st, sl = self.day(fake, CRON_RUNS, warm=False)
        show("C. 8 cron runs, day starts with no cache (cold run, then kept)", fake, st, sl)

    def test_d_cache_lost_every_run_11(self):
        fake = OpenMeteoFake()
        _, st, sl = self.day(fake, sorted(CRON_RUNS + PUSHES), warm=False, before=lambda d, i: d.lose_cache())
        show("D. 11 runs, cache lost before EVERY run (each run cold)", fake, st, sl)

    def _saves_fail(self, times):
        """Every cache save fails while restores work: each run gets the entry saved before the day started."""
        fake = OpenMeteoFake()
        snap = {}

        def before(d, i):
            if i == 0:
                snap["dir"] = d.root / "snapshot"
                shutil.copytree(d.cache, snap["dir"])
            else:
                shutil.rmtree(d.cache)
                shutil.copytree(snap["dir"], d.cache)
        _, st, sl = self.day(fake, times, before=before)
        return fake, st, sl

    def test_e_saves_fail_8(self):
        fake, st, sl = self._saves_fail(CRON_RUNS)
        show("E. 8 cron runs, every cache SAVE fails (restore keeps returning yesterday's entry)", fake, st, sl)

    def test_e2_saves_fail_11(self):
        fake, st, sl = self._saves_fail(sorted(CRON_RUNS + PUSHES))
        show("E2. 11 runs, every cache save fails", fake, st, sl)

    def test_f_one_save_lost_after_history_run(self):
        fake = OpenMeteoFake()
        snap = {}

        def before(d, i):
            if i == 0:
                snap["dir"] = d.root / "snapshot"
                shutil.copytree(d.cache, snap["dir"])
            if i == 1:  # run 1's save was lost: run 2 restores the entry from before run 1
                shutil.rmtree(d.cache)
                shutil.copytree(snap["dir"], d.cache)
        _, st, sl = self.day(fake, CRON_RUNS, before=before)
        show("F. 8 cron runs, the day's first (history) run's save lost", fake, st, sl)

    def test_g_flaky_3_fail_then_ok(self):
        fake = OpenMeteoFake(fail=lambda host, n: http_error(502, "") if n < 3 else None)
        _, st, sl = self.day(fake, CRON_RUNS)
        show("G. every request fails 3x (502) then succeeds, 8 runs", fake, st, sl,
             [f"ledger cap {bf.DAILY_CALLS_CAP}"])

    def test_h_forecast_down_all_day_11(self):
        fake = OpenMeteoFake(fail=lambda host, n: http_error(503, "") if host == FC else None)
        _, st, sl = self.day(fake, sorted(CRON_RUNS + PUSHES))
        show("H. forecast endpoint 503 all day, 11 runs", fake, st, sl)

    def test_i_minutely_429_retry_after(self):
        fake = OpenMeteoFake(fail=lambda host, n: urllib.error.HTTPError(
            "u", 429, "Too Many Requests", {"Retry-After": "30"}, None) if n == 0 else None)
        _, st, sl = self.day(fake, CRON_RUNS[:1])
        show("I. first try of every request 429 (Retry-After 30), first run of the day", fake, st, sl)

    def test_j_hang_until_timeout(self):
        """Each request hangs for its whole timeout, then fails: what one run sends before its deadline."""
        class Hang(OpenMeteoFake):
            def __call__(self, req, timeout=None):
                self.requests.append((FC if "previous" not in req.full_url else HIST, 0, False))
                self.clock.t += timeout
                raise TimeoutError("timed out")
        fake = Hang()
        d, st, sl = self.day(fake, CRON_RUNS[:1])
        show("J. every request hangs to its timeout, one run", fake, st, sl,
             [f"virtual time inside the run incl. hangs: see waits + {fake.count()} x 120 s max",
              f"STEP_SECONDS {bf.STEP_SECONDS}"])


if __name__ == "__main__":
    unittest.main()

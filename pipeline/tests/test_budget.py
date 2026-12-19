"""What the scheduled job sends to Open-Meteo and NRCS in a day (specs P12, P16; interim ruling Q2: under 10,000
Open-Meteo calls a day INCLUDING the cache-miss case).

Every run goes through build_forecast.build() with a counting fake for Open-Meteo, a virtual clock and a stand-in
engine. The cache directory plays the Actions cache: deploy.yml saves it after the forecast step whether or not the
job later fails (test_workflow.py checks that), so "kept" is the normal case and "lost" models a cache-service miss.
Nothing here touches a real service.
"""
import contextlib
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
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_data as bd  # noqa: E402
import build_forecast as bf  # noqa: E402
import openmeteo as om  # noqa: E402
import snotel_api  # noqa: E402

MODELS = ["ncep_hrrr_conus", "ncep_rrfs_conus", "ncep_nbm_conus", "ecmwf_ifs025", "ecmwf_aifs025_single",
          "gfs_seamless", "icon_seamless", "gem_seamless"]  # engine/src/model.rs: 8 models
N_IDAHO = 87  # docs: "~87 Idaho stations"
DAY = datetime(2026, 12, 19, tzinfo=timezone.utc)
CRON_RUNS = [DAY.replace(hour=h, minute=17) for h in range(0, 24, 3)]  # deploy.yml "17 */3 * * *"
LIMIT_DAY = 10_000
JOB_TIMEOUT_S = 45 * 60


def idaho_stations(n=N_IDAHO):
    return [{"t": f"{1000 + i}:ID:SNTL", "name": f"S{i}", "st": "ID", "elev": 6000 + i, "lat": 43.0 + i * 0.02,
             "lon": -115.0 - i * 0.02, "dDepth3": 0.0} for i in range(n)]


def url_weight(url):
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
    for k in ("past_days", "forecast_days"):
        if k in q:
            q[k] = int(q[k])
    return om.query_weight(q)


def http_error(code, reason):
    return urllib.error.HTTPError("u", code, "err", {}, io.BytesIO(json.dumps({"error": True, "reason": reason}).encode()))


class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = 0.0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.slept += s
        self.t += s


class OpenMeteoFake:
    """Counts every request and the call weight Open-Meteo would bill for it (failed ones too, to be safe).
    `fail(host, attempt)` may return an exception to raise instead of a body."""

    def __init__(self, fail=None):
        self.fail = fail or (lambda host, n: None)
        self.requests = []  # (host, weight, ok)
        self.attempt = {}
        self.stamps = []  # (clock time, weight), when .clock is set
        self.clock = None

    def __call__(self, req, timeout=None):
        url = req.full_url
        host = urllib.parse.urlsplit(url).hostname
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        w = url_weight(url)
        n = self.attempt.get(url, 0)
        self.attempt[url] = n + 1
        err = self.fail(host, n)
        self.requests.append((host, w, err is None))
        if self.clock is not None:
            self.stamps.append((self.clock.t, w))
        if err is not None:
            raise err
        lats, lons = q["latitude"].split(","), q["longitude"].split(",")
        return io.BytesIO(json.dumps([{"latitude": float(a), "longitude": float(b), "hourly": {}}
                                      for a, b in zip(lats, lons)]).encode())

    def weight(self, host=None, ok_only=False):
        return sum(w for h, w, ok in self.requests if (host is None or h == host) and (ok or not ok_only))

    def count(self, host=None):
        return sum(1 for h, _, _ in self.requests if host is None or h == host)


def fake_engine_run(args, **kw):
    """`snow-engine build`: write a forecast with every station that has one, so build() returns ok."""
    out = pathlib.Path(args[args.index("--out") + 1])
    inp = json.loads(pathlib.Path(args[args.index("--input") + 1]).read_text())
    (out / "forecast").mkdir(parents=True, exist_ok=True)
    sites = {s["t"]: {} for s in inp["stations"] if not s["forecast"].get("error")}
    (out / "forecast.json").write_text(json.dumps({"status": "ok", "built": inp["built"], "sites": sites}))
    return mock.Mock(returncode=0, stderr="")


class Day:
    """Runs build_forecast.build() at the given times with a counting Open-Meteo fake. By default the cache comes
    back from the previous day (the usual state at the day's first run)."""

    def __init__(self, tc, fake, warm=True):
        self.tc, self.fake = tc, fake
        self.tmp = tempfile.TemporaryDirectory()
        tc.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.cache = self.root / "cache"
        if warm:
            self.cache.mkdir()
            # Written by yesterday's last scheduled run (21:17), as the cache restores it at today's first run.
            (self.cache / "ledger.json").write_text(json.dumps({"day": (DAY - timedelta(days=1)).date().isoformat(),
                                                                "calls": 4000.0, "history_tries": 1,
                                                                "saved": (DAY - timedelta(hours=2, minutes=43)
                                                                          ).isoformat()}))
        self.clock = Clock()
        fake.clock = self.clock
        real_get, real_budget = om.get, om.Budget

        def get(url, query, budget, **kw):
            return real_get(url, query, budget, **{**kw, "opener": self.fake, "sleep": self.clock.sleep})

        def budget(**kw):
            return real_budget(**kw, clock=self.clock.clock, sleep=self.clock.sleep)

        for p in (mock.patch.object(om, "get", get), mock.patch.object(om, "Budget", budget),
                  mock.patch.object(bf, "engine_models", lambda e: MODELS),
                  mock.patch.object(bf.subprocess, "run", fake_engine_run),
                  mock.patch.object(bf, "log", lambda m: None)):
            p.start()
            tc.addCleanup(p.stop)
        self.i = 0

    def lose_cache(self):
        shutil.rmtree(self.cache, ignore_errors=True)

    def run(self, when):
        self.i += 1
        out = self.root / f"out{self.i}"
        out.mkdir()
        (out / "stations.json").write_text(json.dumps(idaho_stations()))
        slept0 = self.clock.slept
        self.clock.t += 3 * 3600  # runs are hours apart: the minute budget starts fresh
        status = bf.build(out, ["ID"], pathlib.Path("/engine"), self.cache, when, {"obs": lambda: {}})
        return status, self.clock.slept - slept0


def report(title, rows):
    print(f"\n== {title}", file=sys.stderr)
    for k, v in rows:
        print(f"   {k:<58} {v}", file=sys.stderr)


class OpenMeteoDailyTotals(unittest.TestCase):
    """P12 / Q2: < 10,000 Open-Meteo calls a day, including cache misses, retries, push and manual runs."""

    def test_normal_day(self):
        fake = OpenMeteoFake()
        d = Day(self, fake)
        statuses = [d.run(t)[0] for t in CRON_RUNS]
        fc, hist = fake.weight("api.open-meteo.com"), fake.weight("previous-runs-api.open-meteo.com")
        report("normal day: 8 cron runs, cache kept", [("forecast calls", f"{fc:.0f}"),
                                                        ("history calls", f"{hist:.0f}"),
                                                        ("total calls/day", f"{fc + hist:.0f}")])
        self.assertEqual(set(statuses), {"ok"})
        self.assertEqual(fake.count("previous-runs-api.open-meteo.com"), 18, "history is fetched once a day")
        self.assertLess(fc + hist, LIMIT_DAY)

    def test_cache_lost_before_every_run(self):
        """The worst cache-miss case: no run finds the cache (each starts cold). Each is held to the cold-run cap."""
        fake = OpenMeteoFake()
        d = Day(self, fake, warm=False)
        statuses = []
        for t in CRON_RUNS:
            d.lose_cache()
            statuses.append(d.run(t)[0])
        report("cache lost before every run", [("calls/day", f"{fake.weight():.0f}"), ("limit", LIMIT_DAY)])
        self.assertEqual(set(statuses), {"ok"}, "a cold run still publishes a forecast")
        self.assertLess(fake.weight(), LIMIT_DAY)

    def test_cache_lost_twice_in_a_day(self):
        """A lost cache mid-day costs a cold run plus the rest of the history on the next run (~2,200 calls)."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        for i, t in enumerate(CRON_RUNS):
            if i in (3, 6):
                d.lose_cache()
            d.run(t)
        report("8 cron runs, cache lost twice", [("calls/day", f"{fake.weight():.0f}")])
        self.assertLess(fake.weight(), LIMIT_DAY)

    def test_any_number_of_push_runs(self):
        """U4: every push to main and every manual dispatch is a full run. The daily ledger caps the total."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        statuses = [d.run(t)[0] for t in CRON_RUNS]
        statuses += [d.run(DAY.replace(hour=12, minute=30) + timedelta(minutes=n))[0] for n in range(40)]
        report("8 cron + 40 push runs", [("calls/day", f"{fake.weight():.0f}"),
                                         ("runs that fell back to last-good", statuses.count("stale"))])
        self.assertLessEqual(fake.weight(), bf.DAILY_CALLS_CAP)
        self.assertLess(fake.weight(), LIMIT_DAY)
        self.assertNotIn("unavailable", statuses, "past the cap, runs republish the last good forecast")

    def test_one_history_batch_persistently_failing(self):
        """U3: a batch the Previous Runs API always answers 502 is retried on one more run, not on every run."""
        class Fake(OpenMeteoFake):
            def __call__(self, req, timeout=None):
                if "previous-runs" in req.full_url and "43.0000" in req.full_url:  # batch 1
                    self.requests.append(("previous-runs-api.open-meteo.com", url_weight(req.full_url), False))
                    raise http_error(502, "")
                return super().__call__(req, timeout)

        fake = Fake()
        d = Day(self, fake)
        for t in CRON_RUNS:
            d.run(t)
        failed_w = sum(w for h, w, ok in fake.requests if not ok)
        report("one history batch always 502", [("calls spent on failed attempts/day", f"{failed_w:.0f}")])
        self.assertLess(failed_w, 1000)

    def test_previous_runs_api_down_all_day(self):
        """U3: no retry storm. Two batches in a row failing stop that endpoint for the run; two runs a day try."""
        fake = OpenMeteoFake(fail=lambda host, n: http_error(503, "") if host.startswith("previous") else None)
        d = Day(self, fake)
        statuses = [d.run(t)[0] for t in CRON_RUNS]
        hist_req = fake.count("previous-runs-api.open-meteo.com")
        report("Previous Runs API down all day", [("history requests per day", hist_req),
                                                  ("attempted calls/day", f"{fake.weight():.0f}")])
        self.assertEqual(set(statuses), {"ok"})
        self.assertLessEqual(hist_req, 2 * 2 * 4)  # 2 runs x 2 batches x 4 tries
        self.assertLess(fake.weight(), LIMIT_DAY)


class OpenMeteoLimits(unittest.TestCase):
    def test_hourly_limit_stops_the_run_at_once(self):
        """U2: an hourly limit won't clear within the run, so nothing more is sent and nothing waits on it."""
        fake = OpenMeteoFake(fail=lambda host, n: http_error(
            429, "Hourly API request limit exceeded. Please try again in the next hour."))
        status, slept = Day(self, fake).run(CRON_RUNS[0])
        self.assertEqual(fake.count(), 1)
        self.assertLess(slept, 60)
        self.assertEqual(status, "unavailable")

    def test_hourly_limit_during_the_history_fetch(self):
        fake = OpenMeteoFake(fail=lambda host, n: http_error(
            429, "Hourly API request limit exceeded. Please try again in the next hour.")
            if host.startswith("previous") else None)
        status, slept = Day(self, fake).run(CRON_RUNS[0])
        self.assertEqual(fake.count("previous-runs-api.open-meteo.com"), 1)
        self.assertLess(slept, JOB_TIMEOUT_S)
        self.assertEqual(status, "ok")

    def test_daily_limit_mid_forecast_stops(self):
        """F8: the daily limit stops the run; later runs that day each send at most one request into it."""
        hit = {"on": False}

        class Fake(OpenMeteoFake):
            def __call__(self, req, timeout=None):
                if self.count("api.open-meteo.com") == 2:
                    hit["on"] = True
                return super().__call__(req, timeout)

        fake = Fake(fail=lambda host, n: http_error(429, "Daily API request limit exceeded. Please try again "
                                                         "tomorrow.") if hit["on"] else None)
        d = Day(self, fake)
        for t in CRON_RUNS:
            d.run(t)
        self.assertLessEqual(sum(1 for _, _, ok in fake.requests if not ok), 2 + 7)

    def test_rolling_minute_and_hour(self):
        """P12: <= 500 calls per rolling minute and < 5,000 per hour, on the day's full history fetch."""
        fake = OpenMeteoFake()
        Day(self, fake).run(CRON_RUNS[0])
        stamps = fake.stamps
        worst = max(sum(w for t2, w in stamps if t <= t2 < t + 60) for t, _ in stamps)
        hour = max(sum(w for t2, w in stamps if t <= t2 < t + 3600) for t, _ in stamps)
        self.assertGreater(fake.weight(), 2000, "this run fetches the day's history")
        self.assertLessEqual(worst, 500)
        self.assertLess(hour, 5000)


class NrcsFromTheAction(unittest.TestCase):
    """P16: <= 60 NRCS requests per run, at most 4 at a time."""

    PER_STATE = 72  # ~870 active SNTL in the 12 states

    def setUp(self):
        self.lock = threading.Lock()
        self.calls = []
        self.inflight = 0
        self.max_inflight = 0
        self.fail_data = False
        for p in (mock.patch("urllib.request.urlopen", self.urlopen),
                  mock.patch.object(snotel_api.time, "sleep", lambda x: threading.Event().wait(x / 100)),
                  contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())):
            p.__enter__()
            self.addCleanup(p.__exit__, None, None, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def urlopen(self, req, timeout=None):
        url = req.full_url
        with self.lock:
            self.calls.append(url)
            self.inflight += 1
            self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            threading.Event().wait(0.01)
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
            if "/stations?" in url:
                st = q["stationTriplets"].split(":")[1]
                body = [{"stationTriplet": f"{i}:{st}:SNTL", "name": f"{st}{i}", "stateCode": st, "elevation": 7000,
                         "latitude": 44.0, "longitude": -114.0} for i in range(self.PER_STATE)]
            else:
                if self.fail_data:
                    raise http_error(503, "")
                body = [{"stationTriplet": t, "data": []} for t in q["stationTriplets"].split(",")]
            return io.BytesIO(json.dumps(body).encode())
        finally:
            with self.lock:
                self.inflight -= 1

    def test_requests_per_run(self):
        bd.build(pathlib.Path(self.tmp.name), snotel_api.WESTERN_STATES)
        self.assertLessEqual(len(self.calls), 60)
        self.assertLessEqual(self.max_inflight, 4)

    def test_data_endpoint_down_fails_the_step(self):
        self.fail_data = True
        with self.assertRaises(Exception):
            bd.build(pathlib.Path(self.tmp.name), snotel_api.WESTERN_STATES)
        batches = -(-len(snotel_api.WESTERN_STATES) * self.PER_STATE // bd.BATCH)
        self.assertLessEqual(len([c for c in self.calls if "/data?" in c]), 4 * batches)


if __name__ == "__main__":
    unittest.main()

"""Upstream good citizen: count what the scheduled job sends to Open-Meteo and NRCS.

Every network call goes through a counting fake; nothing here touches a real service. Run:

    python -m unittest pipeline/tests/test_upstream_budget.py -v

Prints a table per scenario and asserts the spec limits (specs.md P12 and the Q2 interim ruling: under 10,000
Open-Meteo calls a day INCLUDING the cache-miss case). Failing assertions are findings, not test bugs.
"""
import io
import json
import pathlib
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
    """Counts every request (and the call weight Open-Meteo would bill for it). `fail(url, attempt)` may return
    an exception to raise instead of a body."""

    def __init__(self, fail=None):
        self.fail = fail or (lambda host, n: None)
        self.requests = []  # (host, weight, ok)
        self.attempt = {}
        self.stamps = []  # (fake clock time, weight), when .clock is set

    def __call__(self, req, timeout=None):
        url = req.full_url
        host = urllib.parse.urlsplit(url).hostname
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        w = url_weight(url)
        n = self.attempt.get(url, 0)
        self.attempt[url] = n + 1
        err = self.fail(host, n)
        self.requests.append((host, w, err is None))
        if getattr(self, "clock", None) is not None:
            self.stamps.append((self.clock.t, w))
        if err is not None:
            raise err
        n_loc = q["latitude"].count(",") + 1
        return io.BytesIO(json.dumps([{"hourly": {}}] * n_loc).encode())

    def weight(self, host=None, ok_only=False):
        return sum(w for h, w, ok in self.requests if (host is None or h == host) and (ok or not ok_only))

    def count(self, host=None):
        return sum(1 for h, _, _ in self.requests if host is None or h == host)


def fake_engine_run(args, **kw):
    """`snow-engine build`: write a minimal forecast so build() returns ok."""
    out = pathlib.Path(args[args.index("--out") + 1])
    built = json.loads(pathlib.Path(args[args.index("--input") + 1]).read_text())["built"]
    (out / "forecast").mkdir(parents=True, exist_ok=True)
    (out / "forecast.json").write_text(json.dumps({"status": "ok", "built": built}))
    return mock.Mock(returncode=0, stderr="")


class Day:
    """Runs build_forecast.build() at the given times with a counting Open-Meteo fake."""

    def __init__(self, tc, fake, persist_cache=True):
        self.tc, self.fake, self.persist = tc, fake, persist_cache
        self.tmp = tempfile.TemporaryDirectory()
        tc.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.clock = Clock()
        orig_get = om.get

        def get(url, query, budget, **kw):
            return orig_get(url, query, budget, opener=self.fake, sleep=self.clock.sleep, **kw)

        def budget(per_minute=400):
            return orig_budget(per_minute=per_minute, clock=self.clock.clock, sleep=self.clock.sleep)

        orig_budget = om.Budget
        for p in (mock.patch.object(om, "get", get), mock.patch.object(om, "Budget", budget),
                  mock.patch.object(bf, "engine_models", lambda e: MODELS),
                  mock.patch.object(bf.subprocess, "run", fake_engine_run),
                  mock.patch.object(bf, "log", lambda m: None)):
            p.start()
            tc.addCleanup(p.stop)

    def run(self, when, i):
        out = self.root / f"out{i}"
        out.mkdir()
        (out / "stations.json").write_text(json.dumps(idaho_stations()))
        cache = self.root / ("cache" if self.persist else f"cache{i}")
        t0, slept0 = self.clock.t, self.clock.slept
        status = bf.build(out, ["ID"], pathlib.Path("/engine"), cache, when, {"obs": lambda: {}})
        return status, self.clock.slept - slept0


def report(title, rows):
    print(f"\n== {title}")
    for k, v in rows:
        print(f"   {k:<58} {v}")


class OpenMeteoDailyTotals(unittest.TestCase):
    """specs.md P12 / Q2 ruling: < 10,000 Open-Meteo calls a day, including the cache-miss case."""

    def test_steady_state_day_8_cron_runs_cache_kept(self):
        fake = OpenMeteoFake()
        d = Day(self, fake)
        for i, t in enumerate(CRON_RUNS):
            d.run(t, i)
        fc = fake.weight("api.open-meteo.com")
        hist = fake.weight("previous-runs-api.open-meteo.com")
        report("steady state: 8 cron runs, cache restored every run", [
            ("forecast requests / calls", f"{fake.count('api.open-meteo.com')} / {fc:.0f}"),
            ("history requests / calls", f"{fake.count('previous-runs-api.open-meteo.com')} / {hist:.0f}"),
            ("total calls/day", f"{fc + hist:.0f}  (docs P13: ~2,800-3,000)")])
        self.assertLess(fc + hist, LIMIT_DAY)
        self.recorded_steady = fc + hist

    def test_cache_miss_day_every_run_refetches_history(self):
        """The cache is saved only when the whole build job succeeds (actions/cache post step). A job that fails
        after build_forecast (tsc in `npm run build`, upload-pages-artifact, a timeout) or a cache-service miss
        means the next run starts without today's history."""
        fake = OpenMeteoFake()
        d = Day(self, fake, persist_cache=False)
        for i, t in enumerate(CRON_RUNS):
            d.run(t, i)
        total = fake.weight()
        report("cache miss: 8 cron runs, no cache restored", [
            ("requests", fake.count()), ("calls/day", f"{total:.0f}"), ("limit", LIMIT_DAY)])
        self.assertLess(total, LIMIT_DAY, "cache-miss day exceeds the 10,000/day free tier (P12, Q2 ruling)")

    def test_busy_push_day_with_cache(self):
        """push to main also runs the full pipeline (deploy.yml `on: push`). How many pushes/dispatches in one UTC
        day push the total over 10,000?"""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        runs = list(CRON_RUNS)
        pushes = 0
        i = 0
        for t in runs:
            d.run(t, i)
            i += 1
        while fake.weight() < LIMIT_DAY:
            d.run(DAY.replace(hour=12, minute=30) + timedelta(minutes=pushes), i)
            i += 1
            pushes += 1
        report("push-heavy day (cache kept)", [("extra push/manual runs to reach 10,000", pushes),
                                               ("calls with that many", f"{fake.weight():.0f}")])
        self.assertGreater(pushes, 20, f"{pushes} push/dispatch runs in one UTC day exceed 10,000; nothing counts or "
                                       "caps the daily total")

    def test_one_history_batch_persistently_failing(self):
        """One batch of 5 stations that the Previous Runs API keeps answering 502 for: it stays `missing`, so every
        run of the day retries it 4 times."""
        class Fake(OpenMeteoFake):
            def __call__(self, req, timeout=None):
                if "previous-runs" in req.full_url and "43.0000" in req.full_url:  # batch 1
                    self.requests.append(("previous-runs-api.open-meteo.com", url_weight(req.full_url), False))
                    raise http_error(502, "")
                return super().__call__(req, timeout)

        fake = Fake()
        d = Day(self, fake)
        for i, t in enumerate(CRON_RUNS):
            d.run(t, i)
        failed_w = sum(w for h, w, ok in fake.requests if not ok)
        report("one history batch always 502", [
            ("failed history attempts/day", sum(1 for _, _, ok in fake.requests if not ok)),
            ("calls spent on failed attempts/day", f"{failed_w:.0f}"),
            ("total attempted calls/day", f"{fake.weight():.0f}")])
        self.assertLess(failed_w, 1000, "a single bad batch is retried 4x on every run all day")


class OpenMeteoRetryStorms(unittest.TestCase):
    def test_previous_runs_api_down_all_day(self):
        """Previous Runs API answers 503 to everything. No circuit breaker: every batch is tried 4 times, every
        run (nothing is saved, so every run tries again)."""
        fake = OpenMeteoFake(fail=lambda host, n: http_error(503, "") if host.startswith("previous") else None)
        d = Day(self, fake)
        sleeps = []
        for i, t in enumerate(CRON_RUNS):
            sleeps.append(d.run(t, i)[1])
        hist_req = fake.count("previous-runs-api.open-meteo.com")
        report("Previous Runs API down all day", [
            ("history requests per run", hist_req // len(CRON_RUNS)),
            ("history requests per day", hist_req),
            ("attempted calls/day (if failed requests are billed)", f"{fake.weight():.0f}"),
            ("backoff seconds per run", f"{sleeps[0]:.0f}")])
        self.assertLessEqual(hist_req // len(CRON_RUNS), 18 + 3, "no circuit breaker after repeated 5xx")

    def test_hourly_limit_is_retried_and_outlives_the_job(self):
        """429 "Hourly API request limit exceeded": not 'daily', so each batch is retried 4 times with a 60 s wait
        each, and the loop moves on to the next batch, which hits the same hourly limit."""
        fake = OpenMeteoFake(fail=lambda host, n: http_error(
            429, "Hourly API request limit exceeded. Please try again in the next hour."))
        d = Day(self, fake)
        status, slept = d.run(CRON_RUNS[0], 0)
        report("hourly limit hit at the start of a run", [
            ("requests sent into the hourly limit", fake.count()),
            ("sleep seconds in build_forecast.py", f"{slept:.0f} (job timeout {JOB_TIMEOUT_S})"),
            ("status", status)])
        self.assertLess(fake.count(), 10, "keeps sending into an hourly limit")
        self.assertLess(slept, JOB_TIMEOUT_S, "the waits alone exceed the job's 45-minute timeout")

    def test_hourly_limit_during_the_history_fetch(self):
        """Same, but the hourly limit is hit after the forecast (the history fetch is the heavy part)."""
        fake = OpenMeteoFake(fail=lambda host, n: http_error(
            429, "Hourly API request limit exceeded. Please try again in the next hour.")
            if host.startswith("previous") else None)
        d = Day(self, fake)
        status, slept = d.run(CRON_RUNS[0], 0)
        n = fake.count("previous-runs-api.open-meteo.com")
        report("hourly limit hit at the history fetch", [
            ("history requests sent into the hourly limit", n),
            ("sleep seconds in build_forecast.py", f"{slept:.0f} (job timeout {JOB_TIMEOUT_S})"),
            ("status", status)])
        self.assertLess(slept, JOB_TIMEOUT_S, "the waits alone exceed the job's 45-minute timeout")

    def test_daily_limit_mid_forecast_stops(self):
        """Held up? The daily limit stops the forecast loop. Count what is still sent afterwards in the same run
        and in later runs of the same UTC day."""
        hit = {"on": False}

        def fail(host, n):
            if hit["on"]:
                return http_error(429, "Daily API request limit exceeded. Please try again tomorrow.")
            return None

        class Fake(OpenMeteoFake):
            def __call__(self, req, timeout=None):
                if self.count("api.open-meteo.com") == 2:
                    hit["on"] = True
                return super().__call__(req, timeout)

        fake = Fake(fail=fail)
        d = Day(self, fake)
        statuses = [d.run(t, i)[0] for i, t in enumerate(CRON_RUNS)]
        after = sum(1 for _, _, ok in fake.requests if not ok)
        report("daily limit hit in run 1, batch 3", [
            ("requests answered 'daily limit' (whole day)", after),
            ("statuses", ",".join(statuses))])
        # Expect: run 1 sends 1 failing forecast batch + 1 history batch; each later run sends 1 more request.
        self.assertLessEqual(after, 2 + 7)


class OpenMeteoMinuteBudget(unittest.TestCase):
    def test_rolling_minute_and_hour(self):
        """P12: <= 500 per rolling minute, < 5,000 per hour, on a cache-miss run."""
        fake = OpenMeteoFake()
        d = Day(self, fake)
        fake.clock = d.clock
        d.run(CRON_RUNS[0], 0)
        stamps = fake.stamps
        worst = max(sum(w for t2, w in stamps if t <= t2 < t + 60) for t, _ in stamps)
        hour = max(sum(w for t2, w in stamps if t <= t2 < t + 3600) for t, _ in stamps)
        report("rolling windows on a cache-miss run", [("max calls in any 60 s", f"{worst:.0f}"),
                                                        ("max calls in any hour", f"{hour:.0f}"),
                                                        ("run duration from budget waits (s)", f"{d.clock.t:.0f}")])
        self.assertLessEqual(worst, 500)
        self.assertLess(hour, 5000)


class NrcsFromTheAction(unittest.TestCase):
    """P16: <= 60 NRCS requests per run. Also: what happens when NRCS fails."""

    PER_STATE = 72  # ~870 active SNTL in the 12 states

    def setUp(self):
        self.lock = threading.Lock()
        self.calls = []
        self.inflight = 0
        self.max_inflight = 0
        self.fail_data = False
        p = mock.patch("urllib.request.urlopen", self.urlopen)
        p.start()
        self.addCleanup(p.stop)
        s = mock.patch.object(snotel_api.time, "sleep", lambda x: threading.Event().wait(x / 100))  # 1/100 time
        s.start()
        self.addCleanup(s.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def urlopen(self, req, timeout=None):
        url = req.full_url
        with self.lock:
            self.calls.append(url)
            self.inflight += 1
            self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            threading.Event().wait(0.01)  # time.sleep is patched out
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
        n = len(self.calls)
        report("build_data.py, NRCS healthy", [("requests per run", n), ("max in flight", self.max_inflight),
                                               ("per day at 8 runs", n * 8)])
        self.assertLessEqual(n, 60)
        self.assertLessEqual(self.max_inflight, 4)

    def test_data_endpoint_down_keeps_sending_after_the_build_already_failed(self):
        self.fail_data = True
        with self.assertRaises(Exception):
            bd.build(pathlib.Path(self.tmp.name), snotel_api.WESTERN_STATES)
        data_calls = [c for c in self.calls if "/data?" in c]
        batches = -(-len(snotel_api.WESTERN_STATES) * self.PER_STATE // bd.BATCH)
        report("build_data.py, NRCS /data answering 503", [
            ("data batches", batches), ("data requests sent", len(data_calls)),
            ("max in flight", self.max_inflight)])
        # Fail fast would be ~4 (one batch's tries) to ~16 (four workers' first batch). Executor.map cancels the
        # batches not yet started once the first result raises, so this is bounded; reported, not asserted tight.
        self.assertLessEqual(len(data_calls), 4 * batches)


if __name__ == "__main__":
    unittest.main(verbosity=2)

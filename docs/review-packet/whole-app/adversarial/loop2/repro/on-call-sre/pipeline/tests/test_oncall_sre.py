"""On-call SRE review (loop 2): what can hold the scheduled job past its deadlines, or ship bad data quietly.

No network: local sockets that trickle the *status line and headers* (not just the body), stubbed NRCS clients, and
the fake engine in tests/fixtures. Tests named `test_gap_*` are expected to FAIL at 0e1bc12: each one demonstrates a
finding. The rest pass and record what held up.
"""
import json
import pathlib
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import build_data as bd  # noqa: E402
import build_forecast as bf  # noqa: E402
import openmeteo as om  # noqa: E402
import snotel_api  # noqa: E402
from test_failure_modes import FAKE_ENGINE, NOW, Base, FakeEngine, idaho  # noqa: E402


class SlowServer:
    """Accepts connections and answers in one of these ways:
      header_trickle  status line at once, then one header byte every `gap` s for `total` s, then a valid reply
      status_trickle  the status line itself one byte every `gap` s
      silent          accepts and never sends a byte (holds the socket `total` s)
    Every byte arrives well inside any socket timeout >= 2 x gap, so a per-read timeout never fires."""

    def __init__(self, mode, gap=0.2, total=8.0, body=b"[]"):
        self.mode, self.gap, self.total, self.body = mode, gap, total, body
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/v1/forecast"
        self.hits = 0
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            self.hits += 1
            threading.Thread(target=self.handle, args=(c,), daemon=True).start()

    def body_for(self, request):
        return self.body(request) if callable(self.body) else self.body

    def handle(self, c):
        try:
            req = c.recv(65536).decode("latin-1")
            body = self.body_for(req)
            end = time.monotonic() + self.total
            if self.mode == "silent":
                time.sleep(self.total)
                return
            if self.mode == "status_trickle":
                for ch in b"HTTP/1.1 200 OK\r\n":
                    c.sendall(bytes([ch]))
                    time.sleep(self.gap)
            else:
                c.sendall(b"HTTP/1.1 200 OK\r\n")
            c.sendall(b"X-Slow: ")
            while time.monotonic() < end:
                c.sendall(b"a")
                time.sleep(self.gap)
            c.sendall(b"\r\nContent-Type: application/json\r\nContent-Length: " + str(len(body)).encode()
                      + b"\r\nConnection: close\r\n\r\n" + body)
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        self.sock.close()


Q = {"latitude": "44.0", "longitude": "-115.0", "hourly": "precipitation", "models": "m"}


class RequestWallTime(unittest.TestCase):
    """README.md:100-102 and openmeteo.get's docstring: `timeout` bounds each attempt as a whole. The existing gate
    (test_failure_modes.RequestDeadline) only trickles the body; these trickle the status line and headers."""

    def serve(self, mode, **kw):
        srv = SlowServer(mode, **kw)
        self.addCleanup(srv.close)
        return srv

    def test_silent_server_is_bounded_by_the_socket_timeout(self):  # holds
        srv = self.serve("silent", total=6)
        t0 = time.monotonic()
        with self.assertRaises(om.OpenMeteoError):
            om.get(srv.url, Q, om.Budget(), tries=1, timeout=1)
        self.assertLess(time.monotonic() - t0, 2.5)

    def test_gap_open_meteo_header_trickle_runs_past_the_attempt_timeout(self):
        srv = self.serve("header_trickle", total=8)
        t0 = time.monotonic()
        try:
            om.get(srv.url, Q, om.Budget(), tries=1, timeout=1)
        except om.OpenMeteoError:
            pass
        took = time.monotonic() - t0
        self.assertLess(took, 2.5, f"one attempt with timeout=1 took {took:.1f} s (headers trickled for 8 s)")

    def test_gap_open_meteo_status_line_trickle_runs_past_the_attempt_timeout(self):
        srv = self.serve("status_trickle", total=6)
        t0 = time.monotonic()
        try:
            om.get(srv.url, Q, om.Budget(), tries=1, timeout=1)
        except om.OpenMeteoError:
            pass
        took = time.monotonic() - t0
        self.assertLess(took, 2.5, f"one attempt with timeout=1 took {took:.1f} s")

    def test_gap_budget_deadline_does_not_bound_a_header_trickle(self):
        """The run deadline (Budget seconds=2) is the step's 10-minute promise in miniature."""
        srv = self.serve("header_trickle", total=8)
        t0 = time.monotonic()
        try:
            om.get(srv.url, Q, om.Budget(seconds=2), tries=4, timeout=120)
        except om.OpenMeteoError:
            pass
        took = time.monotonic() - t0
        self.assertLess(took, 4.5, f"a 2 s run deadline let one request run {took:.1f} s")

    def test_gap_nrcs_seconds_bound_does_not_cover_a_header_trickle(self):
        srv = self.serve("header_trickle", total=8)
        t0 = time.monotonic()
        try:
            snotel_api.get_json(srv.url, timeout=1, tries=4, seconds=2)
        except Exception:
            pass
        took = time.monotonic() - t0
        self.assertLess(took, 3.5, f"get_json(seconds=2) ran {took:.1f} s")


class ForecastStepWallTime(Base):
    """The whole forecast step against a header-trickling Open-Meteo: `build(seconds=2)` stands in for STEP_SECONDS.
    If the request outlives the deadline the workflow's 20-minute step timeout is the only bound, and a killed step
    leaves no forecast.json and no saved ledger."""

    def test_gap_forecast_step_overruns_its_deadline(self):
        sts = idaho(3)
        self.stations(sts)
        srv = SlowServer("header_trickle", total=10, body=b"[]")
        self.addCleanup(srv.close)
        with mock.patch.object(om, "FORECAST_API", srv.url), FakeEngine("ok"):
            t0 = time.monotonic()
            status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, {"obs": lambda: {}}, seconds=2)
            took = time.monotonic() - t0
        self.assertEqual(status, "unavailable")
        self.assertLess(took, 6, f"build(seconds=2) took {took:.1f} s against a header-trickling Open-Meteo")


class SnapshotWithNoData(unittest.TestCase):
    """T7/F5 (Q12 UNDECIDED) at the 0% extreme: NRCS answers 200 with nothing usable. What ships?"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = pathlib.Path(self.tmp.name)

    def run_build(self, stations, daily):
        printed = []
        with mock.patch.object(bd, "stations", stations), mock.patch.object(bd, "daily", daily), \
                mock.patch("builtins.print", lambda *a, **k: printed.append(" ".join(map(str, a)))):
            bd.build(self.out, ["ID", "UT"], now=NOW)  # returns normally: the step exits 0 and the deploy goes on
        return json.loads((self.out / "stations.json").read_text()), printed

    def test_every_state_empty_ships_an_empty_map(self):
        recs, printed = self.run_build(lambda st: [], lambda *a, **k: {})
        self.assertEqual(recs, [])  # stations.json = [] is what deploys
        self.assertTrue(any(p.startswith("::warning::") for p in printed))  # the only signal

    def test_data_endpoint_returns_no_values_ships_an_all_stale_map(self):
        meta = [{"stationTriplet": f"{600 + i}:ID:SNTL", "stateCode": "ID", "name": f"S{i}", "latitude": 44.0,
                 "longitude": -115.0, "elevation": 7000} for i in range(30)]
        recs, printed = self.run_build(lambda st: meta if st == "ID" else [], lambda *a, **k: {})
        self.assertEqual(len(recs), 30)
        self.assertTrue(all(r["stale"] and r["depth"] is None for r in recs))
        self.assertTrue(any("reported in the last 2 days" in p for p in printed))


if __name__ == "__main__":
    unittest.main()


class StepTimeoutKill(Base):
    """What the workflow's backstop (`timeout-minutes: 20` + `continue-on-error: true`) actually leaves behind.

    On a step timeout the runner signals the step's *shell* only (actions/runner ProcessInvoker.cs:
    `kill(_proc.Id, SIGINT)`, then SIGTERM 7.5 s later). The shell runs the script from a file
    (`bash --noprofile --norc -eo pipefail {0}`), so python is its child and gets no signal: the shell dies on SIGTERM
    and python keeps running, orphaned and still stuck, while "Save forecast cache" and "Build site" run. No fallback
    is ever written, so the site deploys with no forecast.json although a last-good forecast 3 h old is in the cache
    (README.md:97-98, F7, ruling Q6)."""

    def test_gap_step_timeout_leaves_no_forecast_although_last_good_is_fresh(self):
        import os
        import signal
        import subprocess
        from datetime import datetime, timedelta, timezone
        from test_failure_modes import stamp
        sts = idaho(3)
        self.stations(sts)
        self.seed_last_good(stamp(datetime.now(timezone.utc) - timedelta(hours=3)), [s["t"] for s in sts])
        srv = SlowServer("header_trickle", total=40)
        self.addCleanup(srv.close)
        py = self.dir / "step.py"
        py.write_text(f"import sys; sys.path.insert(0, {str(HERE.parent)!r}); import openmeteo as om; "
                      f"om.FORECAST_API = {srv.url!r}; import build_forecast as bf; "
                      f"sys.argv = ['build_forecast.py', '--out', {str(self.out)!r}, '--cache', {str(self.cache)!r}, "
                      f"'--engine', {str(FAKE_ENGINE)!r}]; bf.main()\n")
        script = self.dir / "step.sh"  # what the runner writes for `run: python pipeline/build_forecast.py`
        script.write_text(f"{sys.executable} {py} > {self.dir / 'py.log'} 2>&1\n")
        shell = subprocess.Popen(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
                                 env={**os.environ, "FAKE_ENGINE_MODE": "ok"})
        time.sleep(2)  # the request is stuck in the header read; the step's timeout-minutes fires now
        shell.send_signal(signal.SIGINT)
        try:
            shell.wait(timeout=7.5)
        except subprocess.TimeoutExpired:
            shell.send_signal(signal.SIGTERM)
            shell.wait(timeout=2.5)
        orphans = subprocess.run(["pgrep", "-f", str(py)], capture_output=True, text=True).stdout.split()
        for pid in orphans:
            self.addCleanup(lambda pid=pid: subprocess.run(["kill", "-9", pid]))
        # "Save forecast cache" and "Build site" run now.
        self.assertTrue((self.out / "forecast.json").exists(),
                        f"no forecast.json when Build site runs (python still running: {bool(orphans)}); "
                        "the 3 h old last-good was never republished")


class ColdRunsAndPushes(unittest.TestCase):
    """Ruling Q2: under 10,000 Open-Meteo calls a day INCLUDING the cache-miss case. COLD_RUN_CALLS_CAP (1,200) is
    sized for exactly 8 cold runs (build_forecast.py:52 "8 such runs still stay under 10,000"), but pushes to main and
    manual dispatches are runs too (deploy.yml:3-8) and a cold run can't see them."""

    def test_gap_cache_service_down_all_day_plus_one_push(self):
        import test_budget as tb
        fake = tb.OpenMeteoFake()
        d = tb.Day(self, fake, warm=False)
        runs = sorted(tb.CRON_RUNS + [tb.DAY.replace(hour=16, minute=5)])  # 8 cron runs + 1 push
        for t in runs:
            d.lose_cache()  # restore misses (cache service outage); every run starts without a ledger
            d.run(t)
        self.assertLess(fake.weight(), tb.LIMIT_DAY, f"{len(runs)} cold runs sent {fake.weight():.0f} calls")


class ObservationsStarved(unittest.TestCase):
    """F6/P10: on a slow Open-Meteo day the once-a-day history fetch runs first and can use up STEP_SECONDS, so the
    NRCS observation fetch (4 cheap requests) is skipped and the run is graded without observations, published as
    ok and promoted to last-good. Measured live (2026-12-19): one 5-station history request took 14.3 s; at ~33 s
    per request the 18 history requests alone fill the 10 minutes."""

    def test_slow_history_day_skips_every_observation_batch(self):
        import test_budget as tb

        class Slow(tb.OpenMeteoFake):
            def __call__(self, req, timeout=None):
                if "previous-runs" in req.full_url:
                    self.clock.t += min(33.0, timeout or 33.0)
                return super().__call__(req, timeout)
        fake = Slow()
        d = tb.Day(self, fake)
        obs_calls = []
        out = d.root / "out"
        out.mkdir()
        (out / "stations.json").write_text(json.dumps(tb.idaho_stations()))
        with mock.patch.object(bf, "daily", lambda *a, **k: obs_calls.append(k) or {}):
            status = bf.build(out, ["ID"], pathlib.Path("/engine"), d.cache, tb.CRON_RUNS[0], {})
        self.assertEqual(status, "ok")  # published and promoted to last-good
        self.assertEqual(obs_calls, [], "expected the observation fetch to be starved")  # documents the behavior


class NoForecastStations(Base):
    """build_forecast.py:236-238: when no station qualifies (e.g. NRCS stops sending `elevation`, so build_data writes
    elev 0 for every station), the step writes `unavailable` directly instead of going through fallback(), so a last-good
    forecast 3 h old is not republished. Every other upstream failure path tries last-good first (ruling Q6)."""

    def test_gap_no_qualifying_station_skips_last_good(self):
        from datetime import timedelta
        from test_failure_modes import stamp
        sts = [{**s, "elev": 0} for s in idaho(3)]
        self.stations(sts)
        self.seed_last_good(stamp(NOW - timedelta(hours=3)), [s["t"] for s in sts])
        with FakeEngine("ok"):
            status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(sts))
        self.assertEqual(status, "stale", "a 3 h old last-good exists but the step published 'unavailable'")

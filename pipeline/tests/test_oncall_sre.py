"""What can hold the scheduled job past its deadlines (loop-2 on-call SRE review: SRE2-1, SRE2-2, SRE2-4, OR-1).

Specs P10/P11, F2, F7, ruling Q6 and the loop-1 SRE ruling: every upstream request is bounded by wall-clock time, not
only by the socket's per-read timeout, so the forecast step's deadline holds even against a server that trickles its
status line or headers; the step always leaves a forecast.json behind (the last good one when there is one), even when
it is stopped from outside.

No network: local sockets that trickle the status line or headers, and the fake engine in tests/fixtures. Every test
uses deadlines of a few seconds, so the file runs in well under a minute.
"""
import json
import os
import pathlib
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import build_forecast as bf  # noqa: E402
import openmeteo as om  # noqa: E402
import snotel_api  # noqa: E402
from test_failure_modes import FAKE_ENGINE, NOW, Base, FakeEngine, idaho, stamp  # noqa: E402


class SlowServer:
    """Accepts connections and answers in one of these ways:
      header_trickle  status line at once, then one header byte every `gap` s for `total` s, then a valid reply
      status_trickle  the status line itself one byte every `gap` s, then as header_trickle
      silent          accepts and never sends a byte (holds the socket `total` s)
    Every byte arrives well inside any socket timeout >= 2 x gap, so a per-read timeout never fires."""

    def __init__(self, mode, gap=0.2, total=8.0, body=b"[]"):
        self.mode, self.gap, self.total, self.body = mode, gap, total, body
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}/v1/forecast"
        self.hit = threading.Event()  # set once a request has come in
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            self.hit.set()
            threading.Thread(target=self.handle, args=(c,), daemon=True).start()

    def handle(self, c):
        try:
            c.recv(65536)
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
            c.sendall(b"\r\nContent-Type: application/json\r\nContent-Length: " + str(len(self.body)).encode()
                      + b"\r\nConnection: close\r\n\r\n" + self.body)
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        self.sock.close()


Q = {"latitude": "44.0", "longitude": "-115.0", "hourly": "precipitation", "models": "m"}


class RequestWallTime(unittest.TestCase):
    """SRE2-1: `timeout` bounds each attempt as a whole and the run deadline bounds the request already open, whatever
    part of the response the server trickles (test_failure_modes.RequestDeadline covers a trickled body)."""

    def serve(self, mode, **kw):
        srv = SlowServer(mode, **kw)
        self.addCleanup(srv.close)
        return srv

    def timed(self, f):
        t0 = time.monotonic()
        try:
            f()
        except (om.OpenMeteoError, TimeoutError):
            pass
        return time.monotonic() - t0

    def test_silent_server_is_bounded(self):
        srv = self.serve("silent", total=6)
        took = self.timed(lambda: om.get(srv.url, Q, om.Budget(), tries=1, timeout=1))
        self.assertLess(took, 2.5)

    def test_open_meteo_header_trickle_is_bounded_by_the_attempt_timeout(self):
        srv = self.serve("header_trickle", total=8)
        took = self.timed(lambda: om.get(srv.url, Q, om.Budget(), tries=1, timeout=1))
        self.assertLess(took, 2.5, f"one attempt with timeout=1 took {took:.1f} s (headers trickled for 8 s)")

    def test_open_meteo_status_line_trickle_is_bounded_by_the_attempt_timeout(self):
        srv = self.serve("status_trickle", total=6)
        took = self.timed(lambda: om.get(srv.url, Q, om.Budget(), tries=1, timeout=1))
        self.assertLess(took, 2.5, f"one attempt with timeout=1 took {took:.1f} s")

    def test_run_deadline_bounds_the_request_already_open(self):  # OR-1: the deadline caps each request's deadline
        srv = self.serve("header_trickle", total=8)
        took = self.timed(lambda: om.get(srv.url, Q, om.Budget(seconds=2), tries=4, timeout=120))
        self.assertLess(took, 4.5, f"a 2 s run deadline let one request run {took:.1f} s")

    def test_nrcs_overall_bound_covers_a_header_trickle(self):
        srv = self.serve("header_trickle", total=8)
        took = self.timed(lambda: snotel_api.get_json(srv.url, timeout=1, tries=4, seconds=2))
        self.assertLess(took, 3.5, f"get_json(seconds=2) ran {took:.1f} s")

    def test_a_slow_answer_still_arrives_in_time(self):
        srv = self.serve("header_trickle", total=0.5, body=b'[{"a": 1}]')
        self.assertEqual(om.get(srv.url, Q, om.Budget(), tries=1, timeout=5), [{"a": 1}])


class ForecastStepWallTime(Base):
    """`build(seconds=2)` stands in for STEP_SECONDS against an Open-Meteo that trickles its headers."""

    def test_forecast_step_ends_near_its_deadline(self):
        sts = idaho(3)
        self.stations(sts)
        srv = SlowServer("header_trickle", total=10)
        self.addCleanup(srv.close)
        with mock.patch.object(om, "FORECAST_API", srv.url), FakeEngine("ok"):
            t0 = time.monotonic()
            status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, {"obs": lambda: {}}, seconds=2)
            took = time.monotonic() - t0
        self.assertEqual(status, "unavailable")
        self.assertLess(took, 6, f"build(seconds=2) took {took:.1f} s against a header-trickling Open-Meteo")


class StepStoppedFromOutside(Base):
    """SRE2-2: the step always leaves a forecast.json (last good if fresh) before "Save forecast cache" and "Build site"
    run: its own hard deadline fires first, a stop signal still falls back, and the workflow's ensure step covers a
    process that was killed outright."""

    def setUp(self):
        super().setUp()
        sts = idaho(3)
        self.stations(sts)
        self.seed_last_good(stamp(datetime.now(timezone.utc) - timedelta(hours=3)), [s["t"] for s in sts])

    def start_step(self, hard_seconds, step_seconds=60, extra=()):
        """build_forecast.main() in its own process, with Open-Meteo trickling its headers far past every deadline."""
        srv = SlowServer("header_trickle", total=40)
        self.addCleanup(srv.close)
        py = self.dir / "step.py"
        py.write_text(f"import sys; sys.path.insert(0, {str(HERE.parent)!r}); import openmeteo as om; "
                      f"om.FORECAST_API = {srv.url!r}; import build_forecast as bf; "
                      f"bf.STEP_SECONDS = {step_seconds}; bf.HARD_SECONDS = {hard_seconds}; "
                      f"sys.argv = ['build_forecast.py', '--out', {str(self.out)!r}, '--cache', {str(self.cache)!r}, "
                      f"'--engine', {str(FAKE_ENGINE)!r}, *{list(extra)!r}]; bf.main()\n")
        proc = subprocess.Popen([sys.executable, str(py)], env={**os.environ, "FAKE_ENGINE_MODE": "ok"},
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.server = srv
        return proc

    def test_hard_deadline_falls_back_to_last_good(self):
        t0 = time.monotonic()
        proc = self.start_step(hard_seconds=2)
        out, err = proc.communicate(timeout=20)
        took = time.monotonic() - t0
        self.assertEqual(proc.returncode, 0, err)
        self.assertLess(took, 8, f"a 2 s hard deadline let the step run {took:.1f} s")
        self.assertEqual(self.index()["status"], "stale", err)
        self.assertIn("::warning::Forecast is stale", out)

    def test_stop_signal_falls_back_to_last_good(self):
        """What `timeout` (in deploy.yml) or the runner sends when the step runs too long."""
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=sig.name):
                (self.out / "forecast.json").unlink(missing_ok=True)
                # Each signal starts from no ledger: the one the previous subtest left reserves only the day's
                # remaining scheduled runs, so late in the UTC day this step would keep last good without asking.
                (self.cache / "ledger.json").unlink(missing_ok=True)
                proc = self.start_step(hard_seconds=600)
                self.assertTrue(self.server.hit.wait(15), "the step never reached Open-Meteo")
                time.sleep(0.3)  # stuck in the header read
                proc.send_signal(sig)
                out, err = proc.communicate(timeout=10)
                self.assertEqual(self.index()["status"], "stale", err)

    def run_like_the_runner(self, py):
        """The forecast step's `run:` line from deploy.yml, as the runner runs it (`bash -eo pipefail <file>`), with
        `python pipeline/build_forecast.py` replaced by `py` and the time limits scaled down to seconds; then the
        workflow's ensure step. Returns the forecast.json the site would deploy with."""
        wf = (HERE.parents[1] / ".github" / "workflows" / "deploy.yml").read_text()
        step = wf.split("- name: Build forecast")[1].split("\n      - ")[0]
        run = re.search(r"run: (.+)", step).group(1)
        run = re.sub(r"--kill-after=\d+s \d+m", "--kill-after=1s 2s", run)
        run = run.replace("python pipeline/build_forecast.py", f"{sys.executable} {py}")
        script = self.dir / "step.sh"
        script.write_text(run + "\n")
        t0 = time.monotonic()
        subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)], timeout=30,
                       env={**os.environ, "FAKE_ENGINE_MODE": "ok"}, capture_output=True)
        self.assertLess(time.monotonic() - t0, 6)
        orphans = subprocess.run(["pgrep", "-f", str(py)], capture_output=True, text=True).stdout.split()
        self.assertEqual(orphans, [], "nothing from the step is left running while the cache is saved")
        self.assertRegex(wf, r"run: python pipeline/build_forecast\.py --ensure\n")
        subprocess.run([sys.executable, str(HERE.parent / "build_forecast.py"), "--ensure", "--out", str(self.out),
                        "--cache", str(self.cache)], check=True, capture_output=True, timeout=30)
        return self.index()

    def test_the_workflow_stops_a_stuck_step_and_republishes_last_good(self):
        """The runner signals only the step's shell on a step timeout, so a stuck python would be orphaned (the
        loop-2 SRE repro). `timeout` in the step stops python first, and python falls back on SIGTERM."""
        self.start_step(hard_seconds=600).kill()  # writes step.py and starts the trickling server
        (self.out / "forecast.json").unlink(missing_ok=True)
        index = self.run_like_the_runner(self.dir / "step.py")
        self.assertEqual((index["status"], index["staleReason"]), ("stale", "the forecast step was stopped (SIGTERM)"))

    def test_the_workflow_kills_an_unresponsive_step_and_ensure_republishes_last_good(self):
        py = self.dir / "deaf.py"
        py.write_text("import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)\n")
        index = self.run_like_the_runner(py)
        self.assertEqual((index["status"], index["staleReason"]), ("stale", "the forecast step did not finish"))

    def test_ensure_republishes_last_good_when_the_step_left_nothing(self):
        self.assertEqual(bf.ensure(self.cache, self.out, datetime.now(timezone.utc)), "stale")
        self.assertEqual(self.index()["status"], "stale")
        self.assertTrue(any((self.out / "forecast").iterdir()), "detail files come back from last-good")

    def test_ensure_leaves_a_finished_forecast_alone(self):
        (self.out / "forecast.json").write_text(json.dumps({"status": "ok", "built": "x", "sites": {}}))
        self.assertIsNone(bf.ensure(self.cache, self.out, datetime.now(timezone.utc)))
        self.assertEqual(self.index()["status"], "ok")

    def test_ensure_replaces_a_half_written_forecast(self):
        (self.out / "forecast.json").write_text('{"status": "ok", "sit')
        bf.ensure(self.cache, self.out, datetime.now(timezone.utc))
        self.assertEqual(self.index()["status"], "stale")

    def test_ensure_from_the_command_line(self):
        r = subprocess.run([sys.executable, str(HERE.parent / "build_forecast.py"), "--ensure", "--out", str(self.out),
                            "--cache", str(self.cache)], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.index()["status"], "stale")
        self.assertIn("::warning::The forecast step left no forecast.json", r.stdout)


class NoForecastStations(Base):
    """SRE2-4: when no station qualifies (e.g. NRCS stops sending `elevation`, so every station has elev 0), the step
    tries last-good before writing "unavailable", like every other failure path (ruling Q6)."""

    def test_no_qualifying_station_tries_last_good(self):
        sts = [{**s, "elev": 0} for s in idaho(3)]
        self.stations(sts)
        self.seed_last_good(stamp(NOW - timedelta(hours=3)), [s["t"] for s in sts])
        with FakeEngine("ok"):
            status = bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch(sts))
        self.assertEqual(status, "stale")

    def test_no_qualifying_station_and_no_last_good_is_unavailable(self):
        self.stations([{**s, "elev": 0} for s in idaho(3)])
        with FakeEngine("ok"):
            self.assertEqual(bf.build(self.out, ["ID"], FAKE_ENGINE, self.cache, NOW, self.fetch([])), "unavailable")


if __name__ == "__main__":
    unittest.main()

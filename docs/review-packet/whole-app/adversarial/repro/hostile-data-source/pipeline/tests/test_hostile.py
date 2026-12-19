"""Adversarial review (hostile data source): malformed or malicious NRCS / Open-Meteo responses and cache contents.

Every test asserts what the spec requires (docs/review-packet/whole-app/specs.md T*, F*, W*, interim rulings);
a failing test is a confirmed finding. No network: upstreams are stubbed or served from 127.0.0.1.
"""
import csv
import io
import json
import pathlib
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_data as bd  # noqa: E402
import build_forecast as bf  # noqa: E402
import openmeteo as om  # noqa: E402
import snotel_api  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
ENGINE = next((p for p in (ROOT / "engine/target/release/snow-engine", ROOT / "engine/target/debug/snow-engine")
               if p.exists()), None)
MODELS = ["ecmwf_ifs025", "gfs_seamless"]
GOOD = {"t": "490:ID:SNTL", "name": "Galena Summit", "st": "ID", "elev": 8790, "lat": 43.87, "lon": -114.71,
        "dDepth3": 2.0}
OTHER = {**GOOD, "t": "978:ID:SNTL", "name": "Bogus Basin"}


def strict_json(text):
    """Parse like a browser's JSON.parse: NaN / Infinity / -Infinity are syntax errors."""
    def bad(tok):
        raise ValueError(f"not valid JSON: {tok}")
    return json.loads(text, parse_constant=bad)


def nrcs_station(t, **kw):
    return {"stationTriplet": t, "name": "Somewhere", "stateCode": "ID", "elevation": 7000,
            "latitude": 43.8, "longitude": -114.7, **kw}


def nrcs_daily(values):
    """build_data.daily() stub. values: {triplet: {element: {date: (value, median)}}}."""
    return lambda batch, *a, **k: {t: values[t] for t in batch if t in values}


class BuildDataHostile(unittest.TestCase):
    """build_data.py with a stubbed NRCS (stations() and daily())."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.tmp.name)
        # Same layout as the repo: <root>/pipeline/{hubs.json,data/drive_times.json}, <root>/web/public/data.
        (base / "pipeline" / "data").mkdir(parents=True)
        shutil.copy(ROOT / "pipeline" / "hubs.json", base / "pipeline" / "hubs.json")
        shutil.copy(ROOT / "pipeline" / "data" / "drive_times.json", base / "pipeline" / "data" / "drive_times.json")
        self.root, self.out = base / "pipeline", base / "web" / "public" / "data"
        self._saved = (bd.ROOT, bd.stations, bd.daily)
        bd.ROOT = self.root
        today = datetime.now().date()
        self.d0, self.d1 = (today - timedelta(days=1)).isoformat(), today.isoformat()

    def tearDown(self):
        bd.ROOT, bd.stations, bd.daily = self._saved
        self.tmp.cleanup()

    def run_build(self, sts, values):
        bd.stations = lambda st: sts if st == "ID" else []
        bd.daily = nrcs_daily(values)
        bd.build(self.out, ["ID"])

    def test_one_out_of_range_number_keeps_every_output_valid_json(self):
        """T6 'Treat bad values as missing'; F4 'never publish garbage'. `1e999` is valid JSON; Python reads it as
        inf and json.dumps writes the bare token Infinity, which the browser's JSON.parse rejects, so the whole
        page shows 'Couldn't load snow data' (App.tsx:36)."""
        t = "490:ID:SNTL"
        vals = {t: {"SNWD": {self.d1: (json.loads("1e999"), None)}, "WTEQ": {self.d1: (10.0, 12.0)}}}
        self.run_build([nrcs_station(t)], vals)
        text = (self.out / "stations.json").read_text()
        try:
            strict_json(text)
        except ValueError as e:
            self.fail(f"stations.json is not valid JSON for the browser ({e}); the whole site fails to load")

    def test_triplet_cannot_write_outside_series(self):
        """T5 'triplet only used in file names after validation'; R7. A station whose triplet is
        '../../../../pipeline/data/drive:times:SNTL' overwrites the committed drive-time table before build_data
        reads it, so every hub publishes an empty drive table (0 sites in range, everywhere)."""
        evil = "../../../../pipeline/data/drive:times:SNTL"
        good = "490:ID:SNTL"
        vals = {good: {"SNWD": {self.d1: (40.0, None)}}}
        before = (self.root / "data" / "drive_times.json").read_text()
        self.run_build([nrcs_station(good), nrcs_station(evil)], vals)
        after = (self.root / "data" / "drive_times.json").read_text()
        hubs = json.loads((self.out / "hubs.json").read_text())
        stations_in_range = sum(len(h["drive"]) for h in hubs)
        self.assertEqual(before, after, "committed drive_times.json was overwritten by a station's series file")
        self.assertGreater(stations_in_range, 0, "published hubs.json has no drive times for any hub")

    def test_station_metadata_and_values_are_validated(self):
        """T5: lat/lon finite and inside the western US; triplet ^\\d+:[A-Z]{2}:SNTL$. T6: depth and SWE >= 0,
        physically plausible. Here: latitude 91 (MapLibre's LngLat throws on it, see the vitest), a negative
        depth, and a 0.001" median that turns 10" of SWE into 1,000,000% of normal."""
        sts = [nrcs_station("490:ID:SNTL", latitude=91.0), nrcs_station("491:ID:SNTL")]
        vals = {"490:ID:SNTL": {"SNWD": {self.d1: (30.0, None)}},
                "491:ID:SNTL": {"SNWD": {self.d1: (-40.0, None)}, "WTEQ": {self.d1: (10.0, 0.001)}}}
        self.run_build(sts, vals)
        recs = {r["t"]: r for r in json.loads((self.out / "stations.json").read_text())}
        problems = []
        if "490:ID:SNTL" in recs and not -90 <= recs["490:ID:SNTL"]["lat"] <= 90:
            problems.append(f"lat {recs['490:ID:SNTL']['lat']} published")
        r = recs.get("491:ID:SNTL", {})
        if (r.get("depth") or 0) < 0:
            problems.append(f"depth {r['depth']} published")
        if (r.get("pctMed") or 0) > 1000:
            problems.append(f"pctMed {r['pctMed']} published")
        self.assertEqual(problems, [])


@unittest.skipIf(ENGINE is None, "engine not built (cargo build --release in engine/)")
class BuildForecastHostile(unittest.TestCase):
    NOW = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = pathlib.Path(self.tmp.name) / "data"
        self.cache = pathlib.Path(self.tmp.name) / "cache"
        self.out.mkdir()
        (self.out / "stations.json").write_text(json.dumps([GOOD, OTHER]))
        self._log, bf.log = bf.log, lambda m: None

    def tearDown(self):
        bf.log = self._log
        self.tmp.cleanup()

    def forecast(self):
        start = datetime(2026, 12, 17, tzinfo=timezone.utc)
        times = [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(216)]
        hourly = {"time": times}
        for m in MODELS:
            hourly[f"precipitation_{m}"] = [0.01] * 216
            hourly[f"temperature_2m_{m}"] = [20.0] * 216
        return {"utc_offset_seconds": 0, "hourly": hourly}

    def history(self):
        return {"utc_offset_seconds": 0, "hourly": {"time": ["2026-12-01T00:00"],
                                                     "precipitation_previous_day1_gfs_seamless": [0.1]}}

    def test_one_stations_out_of_range_number_does_not_sink_every_station(self):
        """T18 'Per-station failures isolated; nothing in one station's data can abort the whole build';
        F40 'Only that station fails'. One `1e999` (valid JSON) in Bogus Basin's forecast."""
        bad = self.forecast()
        bad["hourly"]["precipitation_gfs_seamless"][5] = json.loads("1e999")
        fetch = {"forecast": lambda: ({GOOD["t"]: self.forecast(), OTHER["t"]: bad}, {}),
                 "history": lambda: ({}, {}), "obs": lambda: {}}
        status = bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, fetch)
        self.assertEqual(status, "ok", (self.out / "forecast.json").read_text()[:300])

    def test_poisoned_history_does_not_persist_across_runs(self):
        """T13 / F17: a bad cache entry is ignored and refetched. One station's verification history carries a
        non-finite number; it is saved to history-<day>.json.gz before the engine runs, and every later run that
        UTC day reuses it, so the forecast stays stale (then unavailable) until the day rolls over."""
        poisoned = self.history()
        poisoned["hourly"]["precipitation_previous_day1_gfs_seamless"] = [json.loads("1e999")]
        hist_calls = []

        def hist():
            hist_calls.append(1)
            return ({GOOD["t"]: self.history(), OTHER["t"]: poisoned}, {}) if len(hist_calls) == 1 \
                else ({GOOD["t"]: self.history(), OTHER["t"]: self.history()}, {})

        fetch = {"forecast": lambda: ({GOOD["t"]: self.forecast(), OTHER["t"]: self.forecast()}, {}),
                 "history": hist, "obs": lambda: {}}
        first = bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, fetch)
        later = bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW + timedelta(hours=3), fetch)
        self.assertEqual((first, later), ("unavailable", "ok"),
                         f"history fetched {len(hist_calls)}x; the poisoned cache entry was reused")


    def test_upstream_error_text_is_bounded_in_the_published_index(self):
        """T11 'Upstream error text ... <= 200 characters shown'; P4 forecast.json <= 150 KB gzip, loaded on every
        page view (App.tsx:38). A 400 is not retried (openmeteo.py:111) and its whole `reason` is copied into
        every station of the batch, then into index.failed, then published with status ok."""
        import random
        rnd = random.Random(1)
        reason = "HTTP 400: " + "".join(rnd.choice("abcdefghijklmnopqrstuvwxyz ") for _ in range(1_000_000))
        fetch = {"forecast": lambda: ({GOOD["t"]: self.forecast()}, {OTHER["t"]: reason}),
                 "history": lambda: ({}, {}), "obs": lambda: {}}
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, fetch), "ok")
        import gzip
        raw = (self.out / "forecast.json").read_bytes()
        self.assertLessEqual(len(gzip.compress(raw)), 150_000,
                             f"forecast.json is {len(raw):,} bytes ({len(gzip.compress(raw)):,} gzip) "
                             f"from one station's error text")


class ActionLogInjection(unittest.TestCase):
    def test_upstream_text_cannot_start_a_workflow_command(self):
        """TB10 / T17: what an upstream can reach in CI. Error text from Open-Meteo is logged verbatim; a newline
        in it starts a new log line, which the Actions runner parses as a workflow command (::error::,
        ::add-mask::, ::stop-commands::...)."""
        import urllib.error

        def opener(req, timeout=None):
            body = io.BytesIO(json.dumps({"error": True,
                                          "reason": "bad\n::error title=Deploy blocked::Rotate your secrets"}).encode())
            raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, body)
        lines = []
        om.fetch_batched("http://x", [GOOD], lambda c: om.forecast_query(c, MODELS), om.Budget(), 20,
                         log=lambda m: lines.extend(m.splitlines()), opener=opener, sleep=lambda s: None)
        self.assertFalse([ln for ln in lines if ln.lstrip().startswith("::")], lines)


class LastGoodCache(unittest.TestCase):
    """TB7 / T13: the Actions cache is restored from earlier runs and its last-good copy is republished."""

    NOW = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = pathlib.Path(self.tmp.name) / "cache"
        self.out = pathlib.Path(self.tmp.name) / "data"
        (self.cache / "last-good" / "forecast").mkdir(parents=True)
        self.out.mkdir()
        self._log, bf.log = bf.log, lambda m: None

    def tearDown(self):
        bf.log = self._log
        self.tmp.cleanup()

    def put(self, built):
        (self.cache / "last-good" / "forecast.json").write_text(json.dumps({"status": "ok", "built": built,
                                                                           "sites": {}}))

    def test_future_dated_last_good_is_not_republished_forever(self):
        """T13 'last-good built <= 24 h old'; F39 'Mark unavailable rather than show an old forecast'."""
        self.put("2099-01-01T00:00Z")
        self.assertFalse(bf.publish_last_good(self.cache, self.out, "down", self.NOW + timedelta(days=30)),
                         "a last-good dated in the future passes the 24-hour check on every run")

    def test_unreadable_last_good_time_falls_back_instead_of_crashing(self):
        """Q6 ruling 'no forecast failure may fail the deploy'; T13 'Unreadable -> ... unavailable'. A built time
        without a zone parses but can't be compared with an aware `now` (TypeError outside the try)."""
        self.put("2026-12-18T01:00")
        try:
            r = bf.fallback(self.cache, self.out, "down", self.NOW)
        except Exception as e:
            self.fail(f"fallback raised {type(e).__name__}: {e}; the step (and the deploy) fails")
        self.assertIn(r, ("stale", "unavailable"))


class _Trickle(BaseHTTPRequestHandler):
    """Sends a valid JSON body one byte at a time, each byte well inside the client's socket timeout."""
    body = b'{"latitude": 43.87, "hourly": {"time": []}}' + b" " * 20
    gap = 0.25

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        for b in self.body:
            try:
                self.wfile.write(bytes([b]))
                self.wfile.flush()
            except OSError:
                return
            time.sleep(self.gap)

    def log_message(self, *a):
        pass


class SlowUpstream(unittest.TestCase):
    """F2 / F7 / Q6: a slow upstream must not run the job into its 45-minute kill (which fails the deploy and
    saves no cache). The clients' `timeout` is per socket read, so a trickling server is never timed out."""

    def setUp(self):
        self.srv = HTTPServer(("127.0.0.1", 0), _Trickle)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_open_meteo_request_respects_its_timeout(self):
        t = time.monotonic()
        try:
            om.get(self.url, om.forecast_query([GOOD], MODELS), om.Budget(), tries=1, timeout=1)
        except om.OpenMeteoError:
            pass
        took = time.monotonic() - t
        # With the production timeout=120 and tries=4, the same trickle (1 byte per 119 s) lasts for days.
        self.assertLess(took, 3, f"a 1-second timeout request took {took:.1f}s")

    def test_nrcs_request_respects_its_timeout(self):
        t = time.monotonic()
        try:
            snotel_api.get_json(self.url, timeout=1, tries=1)
        except Exception:
            pass
        took = time.monotonic() - t
        self.assertLess(took, 3, f"a 1-second timeout request took {took:.1f}s")


class OpenMeteoResponseOrder(unittest.TestCase):
    def test_responses_are_matched_to_the_station_they_describe(self):
        """T9 validates the location count only. Open-Meteo echoes each location's latitude/longitude; if the
        list comes back in a different order, every station silently gets another station's forecast."""
        a, b = {**GOOD, "lat": 43.87, "lon": -114.71}, {**OTHER, "lat": 43.76, "lon": -116.1}
        swapped = [{"latitude": 43.76, "longitude": -116.1}, {"latitude": 43.87, "longitude": -114.71}]

        def opener(req, timeout=None):
            return io.BytesIO(json.dumps(swapped).encode())
        out, failed = om.fetch_batched("http://x", [a, b], lambda c: om.forecast_query(c, MODELS), om.Budget(), 20,
                                       log=lambda m: None, opener=opener, sleep=lambda s: None)
        got = {t: (r["latitude"], r["longitude"]) for t, r in out.items()}
        self.assertNotEqual(got.get(a["t"]), (43.76, -116.1), "Galena was given Bogus Basin's forecast")


class SnotelCsv(unittest.TestCase):
    def test_csv_cells_do_not_start_a_formula(self):
        """T19: 'CSV cells not starting with =, +, -, @'. A station name from NRCS lands in a spreadsheet."""
        spec = __import__("importlib.util").util.spec_from_file_location(
            "snotel_cli", ROOT / ".claude/skills/snotel-data/scripts/snotel.py")
        cli = __import__("importlib.util").util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        buf = io.StringIO()
        saved, sys.stdout = sys.stdout, buf
        try:
            cli.write([{"triplet": "1:ID:SNTL", "name": '=HYPERLINK("http://example.invalid","x")'}],
                      ["triplet", "name"], None)
        finally:
            sys.stdout = saved
        rows = list(csv.DictReader(io.StringIO(buf.getvalue())))
        self.assertFalse(rows[0]["name"].startswith(("=", "+", "-", "@")), rows[0]["name"])


if __name__ == "__main__":
    unittest.main()

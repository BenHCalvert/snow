"""Review-packet gates for the pipeline, the workflow, and the committed data
(docs/review-packet/whole-app/packet/gates.md). Each test names the spec items it enforces
(docs/review-packet/whole-app/specs.md). A gate that fails against the current code is a finding: it is kept as
is and reported FAILING, never weakened to pass. No network: every NRCS/Open-Meteo call is stubbed.
"""
import ast
import contextlib
import gzip
import io
import json
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_data as bd  # noqa: E402
import build_forecast as bf  # noqa: E402
import metrics  # noqa: E402
import openmeteo as om  # noqa: E402
import snotel_api  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
ENGINE = next((p for p in (ROOT / "engine/target/release/snow-engine", ROOT / "engine/target/debug/snow-engine")
               if p.exists()), None)
WORKFLOW = ROOT / ".github/workflows/deploy.yml"
SKILL_SCRIPT = ROOT / ".claude/skills/snotel-data/scripts/snotel.py"
MODELS = ["ecmwf_ifs025", "gfs_seamless"]
GALENA = {"t": "490:ID:SNTL", "name": "Galena Summit", "st": "ID", "elev": 8790, "lat": 43.87, "lon": -114.71,
          "dDepth3": 2.0}
OTHER = {**GALENA, "t": "491:ID:SNTL", "name": "Other Idaho"}
IDAHO_STATIONS = 87  # docs/DECISIONS.md #14: "87 Idaho stations"


def om_forecast(now):
    """Minimal Open-Meteo forecast response: two models, light snow every hour, 20°F."""
    start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=1)
    times = [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(216)]
    hourly = {"time": times}
    for m in MODELS:
        hourly[f"precipitation_{m}"] = [0.01] * 216
        hourly[f"temperature_2m_{m}"] = [20.0] * 216
    return {"utc_offset_seconds": 0, "hourly": hourly}


def om_history(tag):
    return {"utc_offset_seconds": 0, "hourly": {"time": ["2026-12-01T00:00"], "tag": tag}}


def fake_engine(dirpath, on_models="real", on_build="real"):
    """A shell stand-in for snow-engine: each subcommand either runs the real engine or exits 1."""
    p = pathlib.Path(dirpath) / "fake-engine"
    lines = ["#!/bin/sh"]
    for cmd, mode in (("models", on_models), ("build", on_build)):
        if mode == "fail":
            lines.append(f'if [ "$1" = "{cmd}" ]; then echo "{cmd} broke" >&2; exit 1; fi')
    lines.append(f'exec "{ENGINE}" "$@"')
    p.write_text("\n".join(lines) + "\n")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return p


@unittest.skipIf(ENGINE is None, "engine not built (cargo build --release in engine/)")
class ForecastFailureModes(unittest.TestCase):
    """F6, F11, F13, F14, F15, T13/F17, Q6: build_forecast.py never fails the deploy and falls back as documented."""

    NOW = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.out = self.dir / "data"
        self.cache = self.dir / "cache"
        self.out.mkdir()
        (self.out / "stations.json").write_text(json.dumps([GALENA, OTHER]))
        self._log, bf.log = bf.log, lambda m: None

    def tearDown(self):
        bf.log = self._log
        self.tmp.cleanup()

    def fetch(self, now, history=None):
        hist = history or (lambda: ({GALENA["t"]: om_history("today"), OTHER["t"]: om_history("today")}, {}))
        return {"forecast": lambda: ({GALENA["t"]: om_forecast(now), OTHER["t"]: om_forecast(now)}, {}),
                "history": hist, "obs": lambda: {}}

    def good_build(self):
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch(self.NOW)), "ok")

    def status(self):
        return json.loads((self.out / "forecast.json").read_text())["status"]

    # G-P1  F13, Q6 ("An engine `models` failure should try last-good first, as the docstring says.")
    def test_f13_engine_models_failure_republishes_last_good(self):
        self.good_build()
        later = self.NOW + timedelta(hours=3)
        broken = fake_engine(self.dir, on_models="fail")
        status = bf.build(self.out, ["ID"], broken, self.cache, later, self.fetch(later))
        self.assertEqual(status, "stale", "a recent last-good build exists, so it should be republished as stale")
        self.assertEqual(self.status(), "stale")

    # G-P2  F14: the engine exits non-zero at `build` -> last good (<= 24 h) as stale; the deploy continues.
    def test_f14_engine_build_failure_falls_back(self):
        self.good_build()
        later = self.NOW + timedelta(hours=3)
        broken = fake_engine(self.dir, on_build="fail")
        self.assertEqual(bf.build(self.out, ["ID"], broken, self.cache, later, self.fetch(later)), "stale")
        self.assertEqual(self.status(), "stale")
        self.assertTrue((self.out / "forecast" / "490_ID.json").exists(), "detail files come back from last-good")

    # G-P3  F15, C30, Q6: the engine hanging past its timeout falls back instead of failing the step.
    def test_f15_engine_timeout_falls_back_instead_of_raising(self):
        self.good_build()
        later = self.NOW + timedelta(hours=3)
        real_run = subprocess.run

        def run(args, *a, **kw):
            if "build" in [str(x) for x in args]:
                raise subprocess.TimeoutExpired(args, kw.get("timeout", 600))
            return real_run(args, *a, **kw)

        with mock.patch.object(bf.subprocess, "run", run):
            try:
                status = bf.build(self.out, ["ID"], ENGINE, self.cache, later, self.fetch(later))
            except subprocess.TimeoutExpired as e:
                self.fail(f"engine timeout escaped build_forecast.build and would fail the deploy: {e!r}")
        self.assertIn(status, ("stale", "unavailable"))
        self.assertEqual(self.status(), status)

    # G-P4  Q6 ("no forecast failure may fail the deploy"), N3: a missing stations.json is a forecast failure.
    def test_q6_missing_stations_json_does_not_raise(self):
        (self.out / "stations.json").unlink()
        try:
            status = bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch(self.NOW))
        except Exception as e:  # noqa: BLE001
            self.fail(f"build_forecast.build raised {e!r}; the 'never fails the deploy' step would fail")
        self.assertIn(status, ("stale", "unavailable"))

    # G-P5  F11: part of today's history batch fails -> those stations use yesterday's cached history.
    def test_f11_partial_history_failure_uses_yesterdays_cache(self):
        yesterday = (self.NOW.date() - timedelta(days=1)).isoformat()
        self.cache.mkdir(parents=True)
        (self.cache / f"history-{yesterday}.json.gz").write_bytes(gzip.compress(json.dumps(
            {GALENA["t"]: om_history("yesterday"), OTHER["t"]: om_history("yesterday")}).encode()))
        partial = lambda: ({GALENA["t"]: om_history("today")}, {OTHER["t"]: "HTTP 502"})  # noqa: E731
        seen = {}
        real_run = subprocess.run

        def run(args, *a, **kw):
            args = [str(x) for x in args]
            if "build" in args:
                inp = json.loads(pathlib.Path(args[args.index("--input") + 1]).read_text())
                seen.update({s["t"]: s["history"] for s in inp["stations"]})
            return real_run(args, *a, **kw)

        with mock.patch.object(bf.subprocess, "run", run):
            bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch(self.NOW, history=partial))
        self.assertEqual((seen.get(GALENA["t"]) or {}).get("hourly", {}).get("tag"), "today")
        self.assertEqual((seen.get(OTHER["t"]) or {}).get("hourly", {}).get("tag"), "yesterday",
                         "the station whose history fetch failed should fall back to yesterday's cached history")

    # G-P6  T13, F17: an unreadable history cache is ignored and refetched; a corrupt last-good is never shown.
    def test_t13_f17_corrupt_cache_is_ignored(self):
        self.cache.mkdir(parents=True)
        (self.cache / f"history-{self.NOW.date().isoformat()}.json.gz").write_bytes(b"not gzip")
        calls = []
        f = self.fetch(self.NOW)
        f["history"] = lambda: (calls.append("history"), ({GALENA["t"]: om_history("x")}, {}))[1]
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, f), "ok")
        self.assertEqual(calls, ["history"])
        (self.cache / "last-good" / "forecast.json").write_text("{not json")
        down = {**f, "forecast": lambda: ({}, {GALENA["t"]: "down"})}
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, down), "unavailable")

    # G-P7  F6: an NRCS observations batch failing is logged and skipped (stations graded without observations).
    def test_f6_observation_batch_failure_is_not_fatal(self):
        with mock.patch.object(bf, "daily", side_effect=urllib.error.URLError("down")):
            self.assertEqual(bf.fetch_obs([GALENA, OTHER], "2026-10-01", "2026-12-18"), {})

    # G-P8  P12: the client keeps Open-Meteo calls under 500 per rolling minute.
    def test_p12_minute_budget_is_at_most_500(self):
        made = []
        real = om.Budget

        def budget(*a, **kw):
            b = real(*a, **kw)
            made.append(b.per_minute)
            return b

        with mock.patch.object(bf.openmeteo, "Budget", budget):
            bf.build(self.out, ["ID"], ENGINE, self.cache, self.NOW, self.fetch(self.NOW))
        self.assertTrue(made, "build_forecast should create a call budget")
        self.assertTrue(all(p <= 500 for p in made), made)


class OpenMeteoDailyBudget(unittest.TestCase):
    # G-P9  P12, F16, Q2 ruling: "total Open-Meteo calls stay under 10,000/day including the cache-miss case".
    def test_p12_daily_calls_stay_under_10000_even_when_the_cache_is_lost(self):
        sts = [GALENA] * IDAHO_STATIONS
        forecast = om.query_weight(om.forecast_query(sts, ["m"] * 8))
        start, end = bf.history_window(datetime(2026, 12, 18, tzinfo=timezone.utc))
        history = om.query_weight(om.history_query(sts, ["m"] * 8, start, end))
        runs = 24 // 3  # deploy.yml cron: every 3 hours
        worst = runs * (forecast + history)  # a failed job saves no cache, so every run refetches history
        self.assertLess(worst, 10_000, f"forecast {forecast:.0f}/run + history {history:.0f}/run x {runs} runs "
                                       f"= {worst:.0f} calls/day")


class SnapshotTrust(unittest.TestCase):
    """T5, T6, F1, F3, F4, C37: what build_data.py does with what NRCS sends."""

    TODAY = date.today().isoformat()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.out = self.base / "site" / "data"

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def meta(t, lat=44.0, lon=-115.0):
        return {"stationTriplet": t, "name": f"Station {t}", "stateCode": t.split(":")[1] if t.count(":") == 2
                else "ID", "latitude": lat, "longitude": lon, "elevation": 7000}

    def run_build(self, metas, values):
        def daily(triplets, elements, start, end, median=False):
            return {t: values(t) for t in triplets}

        with mock.patch.object(bd, "stations", lambda st: metas), mock.patch.object(bd, "daily", daily), \
                contextlib.redirect_stderr(io.StringIO()):
            bd.build(self.out, ["ID"])
        return {r["t"]: r for r in json.loads((self.out / "stations.json").read_text())}

    def ok_values(self, depth=40.0, swe=10.0):
        return lambda t: {"SNWD": {self.TODAY: (depth, None)}, "WTEQ": {self.TODAY: (swe, 12.0)}}

    # G-P10  T5, R7: a hostile triplet never writes outside data/series/.
    def test_t5_hostile_triplet_cannot_write_outside_series(self):
        self.run_build([self.meta("490:ID:SNTL"), self.meta("../../evil:ID:SNTL")], self.ok_values())
        outside = [p for p in self.base.rglob("*.json") if self.out not in p.parents]
        self.assertEqual(outside, [], "build_data.py wrote files outside its output directory")

    # G-P11  T5: invalid station metadata (bad triplet, coordinates outside the western US) is skipped.
    def test_t5_invalid_station_metadata_is_skipped(self):
        recs = self.run_build([self.meta("490:ID:SNTL"), self.meta("../../evil:ID:SNTL"),
                               self.meta("777:ID:SNTL", lat=0.0, lon=0.0)], self.ok_values())
        self.assertIn("490:ID:SNTL", recs)
        bad = sorted(t for t in recs if t != "490:ID:SNTL")
        self.assertEqual(bad, [], "T5 requires these stations to be skipped and logged")

    # G-P12  T6: physically impossible readings (negative depth or SWE) are treated as missing.
    def test_t6_negative_depth_and_swe_are_treated_as_missing(self):
        rec = self.run_build([self.meta("490:ID:SNTL")], self.ok_values(depth=-99.0, swe=-1.0))["490:ID:SNTL"]
        self.assertIsNone(rec["depth"], "negative snow depth was published")
        self.assertIsNone(rec["swe"], "negative SWE was published")

    # G-P13  F1, F4: NRCS down or malformed -> the step fails before anything is written (fail closed).
    def test_f1_f4_nrcs_down_or_malformed_fails_closed(self):
        with mock.patch.object(bd, "stations", side_effect=urllib.error.URLError("down")):
            with self.assertRaises(Exception):
                bd.build(self.out, ["ID"])
        self.assertFalse((self.out / "stations.json").exists())
        with mock.patch.object(snotel_api, "get_json", return_value=[{"stationTriplet": "1:ID:SNTL",
                                                                      "data": [{"values": []}]}]):
            with self.assertRaises(Exception):
                snotel_api.daily(["1:ID:SNTL"], ["SNWD"], "2026-12-01", "2026-12-18")

    # G-P14  F3, C37, Q4 ruling (keep `> 2 days`): a station missing from a batch is published faded/stale.
    def test_f3_c37_missing_station_is_stale(self):
        recs = self.run_build([self.meta("490:ID:SNTL"), self.meta("491:ID:SNTL")],
                              lambda t: self.ok_values()(t) if t == "490:ID:SNTL" else {})
        self.assertFalse(recs["490:ID:SNTL"]["stale"])
        self.assertTrue(recs["491:ID:SNTL"]["stale"])
        self.assertIsNone(recs["491:ID:SNTL"]["depth"])
        today = date(2026, 12, 18)
        self.assertFalse(metrics.is_stale("2026-12-16", today), "2 days old is not stale (code: > 2 days)")
        self.assertTrue(metrics.is_stale("2026-12-15", today))


class CommittedInputs(unittest.TestCase):
    # G-P15  T14: committed drive times are reviewed data: every entry within 8 hours, every hub has a table.
    def test_t14_drive_times_are_within_8_hours_for_every_hub(self):
        hubs = json.loads((ROOT / "pipeline/hubs.json").read_text())
        drive = json.loads((ROOT / "pipeline/data/drive_times.json").read_text())
        self.assertEqual(sorted(h["id"] for h in hubs), sorted(drive))
        for hub, table in drive.items():
            self.assertTrue(table, hub)
            for t, h in table.items():
                self.assertRegex(t, r"^\d+:[A-Z]{2}:SNTL$")
                self.assertTrue(0 <= h <= 8, f"{hub} -> {t}: {h} h")

    # G-P16  C47: "Python stays the fetcher, standard library only."
    def test_c47_pipeline_imports_only_the_standard_library(self):
        local = {p.stem for p in (ROOT / "pipeline").glob("*.py")}
        bad = []
        for p in sorted((ROOT / "pipeline").glob("*.py")) + [SKILL_SCRIPT]:
            for node in ast.walk(ast.parse(p.read_text())):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and node.module and node.level == 0 else []
                for n in names:
                    top = n.split(".")[0]
                    if top not in sys.stdlib_module_names and top not in local:
                        bad.append(f"{p.name}: {n}")
        self.assertEqual(bad, [])


class Workflow(unittest.TestCase):
    TEXT = WORKFLOW.read_text()

    # G-P17  C31, C54: "Data refreshes every 3 hours".
    def test_c31_c54_schedule_is_every_3_hours(self):
        crons = re.findall(r'cron:\s*"([^"]+)"', self.TEXT)
        self.assertEqual(len(crons), 1)
        self.assertEqual(crons[0].split()[1], "*/3")

    # G-P18  T17, Q16: third-party actions are pinned to a full commit SHA.
    def test_t17_actions_are_pinned_to_a_commit_sha(self):
        uses = re.findall(r"uses:\s*([^\s#]+)", self.TEXT)
        self.assertTrue(uses)
        unpinned = [u for u in uses if not u.startswith("./") and not re.search(r"@[0-9a-f]{40}$", u)]
        self.assertEqual(unpinned, [], "actions not pinned to a 40-character commit SHA")

    # G-P19  T17, Q16: `pages: write` and `id-token: write` only on the deploy job, not workflow-wide.
    def test_t17_write_permissions_are_scoped_to_the_deploy_job(self):
        top = self.TEXT.split("\njobs:")[0]
        build = self.TEXT.split("\n  build:")[1].split("\n  deploy:")[0]
        for scope, text in (("workflow level", top), ("build job", build)):
            for perm in ("pages: write", "id-token: write"):
                self.assertNotIn(perm, text, f"{perm} granted at {scope}")


def load_skill_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location("snotel_skill", SKILL_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ManualTools(unittest.TestCase):
    # G-P20  T15: OSRM durations are shape-checked; a negative duration aborts instead of being committed.
    def test_t15_negative_osrm_duration_aborts(self):
        with mock.patch.object(snotel_api, "get_json", return_value={"durations": [[0, -3600.0, 7200.0]]}), \
                mock.patch.object(snotel_api.time, "sleep"):
            try:
                hrs = snotel_api.drive_hours((43.6, -116.2), [(44.0, -115.0), (44.1, -115.1)])
            except Exception:  # noqa: BLE001
                return  # aborted: nothing would be written
        self.fail(f"negative OSRM duration accepted: {hrs}")

    # G-P21  T19: CSV cells from NRCS text never start with a spreadsheet formula character.
    def test_t19_csv_output_has_no_formula_cells(self):
        snotel = load_skill_script()
        hostile = {"stationTriplet": "1:ID:SNTL", "name": "=HYPERLINK(\"http://x\",\"go\")", "stateCode": "ID",
                   "elevation": 7000, "latitude": 44.0, "longitude": -115.0, "countyName": "@SUM(1)"}
        args = type("A", (), {"name": "hyperlink", "state": None, "out": None})()
        buf = io.StringIO()
        with mock.patch.object(snotel, "stations", return_value=[hostile]), contextlib.redirect_stdout(buf):
            snotel.cmd_find(args)
        cells = [c for row in buf.getvalue().splitlines()[1:] for c in row.split(",")]
        risky = [c for c in cells if c.strip('"')[:1] in ("=", "+", "-", "@")
                 and not re.fullmatch(r'"?-?\d+(\.\d+)?"?', c)]
        self.assertEqual(risky, [], "formula-like CSV cells")


if __name__ == "__main__":
    unittest.main()

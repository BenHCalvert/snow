"""Contract tests added by the future-maintainer review.

They pin the seams between the Python pipeline, the Rust engine, and the TypeScript front end, which share no
schema: the keys the pipeline writes into the engine input, the stations.json/meta.json fields web/src/types.ts
declares, the file names the engine and build_data.py must agree on, and the stale threshold (spec Q4: `> 2`
days, mirrored in web/src/live.ts).
"""
import contextlib
import io
import json
import pathlib
import re
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_data as bd  # noqa: E402
import build_forecast as bf  # noqa: E402
from metrics import is_stale  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
ENGINE = next((p for p in (ROOT / "engine/target/release/snow-engine", ROOT / "engine/target/debug/snow-engine")
               if p.exists()), None)
MODELS = ["ecmwf_ifs025", "gfs_seamless"]
NOW = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)
STATION = {"t": "490:ID:SNTL", "name": "Galena Summit", "st": "ID", "elev": 8790, "lat": 43.87, "lon": -114.71,
           "dDepth3": 2.0, "dDepth7": 9.0}


def ts_type_keys(name):
    """Field names of `export type <name> = { ... }` in web/src/types.ts (optional fields marked with '?')."""
    src = (ROOT / "web/src/types.ts").read_text()
    m = re.search(r"export type %s = \{([^\n]*?)\};" % name, src) or \
        re.search(r"export type %s = \{\n(.*?)\n\};" % name, src, re.S)
    body = m.group(1)
    body = re.sub(r"/\*\*.*?\*/", "", body, flags=re.S)
    body = re.sub(r"//[^\n]*", "", body)
    while re.search(r"\{[^{}]*\}", body):  # top-level fields only
        body = re.sub(r"\{[^{}]*\}", "", body)
    return {m.group(1): bool(m.group(2)) for m in re.finditer(r"(\w+)(\??):", body)}


def om_forecast(now):
    start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=1)
    times = [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(216)]
    hourly = {"time": times}
    for m in MODELS:
        hourly[f"precipitation_{m}"] = [0.01] * 216
        hourly[f"temperature_2m_{m}"] = [20.0] * 216
    return {"utc_offset_seconds": 0, "hourly": hourly}


def gauge(now, days=62):
    """NRCS-shaped observations: a PREC accumulation gaining 0.1" a day, with temperatures."""
    d0 = now.date() - timedelta(days=days)
    dates = [(d0 + timedelta(days=i)).isoformat() for i in range(days + 1)]
    return {"prec": {d: 5 + 0.1 * i for i, d in enumerate(dates)},
            "tmax": {d: 30.0 for d in dates}, "tmin": {d: 10.0 for d in dates}}


class StaleThreshold(unittest.TestCase):
    """Spec Q4 ruling: keep `> 2` days. web/src/live.ts applyLive uses the same rule."""

    def test_two_days_old_is_not_stale_three_is(self):
        today = date(2026, 11, 22)
        self.assertFalse(is_stale("2026-11-20", today))
        self.assertTrue(is_stale("2026-11-19", today))


@unittest.skipIf(ENGINE is None, "engine not built (cargo build in engine/)")
class EngineInput(unittest.TestCase):
    """What build_forecast.py writes must be what the engine reads (publish.rs StationInput); serde ignores
    unknown keys, so only an end-to-end check catches a rename."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = pathlib.Path(self.tmp.name) / "data"
        self.cache = pathlib.Path(self.tmp.name) / "cache"
        self.out.mkdir()
        (self.out / "stations.json").write_text(json.dumps([STATION]))
        self._log, bf.log = bf.log, lambda m: None

    def tearDown(self):
        bf.log = self._log
        self.tmp.cleanup()

    def fetch(self, history=True):
        hist_ok = ({STATION["t"]: {"utc_offset_seconds": 0, "hourly": {"time": ["2026-12-01T00:00"]}}}, {})
        return {"forecast": lambda: ({STATION["t"]: om_forecast(NOW)}, {}),
                "history": (lambda: hist_ok) if history else (lambda: ({}, {STATION["t"]: "down"})),
                "obs": lambda: {STATION["t"]: gauge(NOW)}}

    def detail(self):
        return json.loads((self.out / "forecast" / "490_ID.json").read_text())

    def test_observations_reach_the_engine(self):
        self.assertEqual(bf.build(self.out, ["ID"], ENGINE, self.cache, NOW, self.fetch()), "ok")
        graded = self.detail()["graded"]
        self.assertIsNotNone(graded, "the engine saw no gauge record: did the 'obs' key or its fields change?")
        self.assertGreaterEqual(graded["days"], 55)

    def test_recent_depth_change_is_the_3_day_change(self):
        bf.build(self.out, ["ID"], ENGINE, self.cache, NOW, self.fetch())
        self.assertEqual(self.detail()["ctx"]["recent"], STATION["dDepth3"])

    def test_failed_history_falls_back_to_yesterdays_cache(self):
        # Yesterday's run cached a (minimal, unusable) history for the station.
        bf.save_history_cache(self.cache, (NOW.date() - timedelta(days=1)).isoformat(),
                              {STATION["t"]: {"utc_offset_seconds": 0, "hourly": {"time": ["2026-12-01T00:00"]}}})
        bf.build(self.out, ["ID"], ENGINE, self.cache, NOW, self.fetch(history=False))
        idx = json.loads((self.out / "forecast.json").read_text())
        # The engine only warns about history it was given, so a warning proves yesterday's file was passed on.
        self.assertIn(STATION["t"], idx.get("warnings", {}))


class ObservationsAdapter(unittest.TestCase):
    """fetch_obs turns NRCS rows into the engine's ObsInput. Its keys must be the struct's fields (engine/src/obs.rs);
    otherwise serde fills them with empty defaults and every station silently grades nothing."""

    def test_fetch_obs_keys_are_the_engine_obs_fields(self):
        rs = (ROOT / "engine/src/obs.rs").read_text()
        body = re.search(r"pub struct ObsInput \{(.*?)\n\}", rs, re.S).group(1)
        fields = set(re.findall(r"pub (\w+):", body))
        nrcs = {"490:ID:SNTL": {"PREC": {"2026-12-01": (5.0, None), "2026-12-02": (5.2, None)},
                                "TMAX": {"2026-12-01": (30.0, None)}, "TMIN": {"2026-12-01": (None, None)}}}
        saved, bf.daily = bf.daily, lambda batch, *a, **k: nrcs
        try:
            out = bf.fetch_obs([{"t": "490:ID:SNTL"}], "2026-12-01", "2026-12-02")
        finally:
            bf.daily = saved
        self.assertEqual(set(out["490:ID:SNTL"]), fields)
        self.assertEqual(out["490:ID:SNTL"]["prec"], {"2026-12-01": 5.0, "2026-12-02": 5.2})
        self.assertEqual(out["490:ID:SNTL"]["tmin"], {})  # nulls dropped, not passed as None


class BuildDataContract(unittest.TestCase):
    """build_data.py has no other tests. Run it with NRCS stubbed and check what web/src/types.ts expects."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = pathlib.Path(self.tmp.name) / "data"
        today = date.today()
        self.today = today
        d = lambda n: (today - timedelta(days=n)).isoformat()  # noqa: E731
        meta = [{"stationTriplet": "490:ID:SNTL", "name": "Galena Summit", "stateCode": "ID", "elevation": 8790.0,
                 "latitude": 43.87, "longitude": -114.71},
                {"stationTriplet": "312:ID:SNTL", "name": "Old Sensor", "stateCode": "ID", "elevation": 7000.0,
                 "latitude": 44.0, "longitude": -115.0}]
        raw = {
            # SWE last reported today, depth last reported yesterday; medians differ by day.
            "490:ID:SNTL": {"WTEQ": {d(1): (4.0, 8.0), d(0): (5.0, 10.0)},
                            "SNWD": {d(4): (20, None), d(1): (24, None), d(0): (None, None)},
                            "TMAX": {d(0): (30.0, None)}, "TMIN": {d(0): (10.0, None)}},
            # Last heard from 10 days ago.
            "312:ID:SNTL": {"WTEQ": {d(10): (3.0, 6.0)}, "SNWD": {d(10): (15, None)}},
        }
        self._s, self._d = bd.stations, bd.daily
        bd.stations = lambda st: meta if st == "ID" else []
        bd.daily = lambda batch, *a, **k: {t: raw[t] for t in batch if t in raw}
        with contextlib.redirect_stderr(io.StringIO()):
            bd.build(self.out, ["ID"])
        self.records = {r["t"]: r for r in json.loads((self.out / "stations.json").read_text())}

    def tearDown(self):
        bd.stations, bd.daily = self._s, self._d
        self.tmp.cleanup()

    def test_station_records_have_exactly_the_fields_the_web_type_declares(self):
        declared = ts_type_keys("Station")
        required = {k for k, optional in declared.items() if not optional}
        for r in self.records.values():
            self.assertEqual(required - set(r), set(), "web/src/types.ts Station expects fields the pipeline lacks")
            self.assertEqual(set(r) - set(declared), set(), "pipeline writes fields web/src/types.ts doesn't know")

    def test_meta_matches_the_web_type(self):
        meta = json.loads((self.out / "meta.json").read_text())
        self.assertEqual(set(meta), set(ts_type_keys("Meta")))

    def test_series_matches_the_web_type(self):
        s = json.loads((self.out / "series" / "490_ID.json").read_text())
        self.assertEqual(set(s), set(ts_type_keys("Series")))

    def test_pct_of_median_uses_the_median_for_the_swe_date(self):
        self.assertEqual(self.records["490:ID:SNTL"]["pctMed"], 50)  # 5.0 / 10.0, not 5.0 / 8.0

    def test_stale_flag_is_computed(self):
        self.assertTrue(self.records["312:ID:SNTL"]["stale"])
        self.assertFalse(self.records["490:ID:SNTL"]["stale"])

    @unittest.skipIf(ENGINE is None, "engine not built (cargo build in engine/)")
    def test_series_and_forecast_detail_use_the_same_file_name(self):
        """SiteDetail.tsx and ForecastPanel.tsx each rebuild this name from the triplet; the two writers must agree."""
        sts = json.loads((self.out / "stations.json").read_text())
        (self.out / "stations.json").write_text(json.dumps([{**s, "dDepth3": s["dDepth3"]} for s in sts]))
        log, bf.log = bf.log, lambda m: None
        try:
            fc = {"forecast": lambda: ({t: om_forecast(NOW) for t in self.records}, {}),
                  "history": lambda: ({}, {}), "obs": lambda: {}}
            bf.build(self.out, ["ID"], ENGINE, pathlib.Path(self.tmp.name) / "cache", NOW, fc)
        finally:
            bf.log = log
        series = sorted(p.name for p in (self.out / "series").iterdir())
        details = sorted(p.name for p in (self.out / "forecast").iterdir())
        self.assertEqual(series, details)


if __name__ == "__main__":
    unittest.main()

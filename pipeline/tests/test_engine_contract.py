"""The input build_forecast.py sends the engine matches what the engine reads (future-maintainer review M-1; specs C6,
C11, T18).

The contract is string keys here and serde structs in engine/src/publish.rs and engine/src/obs.rs, where unknown
keys are accepted. A key renamed on one side only (say `obs` to `observed`) would build fine and quietly weight every
station without its own verification. These tests run the pipeline's real input builder, NRCS parsing included, for
one station with a forecast, history and observations, and check:
  - every key it sends is a key the engine reads, and every key the engine reads is sent (read from the Rust source,
    so no engine build is needed);
  - with the real engine (when built), the station is graded: its history met its observations, and the build
    names no ignored key (the engine lists those in `warnings`, engine/tests/maintainer_loop2.rs).
"""
import json
import pathlib
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import build_forecast as bf  # noqa: E402
import snotel_api  # noqa: E402
from test_failure_modes import FAKE_ENGINE, REAL_ENGINE, FakeEngine  # noqa: E402

ROOT = HERE.parents[1]
NOW = datetime(2026, 12, 18, 5, 30, tzinfo=timezone.utc)
STATION = {"t": "490:ID:SNTL", "name": "Galena Summit", "st": "ID", "elev": 8790, "lat": 43.87, "lon": -114.71,
           "dDepth3": 2.0}
MODELS = ["ecmwf_ifs025", "gfs_seamless"]
OPTIONS = {"bias_correct"}  # engine settings the pipeline leaves at their default (docs/DECISIONS.md #14)


def serde_keys(path, struct):
    """The JSON keys serde reads for a Rust struct: its `pub` fields, renamed by `#[serde(rename = "...")]`, without
    `#[serde(skip)]` ones."""
    src = (ROOT / path).read_text()
    m = re.search(rf"((?:#\[.*\]\n)*)pub struct {struct} \{{\n(.*?)\n\}}", src, re.S)
    assert m, f"struct {struct} not found in {path}"
    assert "rename_all" not in m.group(1) and "flatten" not in m.group(2), f"{struct}: update serde_keys()"
    keys, attrs = [], ""
    for line in m.group(2).splitlines():
        line = line.strip()
        if line.startswith("#[serde"):
            attrs += line
        elif f := re.match(r"pub (\w+):", line):
            if not re.search(r"serde\((?:[^)]*,\s*)?skip\s*[,)]", attrs):
                r = re.search(r'rename\s*=\s*"([^"]+)"', attrs)
                keys.append(r.group(1) if r else f.group(1))
            attrs = ""
    return keys


def hourly(start, days, fields):
    t0 = datetime.fromisoformat(start).replace(tzinfo=timezone.utc)
    n = days * 24
    out = {"time": [(t0 + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(n)]}
    for name, value in fields.items():
        out[name] = [value] * n
    return {"latitude": STATION["lat"], "longitude": STATION["lon"], "utc_offset_seconds": 0, "hourly": out}


def forecast():
    """Open-Meteo forecast for the two models: light snow every hour at 20°F."""
    fields = {f"{v}_{m}": x for m in MODELS for v, x in (("precipitation", 0.01), ("temperature_2m", 20.0))}
    return hourly((NOW.date() - timedelta(days=1)).isoformat(), 9, fields)


def history():
    """Open-Meteo Previous Runs over the verification window: each model's lead-1 forecast, 0.24" a day."""
    start, end = bf.history_window(NOW)
    days = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days + 1
    fields = {f"{v}_{m}": x for m in MODELS
              for v, x in (("precipitation_previous_day1", 0.01), ("temperature_2m_previous_day1", 20.0))}
    return hourly(start, days, fields)


def nrcs_daily(url, **kw):
    """The AWDB answer to fetch_obs's request: PREC accumulating 0.2" a day, highs 30°F and lows 10°F."""
    first = NOW.date() - timedelta(days=bf.WINDOW_DAYS + 2)
    dates = [(first + timedelta(days=i)).isoformat() for i in range(bf.WINDOW_DAYS + 3)]
    series = {"PREC": [round(5 + 0.2 * i, 2) for i in range(len(dates))], "TMAX": [30.0] * len(dates),
              "TMIN": [10.0] * len(dates)}
    return [{"stationTriplet": STATION["t"], "data": [
        {"stationElement": {"elementCode": code}, "values": [{"date": d, "value": v} for d, v in zip(dates, vals)]}
        for code, vals in series.items()]}]


class EngineInputContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = pathlib.Path(self.tmp.name)
        self.out, self.cache, self.capture = d / "data", d / "cache", d / "engine-input.json"
        self.out.mkdir()
        self.cache.mkdir()
        (self.out / "stations.json").write_text(json.dumps([STATION]))
        (self.cache / "ledger.json").write_text(json.dumps({"day": NOW.date().isoformat(), "calls": 0,
                                                            "history_tries": 0}))
        self._log, bf.log = bf.log, lambda m: None

    def tearDown(self):
        bf.log = self._log
        self.tmp.cleanup()

    def build(self, engine):
        fetch = {"forecast": lambda: ({STATION["t"]: forecast()}, {}),
                 "history": lambda: ({STATION["t"]: history()}, {})}
        # Observations go through the pipeline's own NRCS parsing (fetch_obs -> snotel_api.daily).
        with mock.patch.object(snotel_api, "get_json", nrcs_daily):
            return bf.build(self.out, ["ID"], engine, self.cache, NOW, fetch)

    def sent(self):
        with FakeEngine("ok", capture=self.capture):
            self.assertEqual(self.build(FAKE_ENGINE), "ok")
        return json.loads(self.capture.read_text())

    def test_the_input_has_exactly_the_keys_the_engine_reads(self):
        inp = self.sent()
        engine = serde_keys("engine/src/publish.rs", "BuildInput")
        self.assertEqual(sorted(inp), sorted(k for k in engine if k not in OPTIONS))
        (station,) = inp["stations"]
        self.assertEqual(sorted(station), sorted(serde_keys("engine/src/publish.rs", "StationInput")),
                         "the pipeline and the engine (StationInput) disagree on a station's keys")
        self.assertEqual(sorted(station["obs"]), sorted(serde_keys("engine/src/obs.rs", "ObsInput")),
                         "the pipeline's observations and the engine's ObsInput disagree")

    def test_every_part_of_the_station_reaches_the_engine(self):
        (station,) = self.sent()["stations"]
        self.assertEqual(station["t"], STATION["t"])
        self.assertEqual(station["offset_h"], -7)
        self.assertEqual(station["recent"], 2.0)
        self.assertIn("hourly", station["forecast"])
        self.assertIn("hourly", station["history"])
        self.assertEqual(len(station["obs"]["prec"]), bf.WINDOW_DAYS + 3)
        self.assertEqual(set(station["obs"]["tmax"].values()), {30.0})

    @unittest.skipIf(REAL_ENGINE is None, "engine not built (cargo build --release in engine/)")
    def test_the_real_engine_grades_the_station_and_ignores_nothing(self):
        self.assertEqual(self.build(REAL_ENGINE), "ok")
        index = json.loads((self.out / "forecast.json").read_text())
        self.assertEqual(index["warnings"], {}, "the engine ignored part of the pipeline's input")
        self.assertEqual(index["failed"], {})
        detail = json.loads((self.out / "forecast" / "490_ID.json").read_text())
        self.assertEqual(detail["graded"]["days"], bf.WINDOW_DAYS, "observations reached the engine")
        graded = {row["id"]: row["n"] for row in detail["board"]}
        self.assertTrue(all(graded.get(m, 0) > 0 for m in MODELS), f"history met observations: {graded}")


if __name__ == "__main__":
    unittest.main()

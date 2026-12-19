"""build_data.py against hostile or odd NRCS answers (specs T5, T6, F4, C37 with ruling Q4, the loop-1 M7 ruling for
NRCS), and its non-blocking warnings when the snapshot looks much thinner than usual (SRE-10; ruling Q12, which
would block the deploy, is undecided). NRCS is stubbed: stations() and daily() are replaced.
"""
import contextlib
import io
import json
import pathlib
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_data as bd  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
NOW = datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)
D0, D1 = "2026-12-17", "2026-12-18"


def strict_json(text):
    """Parse like a browser's JSON.parse: NaN / Infinity / -Infinity are syntax errors."""
    def bad(tok):
        raise ValueError(f"not valid JSON: {tok}")
    return json.loads(text, parse_constant=bad)


def nrcs_station(t, **kw):
    return {"stationTriplet": t, "name": "Somewhere", "stateCode": t.split(":")[1] if t.count(":") == 2 else "ID",
            "elevation": 7000, "latitude": 43.8, "longitude": -114.7, **kw}


class Snapshot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = pathlib.Path(self.tmp.name)
        # Same layout as the repo: <root>/pipeline/{hubs.json,data/drive_times.json}, <root>/web/public/data.
        (base / "pipeline" / "data").mkdir(parents=True)
        shutil.copy(ROOT / "pipeline" / "hubs.json", base / "pipeline" / "hubs.json")
        shutil.copy(ROOT / "pipeline" / "data" / "drive_times.json", base / "pipeline" / "data" / "drive_times.json")
        self.base, self.root, self.out = base, base / "pipeline", base / "web" / "public" / "data"
        p = mock.patch.object(bd, "ROOT", self.root)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def run_build(self, sts, values, states=("ID",), now=NOW):
        """values: {triplet: {element: {date: (value, median)}}}. Returns (records by triplet, Actions log)."""
        log = io.StringIO()
        with mock.patch.object(bd, "stations", lambda st: [s for s in sts if s.get("stateCode") == st]), \
                mock.patch.object(bd, "daily", lambda batch, *a, **k: {t: values[t] for t in batch if t in values}), \
                contextlib.redirect_stdout(log), contextlib.redirect_stderr(io.StringIO()):
            bd.build(self.out, list(states), now=now)
        return {r["t"]: r for r in strict_json((self.out / "stations.json").read_text())}, log.getvalue()


class HostileNrcs(Snapshot):
    def test_out_of_range_numbers_keep_every_output_valid_json(self):  # H2, T6, F4
        t = "490:ID:SNTL"
        vals = {t: {"SNWD": {D1: (float("inf"), None)}, "WTEQ": {D1: (10.0, float("nan"))}}}
        recs, _ = self.run_build([nrcs_station(t, elevation=float("inf"))], vals)
        self.assertIsNone(recs[t]["depth"])
        self.assertIsNone(recs[t]["pctMed"])
        for p in self.out.rglob("*.json"):
            strict_json(p.read_text())

    def test_triplet_cannot_write_outside_series(self):  # H1, T5, R7
        evil = "../../../../pipeline/data/drive:times:SNTL"
        before = (self.root / "data" / "drive_times.json").read_text()
        recs, _ = self.run_build([nrcs_station("490:ID:SNTL"), nrcs_station(evil, stateCode="ID"),
                                  nrcs_station("../../evil:ID:SNTL")], {"490:ID:SNTL": {"SNWD": {D1: (40.0, None)}}})
        self.assertEqual((self.root / "data" / "drive_times.json").read_text(), before)
        self.assertEqual(list(recs), ["490:ID:SNTL"])
        outside = [p for p in self.base.rglob("*.json") if self.out not in p.parents and p.parent != self.root
                   and p.parent != self.root / "data"]
        self.assertEqual(outside, [])
        hubs = json.loads((self.out / "hubs.json").read_text())
        self.assertGreater(sum(len(h["drive"]) for h in hubs), 0)

    def test_station_metadata_is_validated(self):  # H3, T5: bad coordinates or triplet -> skipped
        sts = [nrcs_station("490:ID:SNTL"), nrcs_station("491:ID:SNTL", latitude=91.0),
               nrcs_station("492:ID:SNTL", latitude=0.0, longitude=0.0),
               nrcs_station("493:ID:SNTL", longitude=float("nan")), nrcs_station("494:ID:SNTL", latitude="44"),
               nrcs_station("495:UT:SNTL", stateCode="ID"), nrcs_station("496:ID:SNTL\n")]
        recs, _ = self.run_build(sts, {})
        self.assertEqual(list(recs), ["490:ID:SNTL"])

    def test_negative_depth_and_swe_are_missing(self):  # M6, T6, loop-1 M7 ruling (NRCS)
        t = "491:ID:SNTL"
        vals = {t: {"SNWD": {D0: (30.0, None), D1: (-40.0, None)}, "WTEQ": {D0: (9.0, 10.0), D1: (-1.0, 10.0)}}}
        recs, _ = self.run_build([nrcs_station(t)], vals)
        self.assertEqual((recs[t]["depth"], recs[t]["swe"]), (30.0, 9.0), "the last valid reading is used")
        series = strict_json((self.out / "series" / "491_ID.json").read_text())
        self.assertNotIn(-40.0, series["cur"]["depth"])
        self.assertNotIn(-1.0, series["cur"]["swe"])

    def test_repeated_or_messy_states_publish_each_station_once(self):  # CC-13
        sts = [nrcs_station("1:ID:SNTL"), nrcs_station("2:ID:SNTL")]
        recs, _ = self.run_build(sts, {}, states=["ID", " id", "ID", ""])
        self.assertEqual(sorted(recs), ["1:ID:SNTL", "2:ID:SNTL"])
        raw = json.loads((self.out / "stations.json").read_text())
        self.assertEqual(len(raw), 2)


class Staleness(Snapshot):
    def test_judged_by_the_stations_own_date(self):  # SA-13, C37 with ruling Q4 (> 2 days)
        """At 01:17 UTC on Dec 19 it is still Dec 18 in Idaho: a station last reporting Dec 16 is 2 days old there."""
        t = "490:ID:SNTL"
        vals = {t: {"SNWD": {"2026-12-16": (50.0, None)}}}
        recs, _ = self.run_build([nrcs_station(t)], vals, now=datetime(2026, 12, 19, 1, 17, tzinfo=timezone.utc))
        self.assertFalse(recs[t]["stale"])
        recs, _ = self.run_build([nrcs_station(t)], vals, now=datetime(2026, 12, 19, 8, 17, tzinfo=timezone.utc))
        self.assertTrue(recs[t]["stale"], "3 days old in its own time zone")


class Warnings(Snapshot):
    """The snapshot still deploys, but the Actions log says what looks wrong."""

    STS = [nrcs_station(f"{i}:{st}:SNTL", latitude=40.0, longitude=-110.0) for st in ("ID", "CO") for i in range(50)]

    def test_a_state_with_no_stations_is_flagged(self):
        _, log = self.run_build([s for s in self.STS if s["stateCode"] != "CO"], {}, states=["ID", "CO"])
        self.assertIn("::warning::NRCS returned no stations for CO", log)

    def test_no_station_reporting_is_flagged(self):
        recs, log = self.run_build(self.STS, {}, states=["ID", "CO"])
        self.assertEqual(len(recs), 100)
        self.assertIn("::warning::Only 0 of 100 stations reported", log)

    def test_far_fewer_stations_than_the_hubs_list_is_flagged(self):
        drive = json.loads((ROOT / "pipeline" / "data" / "drive_times.json").read_text())
        some = sorted({t for table in drive.values() for t in table if t.split(":")[1] == "ID"})[:5]
        _, log = self.run_build([nrcs_station(t, latitude=44.0, longitude=-115.0) for t in some], {})
        self.assertRegex(log, r"::warning::Only 5 of the \d+ stations the hubs list")

    def test_a_normal_snapshot_is_quiet(self):
        drive = json.loads((ROOT / "pipeline" / "data" / "drive_times.json").read_text())
        ids = sorted({t for table in drive.values() for t in table if t.split(":")[1] == "ID"})
        vals = {t: {"SNWD": {D1: (40.0, None)}} for t in ids}
        _, log = self.run_build([nrcs_station(t, latitude=44.0, longitude=-115.0) for t in ids], vals)
        self.assertNotIn("::warning::", log)


if __name__ == "__main__":
    unittest.main()

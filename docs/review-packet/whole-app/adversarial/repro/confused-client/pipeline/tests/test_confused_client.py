"""Confused-client probes (adversarial review) for the pipeline CLIs and the snotel-data skill CLI.

No network: NRCS and OSRM are stubbed. Tests named test_finding_* fail at the reviewed SHA on purpose; each
docstring says what a confused caller sees.
"""
import contextlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_data as bd  # noqa: E402
import build_drive_times as bdt  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
SKILL = ROOT / ".claude" / "skills" / "snotel-data" / "scripts" / "snotel.py"


def load_snotel():
    spec = importlib.util.spec_from_file_location("snotel_skill", SKILL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def nrcs_data(url):
    """What NRCS returns for /data: element codes are always upper case and trimmed, whatever was asked."""
    from urllib.parse import parse_qs, urlparse
    q = parse_qs(urlparse(url).query)
    ts = q["stationTriplets"][0].split(",")
    els = [e.strip().upper() for e in q["elements"][0].split(",")]
    return [{"stationTriplet": t, "data": [
        {"stationElement": {"elementCode": e}, "values": [{"date": "2026-12-10", "value": 3.0}]} for e in els]}
        for t in ts]


def run_cli(mod, argv):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "argv", ["snotel.py", *argv]), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        mod.main()
    return out.getvalue(), err.getvalue()


class SnotelSkillCli(unittest.TestCase):
    def setUp(self):
        self.mod = load_snotel()

    def test_finding_elements_with_a_space_after_the_comma_drop_a_column_silently(self):
        """`--elements "WTEQ, SNWD"`: NRCS answers with SNWD, but the CSV column " SNWD" stays empty, exit 0."""
        with mock.patch.object(self.mod, "get_json", side_effect=nrcs_data):
            out, _ = run_cli(self.mod, ["data", "637:ID:SNTL", "--start", "2026-12-10", "--end", "2026-12-10",
                                        "--elements", "WTEQ, SNWD"])
        row = out.splitlines()[1].split(",")
        self.assertEqual(row[-1], "3.0", f"SNWD column is empty: {out!r}")

    def test_finding_lowercase_elements_give_all_empty_columns(self):
        """`--elements wteq,snwd`: NRCS accepts it and returns data; every value column is blank, exit 0."""
        with mock.patch.object(self.mod, "get_json", side_effect=nrcs_data):
            out, _ = run_cli(self.mod, ["data", "637:ID:SNTL", "--start", "2026-12-10", "--end", "2026-12-10",
                                        "--elements", "wteq,snwd"])
        self.assertIn("3.0", out.splitlines()[1], f"all columns empty: {out!r}")

    def test_duplicate_triplets_give_one_row_per_date(self):
        with mock.patch.object(self.mod, "get_json", side_effect=nrcs_data):
            out, _ = run_cli(self.mod, ["data", "637:ID:SNTL", "637:ID:SNTL", "--start", "2026-12-10",
                                        "--end", "2026-12-10"])
        self.assertEqual(len(out.splitlines()), 2)

    def test_near_radius_zero_is_ignored(self):
        """`--radius-mi 0` is falsy, so it silently becomes hours*65."""
        sts = [{"stationTriplet": "1:ID:SNTL", "name": "A", "stateCode": "ID", "latitude": 44.0, "longitude": -115.0}]
        with mock.patch.object(self.mod, "stations", return_value=sts), \
                mock.patch.object(self.mod, "drive_times", return_value=[(1.0, 50.0, 0)]):
            _, err = run_cli(self.mod, ["near", "--lat", "44", "--lon", "-115", "--hours", "2", "--radius-mi", "0"])
        self.assertIn("within 130 mi", err)

    def test_near_negative_or_nan_hours_make_no_routing_calls(self):
        sts = [{"stationTriplet": "1:ID:SNTL", "name": "A", "stateCode": "ID", "latitude": 44.5, "longitude": -115.0}]
        for h in ["-1", "nan", "0"]:
            with mock.patch.object(self.mod, "stations", return_value=sts), \
                    mock.patch.object(self.mod, "get_json") as gj:
                out, _ = run_cli(self.mod, ["near", "--lat", "44", "--lon", "-115", "--hours", h])
            gj.assert_not_called()
            self.assertEqual(len(out.splitlines()), 1, h)  # header only

    def test_bad_arguments_exit_2_with_usage(self):
        for argv in (["data", "637:ID:SNTL"], ["near", "--lat", "x", "--lon", "1"], ["nope"], [],
                     ["data", "637:ID:SNTL", "--start", "a", "--end", "b", "--duration", "hourly"]):
            with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(io.StringIO()):
                run_cli(self.mod, argv)
            self.assertEqual(cm.exception.code, 2, argv)


class BuildDataStates(unittest.TestCase):
    def fake_stations(self, st):
        return [{"stationTriplet": f"{i}:{st.strip().upper()}:SNTL", "name": f"S{i}", "stateCode": st.strip().upper(),
                 "elevation": 7000, "latitude": 44.0, "longitude": -115.0} for i in (1, 2)]

    def test_finding_repeated_state_publishes_duplicate_stations(self):
        """`--states ID,ID` (or "ID,UT," which NRCS reads as every state) writes each station twice to
        stations.json; the page then lists it twice under one React key."""
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(bd, "stations", side_effect=self.fake_stations), \
                mock.patch.object(bd, "daily", return_value={}), contextlib.redirect_stderr(io.StringIO()):
            bd.build(pathlib.Path(d), ["ID", "ID"])
            recs = json.loads((pathlib.Path(d) / "stations.json").read_text())
        ts = [r["t"] for r in recs]
        self.assertEqual(len(ts), len(set(ts)), f"duplicate triplets: {ts}")


class DriveTimesOnly(unittest.TestCase):
    def test_finding_empty_only_rebuilds_every_hub(self):
        """`--only ""` (an empty shell variable) is falsy, so every hub is re-routed and the file rewritten."""
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "data").mkdir()
            (root / "hubs.json").write_text(json.dumps([{"id": "a", "lat": 44, "lon": -115},
                                                        {"id": "b", "lat": 45, "lon": -116}]))
            (root / "data" / "drive_times.json").write_text(json.dumps({"a": {"x": 1.0}, "b": {"y": 2.0}}))
            routed = []
            with mock.patch.object(bdt, "ROOT", root), \
                    mock.patch.object(bdt, "stations", return_value=[]), \
                    mock.patch.object(bdt, "drive_hours", side_effect=lambda o, d: routed.append(o) or []), \
                    mock.patch.object(sys, "argv", ["build_drive_times.py", "--only", ""]), \
                    contextlib.redirect_stderr(io.StringIO()):
                bdt.main()
            after = json.loads((root / "data" / "drive_times.json").read_text())
        self.assertEqual(routed, [], f"routed {len(routed)} hubs and rewrote the file to {after}")


if __name__ == "__main__":
    unittest.main()

"""The hand-run tools: the snotel-data skill CLI (.claude/skills/snotel-data/scripts/snotel.py) and
build_drive_times.py (specs T15, T19, W11). NRCS and OSRM are stubbed.
"""
import contextlib
import csv
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import unittest
import zipfile
from unittest import mock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_drive_times as bdt  # noqa: E402
import snotel_api  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
SKILL = ROOT / ".claude" / "skills" / "snotel-data"


def load_snotel():
    spec = importlib.util.spec_from_file_location("snotel_skill", SKILL / "scripts" / "snotel.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def nrcs_data(url):
    """What NRCS returns for /data: element codes are always upper case and trimmed, whatever was asked."""
    q = parse_qs(urlparse(url).query)
    els = [e.strip().upper() for e in q["elements"][0].split(",")]
    return [{"stationTriplet": t, "data": [
        {"stationElement": {"elementCode": e}, "values": [{"date": "2026-12-10", "value": 3.0}]} for e in els]}
        for t in q["stationTriplets"][0].split(",")]


def number(v):
    try:
        float(v)
        return True
    except ValueError:
        return False


def run_cli(mod, argv):
    out = io.StringIO()
    with mock.patch.object(sys, "argv", ["snotel.py", *argv]), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(io.StringIO()):
        mod.main()
    return list(csv.DictReader(io.StringIO(out.getvalue())))


class SnotelSkillCli(unittest.TestCase):
    def setUp(self):
        self.mod = load_snotel()

    def data(self, elements):
        with mock.patch.object(self.mod, "get_json", side_effect=nrcs_data):
            return run_cli(self.mod, ["data", "637:ID:SNTL", "--start", "2026-12-10", "--end", "2026-12-10",
                                      "--elements", elements])

    def test_elements_with_spaces_or_lower_case(self):  # CC-11
        for elements in ("WTEQ, SNWD", "wteq,snwd", " WTEQ ,SNWD,"):
            rows = self.data(elements)
            self.assertEqual((rows[0]["WTEQ"], rows[0]["SNWD"]), ("3.0", "3.0"), elements)

    def test_csv_cells_do_not_start_a_formula(self):  # L7, T19
        hostile = {"stationTriplet": "1:ID:SNTL", "name": '=HYPERLINK("http://example.invalid","x")',
                   "stateCode": "ID", "elevation": 7000, "latitude": 44.0, "longitude": -115.0,
                   "countyName": "@SUM(1)", "beginDate": "+1"}
        args = type("A", (), {"name": "hyperlink", "state": None, "out": None})()
        out = io.StringIO()
        with mock.patch.object(self.mod, "stations", return_value=[hostile]), contextlib.redirect_stdout(out):
            self.mod.cmd_find(args)
        row = next(csv.DictReader(io.StringIO(out.getvalue())))
        self.assertEqual([k for k, v in row.items() if v[:1] in ("=", "+", "-", "@") and not number(v)], [])
        self.assertEqual(row["lon"], "-115.0", "numbers are written as numbers")

    def test_repeated_elements_give_one_column(self):  # SN-2, NM2 output columns
        with mock.patch.object(self.mod, "get_json", side_effect=nrcs_data):
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["snotel.py", "data", "637:ID:SNTL", "--start", "2026-12-10", "--end",
                                                 "2026-12-10", "--elements", "snwd, ,SNWD"]), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                self.mod.main()
        self.assertEqual(out.getvalue().splitlines()[0], "triplet,date,SNWD")

    def test_a_bad_request_is_not_retried(self):  # SN-1
        calls = []

        def urlopen(req, timeout=None):
            calls.append(req.full_url)
            raise HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(b"beginDate is after endDate"))
        with mock.patch("urllib.request.urlopen", urlopen), mock.patch.object(self.mod.time, "sleep") as slept:
            with self.assertRaises(HTTPError):
                self.mod.get_json("https://wcc.sc.egov.usda.gov/x")
        self.assertEqual((len(calls), slept.call_count), (1, 0))

    def test_errors_are_one_clear_line_and_a_non_zero_exit(self):  # SN-1, T19
        def bad_request(url):
            raise HTTPError(url, 400, "Bad Request", {}, io.BytesIO(b"bad\nthing"))
        for raised, expect in ((bad_request, "HTTP 400 Bad Request: bad thing"),
                               (URLError("Name or service not known"), "couldn't reach the server")):
            err = io.StringIO()
            with self.subTest(expect=expect), mock.patch.object(self.mod, "get_json", side_effect=raised), \
                    mock.patch.object(sys, "argv", ["snotel.py", "data", "637:ID:SNTL", "--start", "2026-12-01",
                                                    "--end", "2026-12-02"]), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                with self.assertRaises(SystemExit) as cm:
                    self.mod.main()
                self.assertEqual(cm.exception.code, 1)
                self.assertIn(expect, err.getvalue())
                self.assertNotIn("Traceback", err.getvalue())

    def test_start_after_end_is_a_usage_error_without_a_request(self):  # SN-1
        err = io.StringIO()
        with mock.patch.object(self.mod, "get_json") as get, \
                mock.patch.object(sys, "argv", ["snotel.py", "data", "637:ID:SNTL", "--start", "2026-12-10", "--end",
                                                "2026-12-01"]), contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                self.mod.main()
        self.assertNotEqual(cm.exception.code, 0)
        self.assertIn("is after --end", err.getvalue())
        get.assert_not_called()

    def test_packaged_skill_matches_the_source(self):
        """dist/snotel-data.skill is the zipped skill folder; it must ship the current files."""
        with zipfile.ZipFile(ROOT / "dist" / "snotel-data.skill") as z:
            for name in z.namelist():
                self.assertEqual(z.read(name), (SKILL.parent / name).read_bytes(), name)
            shipped = set(z.namelist())
        on_disk = {str(p.relative_to(SKILL.parent)) for p in SKILL.rglob("*") if p.is_file()
                   and "__pycache__" not in p.parts}
        self.assertEqual(shipped, on_disk)


class OsrmDurations(unittest.TestCase):
    def test_negative_duration_aborts(self):  # T15
        with mock.patch.object(snotel_api, "get_json", return_value={"durations": [[0, -3600.0, 7200.0]]}), \
                mock.patch.object(snotel_api.time, "sleep"):
            with self.assertRaises(ValueError):
                snotel_api.drive_hours((43.6, -116.2), [(44.0, -115.0), (44.1, -115.1)])

    def test_short_or_non_numeric_rows_abort(self):  # T15 shape check
        for row in ([0, 3600.0], [0, "1", 3600.0], [0, None, 3600.0, 1.0]):
            with mock.patch.object(snotel_api, "get_json", return_value={"durations": [row]}), \
                    mock.patch.object(snotel_api.time, "sleep"):
                with self.assertRaises(ValueError, msg=row):
                    snotel_api.drive_hours((43.6, -116.2), [(44.0, -115.0), (44.1, -115.1)])

    def test_unreachable_stays_none(self):
        with mock.patch.object(snotel_api, "get_json", return_value={"durations": [[0, None, 7200.0]]}), \
                mock.patch.object(snotel_api.time, "sleep"):
            self.assertEqual(snotel_api.drive_hours((43.6, -116.2), [(44.0, -115.0), (44.1, -115.1)]), [None, 2.0])


class DriveTimesOnly(unittest.TestCase):
    def test_empty_only_does_not_reroute_every_hub(self):  # CC-14
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "data").mkdir()
            (root / "hubs.json").write_text(json.dumps([{"id": "a", "lat": 44, "lon": -115},
                                                        {"id": "b", "lat": 45, "lon": -116}]))
            before = json.dumps({"a": {"x": 1.0}, "b": {"y": 2.0}})
            (root / "data" / "drive_times.json").write_text(before)
            routed = []
            with mock.patch.object(bdt, "ROOT", root), mock.patch.object(bdt, "stations", return_value=[]), \
                    mock.patch.object(bdt, "drive_hours", side_effect=lambda o, d: routed.append(o) or []), \
                    mock.patch.object(sys, "argv", ["build_drive_times.py", "--only", ""]):
                with self.assertRaises(SystemExit) as cm:
                    bdt.main()
            self.assertNotEqual(cm.exception.code, 0)
            self.assertEqual(routed, [])
            self.assertEqual((root / "data" / "drive_times.json").read_text(), before)


if __name__ == "__main__":
    unittest.main()

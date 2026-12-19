"""Pins for thresholds that cap upstream load or decide what users see, which mutation testing showed no test noticed
when changed (future-maintainer review M-9; specs F9, F39, P11, T5, T14, C51). Each test sits on the boundary, so
moving the number either way fails it.
"""
import contextlib
import io
import json
import pathlib
import re
import sys
import unittest
import urllib.error
from datetime import timedelta

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import build_data as bd  # noqa: E402
import build_drive_times  # noqa: E402
import build_forecast as bf  # noqa: E402
import guards  # noqa: E402
import metrics  # noqa: E402
import openmeteo as om  # noqa: E402
from test_failure_modes import NOW, Base, stamp  # noqa: E402

ROOT = HERE.parents[1]


class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def http_error(code, headers=None):
    return urllib.error.HTTPError("https://x", code, "err", headers or {}, io.BytesIO(b'{"reason": "nope"}'))


class Opener:
    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), 0

    def __call__(self, req, timeout=None):
        self.calls += 1
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return io.BytesIO(json.dumps(o).encode())


class OpenMeteoRetries(unittest.TestCase):
    """F9, P11: requests that can't succeed are not retried, and a long Retry-After ends the run's requests."""

    def get(self, *outcomes):
        c = Clock()
        op = Opener(*outcomes)
        q = om.forecast_query([{"lat": 43.87, "lon": -114.71, "elev": 8790}], ["gfs_seamless"])
        try:
            return om.get("https://x", q, om.Budget(clock=c.clock, sleep=c.sleep), opener=op, sleep=c.sleep), op, c
        except om.OpenMeteoError as e:
            return e, op, c

    def test_400_and_404_are_not_retried(self):
        for code in (400, 404):
            err, op, c = self.get(http_error(code), [{}])
            self.assertIsInstance(err, om.OpenMeteoError, code)
            self.assertFalse(err.stop, code)
            self.assertEqual((op.calls, c.slept), (1, []), code)

    def test_other_errors_are_retried(self):
        res, op, _ = self.get(http_error(500), [{"ok": 1}])
        self.assertEqual((res, op.calls), ([{"ok": 1}], 2))

    def test_a_retry_after_up_to_2_minutes_is_waited_out(self):
        res, op, c = self.get(http_error(429, {"Retry-After": "120"}), [{}])
        self.assertEqual((res, op.calls), ([{}], 2))
        self.assertIn(120, c.slept)

    def test_a_longer_retry_after_stops_the_runs_requests(self):
        err, op, c = self.get(http_error(429, {"Retry-After": "121"}), [{}])
        self.assertIsInstance(err, om.OpenMeteoError)
        self.assertTrue(err.stop)
        self.assertEqual((op.calls, c.slept), (1, []))


class LastGoodClockSkew(Base):
    """F39: a last-good build stamped a few minutes ahead (clock skew) is fine; further ahead, its age can't be
    trusted and it is not republished."""

    def test_up_to_10_minutes_ahead_is_republished(self):
        self.seed_last_good(stamp(NOW + timedelta(minutes=9)))
        self.assertTrue(bf.publish_last_good(self.cache, self.out, "down", NOW))

    def test_more_than_10_minutes_ahead_is_not(self):
        self.seed_last_good(stamp(NOW + timedelta(minutes=11)))
        self.assertFalse(bf.publish_last_good(self.cache, self.out, "down", NOW))


class StationMetadata(unittest.TestCase):
    """T5: the box a station's coordinates must fall in, and the Idaho time-zone line used for its offset."""

    def test_latitude_box_is_30_to_50_north(self):
        self.assertTrue(metrics.in_west(50.0, -115.0))
        self.assertFalse(metrics.in_west(50.1, -115.0))
        self.assertTrue(metrics.in_west(30.0, -115.0))
        self.assertFalse(metrics.in_west(29.9, -115.0))

    def test_longitude_box_is_126_to_95_west(self):
        self.assertTrue(metrics.in_west(44.0, -126.0))
        self.assertFalse(metrics.in_west(44.0, -126.1))
        self.assertTrue(metrics.in_west(44.0, -95.0))
        self.assertFalse(metrics.in_west(44.0, -94.9))

    def test_north_idaho_is_on_pacific_time_from_45_5_north(self):
        self.assertEqual(metrics.std_offset_hours("ID", 45.5, -116.0), -8)
        self.assertEqual(metrics.std_offset_hours("ID", 46.0, -116.0), -8)
        self.assertEqual(metrics.std_offset_hours("ID", 45.4, -116.0), -7)


class SnapshotNumbers(unittest.TestCase):
    def test_depth_change_keeps_a_tenth_of_an_inch(self):
        self.assertEqual(metrics.change_over([("2026-12-15", 40.0), ("2026-12-18", 42.34)], 3), 2.3)

    def test_coverage_warning_below_90_percent_of_the_hubs_stations(self):
        drive = {"hub": {f"{i}:ID:SNTL": 1.0 for i in range(100)}}
        for published, warned in ((90, False), (89, True)):
            records = [{"t": f"{i}:ID:SNTL"} for i in range(published)]
            log = io.StringIO()
            with contextlib.redirect_stdout(log):
                bd.check_completeness(records, drive, ["ID"], published)
            self.assertEqual("stations the hubs list" in log.getvalue(), warned, published)


class DriveTimeTableCoversTheSlider(unittest.TestCase):
    """T14, C51: the drive-time table keeps stations up to MAX_HOURS, and the hours slider (web/src/data.ts HOURS)
    must not offer more than the table holds, or stations past it silently never appear."""

    def test_the_slider_ends_where_the_table_does(self):
        m = re.search(r"export const HOURS = \{ min: [\d.]+, max: ([\d.]+),", (ROOT / "web/src/data.ts").read_text())
        self.assertTrue(m, "HOURS not found in web/src/data.ts")
        self.assertEqual(float(m.group(1)), build_drive_times.MAX_HOURS)
        self.assertEqual(build_drive_times.MAX_HOURS, 8)


class ReadBodyDeadline(unittest.TestCase):
    """The caller stops waiting at the deadline (fetch_json); read_body's own clock also ends the abandoned reading
    thread, so a server that never stops sending can't keep it reading."""

    def test_reading_stops_after_the_deadline(self):
        c = Clock()

        class Endless:
            def read(self, n):
                c.t += 1.0
                if c.t > 100:
                    raise AssertionError("still reading long after the deadline")
                return b"x"

        with self.assertRaisesRegex(TimeoutError, "not complete after 5 s"):
            guards.read_body(Endless(), 5, clock=c.clock)
        self.assertLessEqual(c.t, 7)


if __name__ == "__main__":
    unittest.main()

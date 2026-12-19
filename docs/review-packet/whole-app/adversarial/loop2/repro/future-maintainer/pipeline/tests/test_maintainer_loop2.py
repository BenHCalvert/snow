"""Future-maintainer review, loop 2: validation rules the pipeline and the engine both apply, which have drifted.
These FAIL at 0e1bc12.

engine/src/publish.rs:101 `valid_triplet`: 1 to 10 ASCII digits, ':', two ASCII capitals, ':SNTL'.
pipeline/metrics.py:5 `TRIPLET = re.compile(r"\\d+:[A-Z]{2}:SNTL")`: any number of digits, and Python's `\\d`
matches every Unicode decimal digit. A triplet the pipeline accepts becomes a series file name
(build_data.py:215) and is then rejected by the engine, so the same station is on the map but "failed" in the
forecast, and the file names the two write for it differ.
"""
import os
import pathlib
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import metrics  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]


# The mutation scripts in review/future-maintainer/ set this so these known failures don't mask their results.
SKIP = unittest.skipIf(os.environ.get("REVIEW_MUTATION_RUN"), "mutation run")


@SKIP
class TripletRuleMatchesTheEngine(unittest.TestCase):
    def test_more_than_10_digits_is_rejected_like_the_engine(self):
        self.assertFalse(metrics.valid_triplet("12345678901:ID:SNTL"))

    def test_non_ascii_digits_are_rejected_like_the_engine(self):
        self.assertFalse(metrics.valid_triplet("\u0661\u0662:ID:SNTL"))  # Arabic-Indic "12"


@SKIP
class BrowserRequestMatchesThePipeline(unittest.TestCase):
    """web/src/forecast.ts openMeteoUrl() says it makes "The same request the scheduled job makes"; Python's round()
    rounds halves to even, JavaScript's Math.round rounds them up, so stations at 625 + 1250k ft (5,625, 6,875,
    8,125 ...) are asked for at a different elevation by Refresh than by the scheduled build."""

    def test_elevation_rounding_matches_javascript(self):
        import openmeteo as om
        for ft in (5625, 6875, 8125):
            py = om.forecast_query([{"lat": 44.0, "lon": -115.0, "elev": ft}], ["m"])["elevation"]
            js = subprocess.run(["node", "-e", f"process.stdout.write(String(Math.round({ft} * 0.3048)))"],
                                capture_output=True, text=True).stdout
            if not js:
                self.skipTest("node not available")
            self.assertEqual(py, js, f"{ft} ft")


if __name__ == "__main__":
    unittest.main()

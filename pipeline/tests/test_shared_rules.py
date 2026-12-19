"""Rules the pipeline shares with the engine (Rust) or the browser (TypeScript), checked against the other copy so
the two can't drift apart (future-maintainer review M-6, M-7; specs T5, C27).

The engine's triplet rule is read from engine/src/publish.rs, and the browser's rounding is run in node when it is
installed, so these run without building the engine. web/src/forecast.test.ts pins the browser's side to the same
values.
"""
import pathlib
import re
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import metrics  # noqa: E402
import openmeteo as om  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
PUBLISH_RS = (ROOT / "engine/src/publish.rs").read_text()


class TripletRuleMatchesTheEngine(unittest.TestCase):
    """engine/src/publish.rs `valid_triplet`: 1 to 10 ASCII digits, ':', two ASCII capitals, ':SNTL'. A triplet the
    pipeline accepts but the engine rejects is on the map with a series file but "failed" in the forecast."""

    def test_the_engine_still_allows_1_to_10_digits(self):
        body = re.search(r"pub fn valid_triplet\(.*?\n\}", PUBLISH_RS, re.S).group(0)
        self.assertIn("(1..=10).contains(&id.len())", body)
        self.assertIn("is_ascii_digit()", body)
        self.assertIn("is_ascii_uppercase()", body)
        self.assertIn('net == "SNTL"', body)

    def test_more_than_10_digits_is_rejected_like_the_engine(self):
        self.assertTrue(metrics.valid_triplet("1234567890:ID:SNTL"))
        self.assertFalse(metrics.valid_triplet("12345678901:ID:SNTL"))
        self.assertFalse(metrics.valid_triplet(":ID:SNTL"))

    def test_non_ascii_digits_and_letters_are_rejected_like_the_engine(self):
        self.assertFalse(metrics.valid_triplet("\u0661\u0662:ID:SNTL"))  # Arabic-Indic "12"
        self.assertFalse(metrics.valid_triplet("12:\u0130D:SNTL"))  # dotted capital I
        self.assertFalse(metrics.valid_triplet("12:id:SNTL"))
        self.assertFalse(metrics.valid_triplet("12:ID:SNTL\n"))


class BrowserRequestMatchesThePipeline(unittest.TestCase):
    """web/src/forecast.ts openMeteoUrl() makes "The same request the scheduled job makes". JavaScript's Math.round
    rounds halves up; stations at 625 + 1250k ft (5,625, 8,125 ...) sit exactly on a half meter."""

    EDGES = {5625: "1715", 6875: "2096", 8125: "2477", 8790: "2679", 6370: "1942"}

    def elevation(self, ft):
        return om.forecast_query([{"lat": 44.0, "lon": -115.0, "elev": ft}], ["m"])["elevation"]

    def test_halves_round_up_like_the_browser(self):
        for ft, m in self.EDGES.items():
            self.assertEqual(self.elevation(ft), m, f"{ft} ft")

    @unittest.skipIf(shutil.which("node") is None, "node not installed")
    def test_elevation_rounding_matches_javascript(self):
        fts = list(self.EDGES) + list(range(5000, 12001, 5))
        js = subprocess.run(["node", "-e", f"process.stdout.write({fts}.map((f) => Math.round(f * 0.3048)).join())"],
                            capture_output=True, text=True, check=True).stdout.split(",")
        self.assertEqual([self.elevation(ft) for ft in fts], js)


if __name__ == "__main__":
    unittest.main()

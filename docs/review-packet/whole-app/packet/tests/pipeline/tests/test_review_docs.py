"""Review-packet doc-consistency gates (docs/review-packet/whole-app/packet/gates.md). The interim rulings in
docs/review-packet/whole-app/specs.md say the code is the truth for these claims and the docs must follow it
(Q1, Q2, Q3, Q4). Each test reads the docs and checks them against the code, so they fail until the docs match.
"""
import json
import pathlib
import re
import sys
import unittest
from datetime import date, datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))
import build_forecast as bf  # noqa: E402
import metrics  # noqa: E402
import openmeteo as om  # noqa: E402

ROOT = pathlib.Path(__file__).parents[2]
DOCS = {p: (ROOT / p).read_text() for p in ("README.md", "docs/DECISIONS.md", "docs/PRODUCT.md")}
APP = (ROOT / "web/src/App.tsx").read_text()
IDAHO_STATIONS = 87  # docs/DECISIONS.md #14: "87 Idaho stations"
STATION = {"lat": 43.87, "lon": -114.71, "elev": 8790}


class DocsFollowTheCode(unittest.TestCase):
    # G-D1  C35, C36, C51, Q1 ruling: "Code (18 hubs) is the truth; the docs are stale."
    def test_q1_hub_count_in_docs_matches_hubs_json(self):
        n = len(json.loads((ROOT / "pipeline/hubs.json").read_text()))
        claims = [(p, m.group(0)) for p, text in DOCS.items()
                  for m in re.finditer(r"\b(\d+) (?:mountain-west )?hub(?: cities|s)?\b|\b(\d+) mountain-west cities\b",
                                       text)
                  if int(m.group(1) or m.group(2)) != n]
        self.assertEqual(claims, [], f"pipeline/hubs.json has {n} hubs")

    # G-D2  C48, P13, Q2 ruling: "Doc numbers must match the code."
    def test_q2_documented_daily_open_meteo_total_matches_the_code(self):
        sts = [STATION] * IDAHO_STATIONS
        forecast = om.query_weight(om.forecast_query(sts, ["m"] * 8)) * 8
        start, end = bf.history_window(datetime(2026, 12, 18, tzinfo=timezone.utc))
        history = om.query_weight(om.history_query(sts, ["m"] * 8, start, end))
        code_total = forecast + history
        m = re.search(r"About ([\d,]+) calls a day", DOCS["docs/DECISIONS.md"])
        self.assertIsNotNone(m, "DECISIONS.md #13 daily-call claim not found")
        documented = int(m.group(1).replace(",", ""))
        self.assertLess(abs(documented - code_total) / code_total, 0.15,
                        f"DECISIONS.md says about {documented}/day; the code makes ~{code_total:.0f}/day "
                        f"({forecast:.0f} forecast + {history:.0f} history), before retries and push/manual runs")

    # G-D3  C56, Q3 ruling: DECISIONS #1's "one request batch ... instead of one per visitor" is a doc finding.
    def test_q3_decisions_do_not_claim_nrcs_never_sees_visitors(self):
        browser_calls_nrcs = "wcc.sc.egov.usda.gov" in (ROOT / "web/src/live.ts").read_text()
        claim = "instead of one per visitor" in DOCS["docs/DECISIONS.md"]
        self.assertFalse(browser_calls_nrcs and claim,
                         "web/src/live.ts calls NRCS from every visitor's browser, but DECISIONS.md #1 says NRCS sees "
                         "one request batch every 3 hours instead of one per visitor")

    # G-D4  C37, C53, Q4 ruling: "Keep the code's `> 2 days`; UI/doc wording mismatch is a doc finding."
    def test_q4_stale_wording_matches_the_threshold(self):
        today = date(2026, 12, 18)
        two_days_is_stale = metrics.is_stale("2026-12-16", today)
        self.assertFalse(two_days_is_stale, "precondition: code keeps > 2 days")
        texts = {**DOCS, "web/src/App.tsx": APP}
        says_two_plus = [p for p, t in texts.items() if re.search(r"\b2\+ days\b", t)]
        self.assertEqual(says_two_plus, [], "these say '2+ days', but a station last seen 2 days ago is not stale")
        says_48h = [p for p, t in texts.items() if re.search(r"reporting within 48 h", t)]
        self.assertEqual(says_48h, [], "'reporting within 48 h' does not match meta.json's reporting = not stale "
                                       "(> 2 calendar days)")


if __name__ == "__main__":
    unittest.main()

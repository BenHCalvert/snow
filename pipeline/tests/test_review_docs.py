"""The docs follow the code (review packet gates G-D1 to G-D4, spec claims C1, C17, C18, C22, C37, C46, C48, C53, C56;
interim rulings Q1-Q4, Q9, Q10, Q15 in docs/review-packet/whole-app/specs.md; loop-2 findings SA2-8 to SA2-10 and the
loop-2 budget and failure-mode fixes, UGC2-1 to UGC2-3, SRE2-1, SRE2-2).

Each test reads README.md, docs/DECISIONS.md, docs/PRODUCT.md (and one footer string in web/src/App.tsx) and checks
a number or rule they state against the code that implements it, so a change to either side that makes them disagree
fails here. Engine constants are read from the Rust source, so these run without building the engine.
"""
import gzip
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
README = (ROOT / "README.md").read_text()
DECISIONS = (ROOT / "docs/DECISIONS.md").read_text()
PRODUCT = (ROOT / "docs/PRODUCT.md").read_text()
DOCS = {"README.md": README, "docs/DECISIONS.md": DECISIONS, "docs/PRODUCT.md": PRODUCT}
APP = (ROOT / "web/src/App.tsx").read_text()
WASM = ROOT / "web/public/engine/snow_engine_bg.wasm"
IDAHO_STATIONS = 87  # README and DECISIONS #14: "87 Idaho stations"
RUNS_PER_DAY = 8  # deploy.yml: "17 */3 * * *"
MODELS = 8  # engine/src/model.rs
STATION = {"lat": 43.87, "lon": -114.71, "elev": 8790}


def flat(text):
    """Markdown text with line breaks folded, so a phrase can be found across a wrapped line."""
    return re.sub(r"\s+", " ", text)


def rust_const(path, name):
    m = re.search(rf"pub const {name}: f64 = ([\d.]+);", (ROOT / path).read_text())
    assert m, f"{name} not found in {path}"
    return float(m.group(1))


def num(x):
    """32.0 -> "32", 2.5 -> "2.5", as the docs write numbers."""
    return f"{x:g}"


def doc_int(pattern, text, what):
    m = re.search(pattern, flat(text))
    assert m, f"{what} not found"
    return int(m.group(1).replace(",", ""))


def decision(n):
    """The text of decision #n in DECISIONS.md."""
    m = re.search(rf"^### {n}\. .*?(?=^### |\Z)", DECISIONS, re.S | re.M)
    assert m, f"decision #{n} not found"
    return m.group(0)


def call_names():
    """The names the engine gives its ski calls: each variant of `enum Call`, or its serde rename."""
    src = (ROOT / "engine/src/calls.rs").read_text()
    body = re.search(r"pub enum Call \{(.*?)\n\}", src, re.S).group(1)
    names, rename = [], None
    for line in body.splitlines():
        line = line.strip()
        if m := re.match(r'#\[serde\(rename = "([^"]+)"\)\]', line):
            rename = m.group(1)
        elif m := re.match(r"(\w+),", line):
            names.append(rename or m.group(1))
            rename = None
    return names


class OpenMeteoBudget(unittest.TestCase):
    """C48, P13, Q2 ruling: the doc numbers match the code, and the total stays under 10,000 a day including the
    cache-miss case."""

    @staticmethod
    def per_run_forecast():
        sts = [STATION] * IDAHO_STATIONS
        return sum(om.query_weight(om.forecast_query(sts[i:i + bf.FORECAST_BATCH], ["m"] * MODELS))
                   for i in range(0, len(sts), bf.FORECAST_BATCH))

    @staticmethod
    def per_day_history():
        sts = [STATION] * IDAHO_STATIONS
        start, end = bf.history_window(datetime(2026, 12, 18, tzinfo=timezone.utc))
        return sum(om.query_weight(om.history_query(sts[i:i + bf.HISTORY_BATCH], ["m"] * MODELS, start, end))
                   for i in range(0, len(sts), bf.HISTORY_BATCH))

    def assertClose(self, documented, actual, what):
        self.assertLess(abs(documented - actual) / actual, 0.1, f"{what}: docs say {documented}, code makes ~{actual:.0f}")

    # G-D2
    def test_normal_day_total_in_decisions_matches_the_code(self):
        code = self.per_run_forecast() * RUNS_PER_DAY + self.per_day_history()
        self.assertClose(doc_int(r"a normal day is about ([\d,]+) calls", DECISIONS, "#10 normal day"), code,
                         "DECISIONS #10 normal day")
        self.assertClose(doc_int(r"About ([\d,]+) calls a day", decision(13), "#13 daily calls"), code,
                         "DECISIONS #13 daily calls")
        self.assertClose(doc_int(r"out of ~([\d,]+) in all", decision(15), "#15 total"), code, "DECISIONS #15 total")
        self.assertLess(code, 10_000)

    def test_forecast_and_history_parts_match_the_code(self):
        d10 = decision(10)
        self.assertClose(doc_int(r"the forecast is about ([\d,]+) calls a run", d10, "per run"),
                         self.per_run_forecast(), "forecast calls per run")
        self.assertClose(doc_int(r"8 runs a day \(~([\d,]+)\)", d10, "per day"),
                         self.per_run_forecast() * RUNS_PER_DAY, "forecast calls per day")
        self.assertClose(doc_int(r"history about ([\d,]+) calls once a day", d10, "history"), self.per_day_history(),
                         "history calls per day")
        self.assertClose(doc_int(r"\(~([\d,]+) a day for Idaho", decision(15), "#15 forecast"),
                         self.per_run_forecast() * RUNS_PER_DAY, "DECISIONS #15 forecast calls per day")
        per_station = (self.per_run_forecast() * RUNS_PER_DAY + self.per_day_history()) / IDAHO_STATIONS
        self.assertClose(doc_int(r"about (\d+) calls a day per added station", decision(13), "per station"),
                         per_station, "calls a day per added station")

    def test_caps_and_deadline_match_the_code(self):
        d10 = flat(decision(10))
        self.assertEqual(doc_int(r"runs stop at ([\d,]+) a day", d10, "daily cap"), bf.DAILY_CALLS_CAP)
        self.assertEqual(doc_int(r"may send at most ([\d,]+) calls", d10, "cold-run cap"), bf.COLD_RUN_CALLS_CAP)
        self.assertIn("even 8 such runs stay under 10,000", d10)
        self.assertLess(bf.COLD_RUN_CALLS_CAP * RUNS_PER_DAY, 10_000)
        self.assertLess(bf.DAILY_CALLS_CAP, 10_000)
        minutes = bf.STEP_SECONDS // 60
        self.assertIn(f"no new request after {minutes} minutes", d10)
        self.assertIn(f"no new request after {minutes} minutes", flat(README))

    # UGC2-1, UGC2-2, UGC2-3, SA2-2: the rules for a run that can't trust the day's ledger.
    def test_cache_failure_rules_match_the_code(self):
        d10 = flat(decision(10))
        self.assertIn(f"trusted only if it was saved in the last {bf.LEDGER_TRUSTED_HOURS} hours", d10)
        self.assertIn("today's spend is unknown, not zero", d10)
        self.assertIn("A run with unknown spend fetches no history that day", d10)
        self.assertClose(doc_int(r"sends only the forecast \(about ([\d,]+) calls\)", d10, "unknown-spend run"),
                         self.per_run_forecast(), "calls of a run with unknown spend")
        self.assertIn("blocks history fetches for the rest of the day", d10)
        self.assertIn("A run that the cap would cut short republishes the last good forecast", d10)
        # The known limits are stated, with numbers that follow the code.
        self.assertIn("could pass 10,000", d10)
        self.assertIn(f"already spent the full {bf.DAILY_CALLS_CAP:,} early", d10)
        self.assertClose(doc_int(rf"at most {RUNS_PER_DAY} × ~([\d,]+)\)", d10, "remaining runs"),
                         self.per_run_forecast(), "forecast calls per remaining scheduled run")
        runs = doc_int(r"more than about (\d+) runs that day", d10, "runs with no cache")
        self.assertLess(abs(runs - 10_000 / self.per_run_forecast()), 1.5, "runs with no cache before 10,000")
        # OR-2 decision (a): the trust window covers the cron gaps GitHub delivers, at the cost of the save-failure day.
        self.assertGreaterEqual(bf.LEDGER_TRUSTED_HOURS, 27, "the longest gap between scheduled runs seen was 26.2 h")
        self.assertClose(doc_int(r"fetches the full history, about ([\d,]+) calls that day", d10, "save-failure day"),
                         (self.per_run_forecast() + self.per_day_history()) * RUNS_PER_DAY,
                         "calls on a day the cache save fails")
        self.assertIn("a run that can't tell what the day has already spent", flat(README))
        self.assertIn("skips the costly history fetch and sends only the forecast", flat(README))

    # SRE2-1, SRE2-2: the hard limits the docs state are the ones the script and the workflow set.
    def test_hard_stop_and_ensure_step_match_the_code(self):
        d10, readme = flat(decision(10)), flat(README)
        for mod in ("openmeteo.py", "snotel_api.py"):
            self.assertIn("fetch_json(", (ROOT / "pipeline" / mod).read_text(), f"{mod} bounds requests by wall clock")
        self.assertIn("every request has a hard wall-clock limit", d10)
        self.assertIn("Every request has a hard time limit", readme)
        hard = bf.HARD_SECONDS // 60
        self.assertIn(f"stops itself at {hard} minutes (or when it gets SIGTERM)", d10)
        self.assertIn(f"stops itself at {hard} minutes and falls back", readme)
        self.assertIn("signal.SIGTERM", (ROOT / "pipeline/build_forecast.py").read_text())
        wf = (ROOT / ".github/workflows/deploy.yml").read_text()
        m = re.search(r"run: timeout --kill-after=\d+s (\d+)m python pipeline/build_forecast.py\n", wf)
        self.assertIsNotNone(m, "the workflow runs the forecast step under `timeout`")
        self.assertLess(bf.HARD_SECONDS, int(m.group(1)) * 60, "the script stops itself before `timeout` does")
        self.assertIn(f"under a {m.group(1)}-minute `timeout`", d10)
        self.assertIn(f"the workflow stops it at {m.group(1)}", readme)
        ensure = re.search(r"- name: [^\n]*\n\s*if: always\(\)\n\s*run: python pipeline/build_forecast.py --ensure\n", wf)
        self.assertIsNotNone(ensure, "an always() step runs --ensure")
        self.assertLess(ensure.start(), wf.index("- name: Build site"), "--ensure runs before the site build")
        self.assertIn("`--ensure`, makes sure forecast.json exists before the site builds", d10)
        self.assertIn("a final step makes sure a forecast file exists before the site builds", readme)

    def test_cache_is_saved_even_when_a_later_step_fails(self):
        self.assertIn("saved right after the forecast step, even when a later step fails", flat(decision(10)))
        wf = (ROOT / ".github/workflows/deploy.yml").read_text()
        save = re.search(r"- name: Save forecast cache\n(.*?)\n\n", wf, re.S)
        self.assertIsNotNone(save)
        self.assertIn("if: always()", save.group(1))


class DocsFollowTheCode(unittest.TestCase):
    # G-D1  C35, C36, C51, Q1 ruling: "Code (18 hubs) is the truth; the docs are stale."
    def test_q1_hub_count_in_docs_matches_hubs_json(self):
        n = len(json.loads((ROOT / "pipeline/hubs.json").read_text()))
        found = [(p, int(m.group(1) or m.group(2))) for p, text in DOCS.items()
                 for m in re.finditer(r"\b(\d+) (?:mountain-west )?hub(?: cities|s)?\b|\b(\d+) mountain-west cities\b",
                                      flat(text))]
        self.assertGreaterEqual(len(found), 4, "the hub count is stated in README, DECISIONS #2 and PRODUCT")
        self.assertEqual([f for f in found if f[1] != n], [], f"pipeline/hubs.json has {n} hubs")

    # G-D3  C56, Q3 ruling: the browser calls NRCS per visit, so DECISIONS #1 can't say NRCS never sees visitors.
    def test_q3_decisions_note_the_per_visitor_nrcs_requests(self):
        live = (ROOT / "web/src/live.ts").read_text()
        self.assertIn("wcc.sc.egov.usda.gov", live, "precondition: the browser fetches live readings from NRCS")
        self.assertNotIn("instead of one per visitor", DECISIONS)
        batch = int(re.search(r"const BATCH = (\d+);", live).group(1))
        self.assertIn(f"one small request per {batch} stations in range", flat(decision(1)))

    # G-D4  C37, C53, Q4 ruling: "Keep the code's `> 2 days`; UI/doc wording mismatch is a doc finding."
    def test_q4_stale_wording_matches_the_threshold(self):
        today = date(2026, 12, 18)
        self.assertFalse(metrics.is_stale("2026-12-16", today), "precondition: the code keeps > 2 days")
        self.assertTrue(metrics.is_stale("2026-12-15", today))
        texts = {**DOCS, "web/src/App.tsx": APP}
        self.assertEqual([p for p, t in texts.items() if re.search(r"\b2\+ days\b", flat(t))], [],
                         "'2+ days' reads as >= 2, but a station last seen 2 days ago is not stale")
        self.assertEqual([p for p, t in texts.items() if re.search(r"within 48 h", flat(t))], [],
                         "meta.json's `reporting` counts stations that aren't stale (> 2 calendar days), not 48 hours")
        for p in ("docs/DECISIONS.md", "docs/PRODUCT.md", "web/src/App.tsx"):
            self.assertIn("haven't reported in more than 2 days", flat(texts[p]), p)

    # C1, C2, SA-15: README's rain/snow split and snow ratio match engine/src/slr.rs.
    def test_c1_rain_snow_split_and_ratio_match_the_engine(self):
        slr = "engine/src/slr.rs"
        snow_f, rain_f = rust_const(slr, "ALL_SNOW_F"), rust_const(slr, "ALL_RAIN_F")
        warm, cap, slope = rust_const(slr, "SLR_WARM"), rust_const(slr, "SLR_CAP"), rust_const(slr, "SLR_SLOPE")
        text = flat(README)
        self.assertIn(f"all snow at or below {num(snow_f)}°F, all rain at or above {num(rain_f)}°F, and a mix", text)
        self.assertIn(f"{num(warm)}:1 near freezing, rising to {num(cap)}:1 when cold "
                      f"({num(snow_f - (cap - warm) / slope)}°F and below)", text)
        self.assertNotIn(f"rain above {num(rain_f)}°F", text, "the engine is all rain AT this temperature")

    # C17, Q9 ruling, SA-16: README lists every call the engine can make, and no others.
    def test_c17_readme_lists_every_ski_call(self):
        names = call_names()
        self.assertIn("Light snow", names, "precondition: parsed the enum")
        m = re.search(r"Each day gets a plain call: ([^.]+)\.", flat(README))
        self.assertIsNotNone(m)
        listed = [c.strip() for c in re.split(r",\s*(?:or\s+)?", m.group(1))]
        self.assertEqual(sorted(listed), sorted(names))

    # C18, SA-3: Powder as the engine and the panel's help text apply it (that day's snow and high only).
    def test_c18_powder_rule_matches_the_engine(self):
        inches = rust_const("engine/src/calls.rs", "POWDER_IN")
        high = rust_const("engine/src/calls.rs", "POWDER_MAX_F")
        self.assertIn(f'Powder means {num(inches)}" or more of new snow that day with a high at or below {num(high)}°F',
                      flat(README))

    # C22, SA-4: the Wind loading thresholds in README and DECISIONS #15 match the engine, compared before rounding.
    def test_c22_wind_loading_thresholds_match_the_engine(self):
        snow = num(rust_const("engine/src/calls.rs", "WIND_SNOW_IN"))
        wind = num(rust_const("engine/src/calls.rs", "WIND_SUSTAINED_MPH"))
        gust = num(rust_const("engine/src/calls.rs", "WIND_GUST_MPH"))
        rule = (f'at least {snow}" of new snow (that day or the day before) and a peak sustained wind of at least '
                f"{wind} mph or gusts of at least {gust} mph, before rounding")
        self.assertIn(rule, flat(README))
        self.assertIn(f'at least {snow}" of new snow that day or the day before, and a peak sustained wind of at least '
                      f"{wind} mph or gusts of at least {gust} mph", flat(decision(15)))
        self.assertIn("Wind loading thresholds see the values before rounding",
                      flat((ROOT / "engine/src/blend.rs").read_text()))

    # SA2-9, loop-2 rounding ruling: Powder, like Wind loading, is called on the values before rounding.
    def test_sa2_9_powder_rule_says_before_rounding(self):
        inches = rust_const("engine/src/calls.rs", "POWDER_IN")
        high = rust_const("engine/src/calls.rs", "POWDER_MAX_F")
        self.assertIn(f'Powder means {num(inches)}" or more of new snow that day with a high at or below {num(high)}°F, '
                      "before rounding", flat(README))
        src = (ROOT / "engine/src/blend.rs").read_text()
        inputs = re.search(r"inputs\.push\(DayInput \{(.*?)\}\);", src, re.S)
        self.assertIsNotNone(inputs, "precondition: found the calls' input in blend.rs")
        self.assertNotIn("round", inputs.group(1), "the calls see unrounded snow and temperatures")
        self.assertIn("tmax: tmax.map(f64::round)", src, "precondition: the published high is whole degrees")

    # SA2-8: the native engine and its tests build on Rust 1.80; the WASM build needs what wasm-bindgen needs.
    def test_sa2_8_rust_versions_in_readme(self):
        lock = (ROOT / "engine/Cargo.lock").read_text()
        wbg = re.search(r'name = "wasm-bindgen"\nversion = "([^"]+)"', lock).group(1)
        self.assertIn(f"Rust 1.80+ for the native engine and its tests; the WebAssembly build needs 1.81, because "
                      f"wasm-bindgen {wbg} does", flat(README))
        newer = [str(p.relative_to(ROOT)) for p in (ROOT / "engine").rglob("*.rs")
                 if "target" not in p.parts and "is_none_or" in p.read_text()]
        self.assertEqual(newer, [], "Option::is_none_or needs Rust 1.82")
        # Where cargo has the crate's source, check its declared minimum too.
        for manifest in pathlib.Path.home().glob(f".cargo/registry/src/*/wasm-bindgen-{wbg}/Cargo.toml"):
            self.assertIn('rust-version = "1.81"', manifest.read_text(), str(manifest))

    # SA2-10: the snapshot's age as README and DECISIONS #1 state it (GitHub runs scheduled jobs late).
    def test_sa2_10_snapshot_age_is_stated_the_same_way(self):
        self.assertNotIn("up to 3 hours old", flat(DECISIONS))
        self.assertIn("GitHub often runs scheduled jobs late, so the snapshot can be many hours old", flat(decision(1)))
        self.assertIn("GitHub often runs scheduled jobs late, so the snapshot can be many hours old", flat(README))

    # SA2-10: every `metric=` the docs name is one the site accepts, and the roadmap's smoothing is live.ts's.
    def test_sa2_10_metric_keys_in_docs_exist(self):
        types = (ROOT / "web/src/types.ts").read_text()
        keys = re.findall(r'"(\w+)"', re.search(r"export type MetricKey = ([^;]+);", types).group(1))
        self.assertIn("dDepth24", keys, "precondition: parsed MetricKey")
        named = {(p, k) for p, text in DOCS.items() for k in re.findall(r"metric=(\w+)", text)}
        self.assertGreaterEqual(len(named), 3)
        self.assertEqual({(p, k) for p, k in named if k not in keys}, set())
        smooth = int(re.search(r"const SMOOTH_HOURS = (\d+);", (ROOT / "web/src/live.ts").read_text()).group(1))
        self.assertIn(f"each end a {smooth}-hour median", flat(PRODUCT))

    # Q10 ruling: decisions #3 and #9 are historical, not spec.
    def test_q10_superseded_decisions_are_marked(self):
        for n in (3, 9):
            self.assertRegex(decision(n).splitlines()[1], r"^\*Superseded: ", f"decision #{n}")

    # Q15 ruling: the documented rollback path is one the workflow supports.
    def test_q15_rollback_path_matches_the_workflow(self):
        text = flat(README)
        self.assertIn("revert it on `main`: the push runs the workflow and redeploys", text)
        self.assertIn("run the workflow by hand", text)
        wf = (ROOT / ".github/workflows/deploy.yml").read_text()
        self.assertRegex(wf, r"push:\s*\n\s*branches: \[main\]")
        self.assertIn("workflow_dispatch:", wf)


@unittest.skipUnless(WASM.exists(), "WASM not built (sh engine/build-wasm.sh)")
class WasmSize(unittest.TestCase):
    # C46: DECISIONS #11's size matches the built file (the Action builds it before the pipeline tests).
    def test_c46_documented_wasm_size_matches_the_build(self):
        d11 = flat(decision(11))
        raw = doc_int(r"about (\d+) KB before compression", d11, "raw size")
        gz = doc_int(r"about (\d+) KB gzipped", d11, "gzip size")
        data = WASM.read_bytes()
        self.assertLess(abs(raw * 1000 - len(data)) / len(data), 0.1, f"built: {len(data)} B")
        zipped = len(gzip.compress(data, 9))
        self.assertLess(abs(gz * 1000 - zipped) / zipped, 0.1, f"built, gzipped: {zipped} B")


if __name__ == "__main__":
    unittest.main()

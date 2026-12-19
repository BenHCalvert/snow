"""The app's own help text follows the code (future-maintainer review M-4, M-5, M-12; specs C1, C3, C17, C18, C22,
C23, C42, C43; ruling Q2: numbers stated to users must match the code).

The forecast panel and the map's metric help restate engine thresholds, the model count and which states the
forecast covers. Each test reads the copy from web/src and the number or setting from the code that decides it
(engine constants from the Rust source, so no build is needed), so changing one without the other fails here.
README.md and docs/ are checked the same way in test_review_docs.py.
"""
import pathlib
import re
import sys
import unittest

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import build_forecast as bf  # noqa: E402

ROOT = HERE.parents[1]
COPY_FILES = ["web/src/components/ForecastPanel.tsx", "web/src/metrics.ts", "web/src/forecast.ts"]
PANEL = re.sub(r"\s+", " ", (ROOT / "web/src/components/ForecastPanel.tsx").read_text())
METRICS = (ROOT / "web/src/metrics.ts").read_text()
WORDS = {"Five": 5, "Six": 6, "Seven": 7, "Eight": 8, "Nine": 9, "Ten": 10, "Eleven": 11, "Twelve": 12}
STATE_NAMES = {"WA": "Washington", "OR": "Oregon", "CA": "California", "NV": "Nevada", "ID": "Idaho", "MT": "Montana",
               "WY": "Wyoming", "UT": "Utah", "CO": "Colorado", "AZ": "Arizona", "NM": "New Mexico",
               "SD": "South Dakota", "AK": "Alaska"}


def rust_const(path, name):
    m = re.search(rf"pub const {name}: f64 = ([\d.]+);", (ROOT / path).read_text())
    assert m, f"{name} not found in {path}"
    return float(m.group(1))


def calls(name):
    return rust_const("engine/src/calls.rs", name)


def slr(name):
    return rust_const("engine/src/slr.rs", name)


def models():
    """Model ids and labels in engine/src/model.rs MODELS, the one list the engine and pipeline use."""
    block = re.search(r"pub const MODELS: &\[Model\] = &\[(.*?)\n\];", (ROOT / "engine/src/model.rs").read_text(), re.S)
    assert block, "MODELS not found in engine/src/model.rs"
    return (re.findall(r'id: "([^"]+)"', block.group(1)), re.findall(r'label: "([^"]+)"', block.group(1)))


def panel(pattern, what):
    m = re.search(pattern, PANEL)
    assert m, f"{what} not found in ForecastPanel.tsx"
    return [float(x) for x in m.groups()]


class ThresholdsInThePanel(unittest.TestCase):
    """M-4: the "How this forecast works" text."""

    def test_powder(self):
        inches, high = panel(r'Powder is (\d+(?:\.\d+)?)" or more with highs at or below (\d+)°F', "Powder rule")
        self.assertEqual((inches, high), (calls("POWDER_IN"), calls("POWDER_MAX_F")))

    def test_wind_loading(self):
        snow, wind, gust = panel(r'at least (\d+(?:\.\d+)?)" of new snow .*? at least (\d+) mph or gusts of at least '
                                 r'(\d+) mph', "wind loading rule")
        self.assertEqual((snow, wind, gust),
                         (calls("WIND_SNOW_IN"), calls("WIND_SUSTAINED_MPH"), calls("WIND_GUST_MPH")))

    def test_snow_ratio_and_rain_snow_split(self):
        warm, cap = panel(r"about (\d+):1 near freezing, up to (\d+):1", "snow ratio")
        self.assertEqual((warm, cap), (slr("SLR_WARM"), slr("SLR_CAP")))
        snow, rain = panel(r"all snow at or below (\d+)°F, all rain at or above (\d+)°F", "rain/snow split")
        self.assertEqual((snow, rain), (slr("ALL_SNOW_F"), slr("ALL_RAIN_F")))


class ModelCount(unittest.TestCase):
    """M-12: the model count and names are read from engine/src/model.rs, not copied."""

    def test_the_panel_and_the_metric_help_give_the_model_count(self):
        ids, _ = models()
        m = re.search(r"(\w+) weather models each forecast", PANEL)
        self.assertTrue(m, "model count not found in ForecastPanel.tsx")
        self.assertEqual(WORDS.get(m.group(1)), len(ids), "ForecastPanel.tsx: model count")
        m = re.search(r"a blend of (\d+) weather models", METRICS)
        self.assertTrue(m, "model count not found in metrics.ts")
        self.assertEqual(int(m.group(1)), len(ids), "metrics.ts: model count")

    def test_models_the_panel_names_exist(self):
        _, labels = models()
        m = re.search(r"\(([A-Z]+), ([A-Z]+), and ([A-Z]+) for the next two days, ([A-Z]+) and ([A-Z]+) further out\)",
                      PANEL)
        self.assertTrue(m, "lead-time models not found in ForecastPanel.tsx")
        self.assertEqual([n for n in m.groups() if n not in labels], [])

    def test_the_test_doubles_list_the_engines_models(self):
        import test_budget
        from fixtures import fake_engine
        ids, _ = models()
        self.assertEqual(test_budget.MODELS, ids, "test_budget.MODELS")
        self.assertEqual(fake_engine.MODELS, ids, "fixtures/fake_engine.py MODELS")


class CoveredStates(unittest.TestCase):
    """M-5: FORECAST_STATES is "one setting" (DECISIONS #13), but the copy names the covered states ("Idaho stations
    only for now"), and the engine pools every station it is given into one regional record that the copy calls
    "all Idaho stations". Adding a state means updating that copy (and its pooling claim) in the same change."""

    def test_the_workflow_uses_the_default_states(self):
        workflow = (ROOT / ".github/workflows/deploy.yml").read_text()
        self.assertNotIn("--states", workflow, "the workflow overrides FORECAST_STATES; read it here")

    def test_the_states_the_copy_names_are_the_forecast_states(self):
        covered = {STATE_NAMES[s] for s in bf.FORECAST_STATES}
        for rel in COPY_FILES:
            text = (ROOT / rel).read_text()
            named = {n for n in STATE_NAMES.values() if re.search(rf"\b{n}\b", text)}
            self.assertLessEqual(named, covered, f"{rel} names a state the forecast doesn't cover")
            if named:
                self.assertEqual(named, covered, f"{rel} names some covered states but not all: {sorted(covered)}")

    def test_only_the_forecast_states_reach_the_engine_and_its_pool(self):
        """The copy's "across all Idaho stations" holds because the pipeline sends the engine only FORECAST_STATES
        stations, and the engine pools every station it is given (publish.rs `build`, one regional record)."""
        sts = [{"t": f"{i}:{st}:SNTL", "st": st, "elev": 1, "lat": 44.0, "lon": -115.0}
               for i, st in enumerate(STATE_NAMES, 1)]
        self.assertEqual({s["st"] for s in bf.forecast_stations(sts, bf.FORECAST_STATES)}, set(bf.FORECAST_STATES))

if __name__ == "__main__":
    unittest.main()

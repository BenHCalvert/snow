#!/usr/bin/env python3
"""Maintainer-change scenarios (future-maintainer review): apply a realistic multi-file change, run every suite CI
runs, and report whether anything fails. Restores every file afterwards (try/finally) and checks git diff.

    python3 review/future-maintainer/drift.py gust      # raise the gust threshold in engine + README + DECISIONS
    python3 review/future-maintainer/drift.py powder    # raise the Powder threshold in engine + README
    python3 review/future-maintainer/drift.py states    # add Oregon to FORECAST_STATES
"""
import pathlib
import os
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCENARIOS = {
    # The panel's help text (ForecastPanel.tsx) still says 30 mph afterwards.
    "gust": [
        ("engine/src/calls.rs", "pub const WIND_GUST_MPH: f64 = 30.0;", "pub const WIND_GUST_MPH: f64 = 35.0;"),
        ("README.md", "or gusts of at least 30 mph, before rounding", "or gusts of at least 35 mph, before rounding"),
        ("engine/src/calls.rs", "assert!(tagged(&[windy(3.0, 10.0, 32.0)], 0)); // snow and gusts",
         "assert!(tagged(&[windy(3.0, 10.0, 36.0)], 0)); // snow and gusts"),
        ("docs/DECISIONS.md", "wind of at least 15 mph or gusts of at least 30 mph (10 m model wind)",
         "wind of at least 15 mph or gusts of at least 35 mph (10 m model wind)"),
    ],
    # The panel's help text still says 4".
    "powder": [
        ("engine/src/calls.rs", "pub const POWDER_IN: f64 = 4.0;", "pub const POWDER_IN: f64 = 5.0;"),
        ("README.md", 'Powder means\n   4"', 'Powder means\n   5"'),
    ],
    # DECISIONS #13: "The state list is one setting". The UI still says "Idaho stations only for now".
    "states": [
        ("pipeline/build_forecast.py", 'FORECAST_STATES = ["ID"]', 'FORECAST_STATES = ["ID", "OR"]'),
    ],
    # Rename a published field on the engine side only. The page reads `site.h0` (forecast.ts next72), so the
    # "Forecast snow" ranking would go blank; the web tests read a committed fixture that still says "h0".
    "rename_h0": [
        ("engine/src/publish.rs", "    pub h0: i64,\n    pub s: Vec<Option<f64>>,",
         "    #[serde(rename = \"start\")]\n    pub h0: i64,\n    pub s: Vec<Option<f64>>,"),
    ],
    # Rename a stations.json field on the pipeline side only. The page reads `pctMed` (types.ts, metrics.ts).
    "rename_pct": [
        ("pipeline/build_data.py", '"pctMed": pct_of_median(', '"pct": pct_of_median('),
    ],
    # Rename a key the pipeline sends the engine. Every StationInput field but `t` and `offset_h` is
    # #[serde(default)], so the engine silently grades nothing and falls back to priors.
    "rename_obs": [
        ("pipeline/build_forecast.py", '"history": history.get(s["t"]), "obs": obs.get(s["t"]),',
         '"history": history.get(s["t"]), "observed": obs.get(s["t"]),'),
    ],
    "rename_history": [
        ("pipeline/build_forecast.py", '"history": history.get(s["t"]), "obs": obs.get(s["t"]),',
         '"hist": history.get(s["t"]), "obs": obs.get(s["t"]),'),
    ],
    # Add a ninth model in the one place the engine lists them. The call budget (5 variables x 9 models), the
    # docs' daily totals and the UI's "8 weather models" / "Eight weather models" all change; the tests that
    # check the budget against the docs use their own copies of the model count.
    "ninth_model": [
        ("engine/src/model.rs", '    Model { id: "gem_seamless", label: "GEM", about: "Environment Canada model", prior: [0.8, 0.9, 0.85] },\n',
         '    Model { id: "gem_seamless", label: "GEM", about: "Environment Canada model", prior: [0.8, 0.9, 0.85] },\n'
         '    Model { id: "jma_seamless", label: "JMA", about: "Japan Meteorological Agency model", prior: [0.8, 0.9, 0.85] },\n'),
        ("engine/tests/cli.rs", "assert_eq!(ids.len(), 8);", "assert_eq!(ids.len(), 9);"),  # the test a maintainer would bump
    ],
}
SUITES = [(["cargo", "test", "--locked", "-q", "--manifest-path", "engine/Cargo.toml"], ROOT),
          (["python3", "-m", "unittest", "discover", "-s", "pipeline/tests"], ROOT),
          (["npx", "vitest", "run", "--exclude", "src/maintainer.loop2*"], ROOT / "web")]


def main(name):
    edits = SCENARIOS[name]
    saved = {}
    try:
        for rel, old, new in edits:
            p = ROOT / rel
            saved.setdefault(p, p.read_bytes())
            text = p.read_text()
            assert text.count(old) == 1, f"{rel}: anchor found {text.count(old)}x: {old!r}"
            p.write_text(text.replace(old, new))
        for cmd, cwd in SUITES:
            r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=280,
                           env={**os.environ, "REVIEW_MUTATION_RUN": "1"})
            print(f"{name}: {' '.join(cmd[:3]):28} {'PASS' if r.returncode == 0 else 'FAIL'}")
            if r.returncode:
                print((r.stdout + r.stderr)[-800:])
    finally:
        for p, b in saved.items():
            p.write_bytes(b)
    d = subprocess.run(["git", "diff", "--name-only"], cwd=ROOT, capture_output=True, text=True).stdout
    print("restored:", "yes" if not d.strip() else "NO " + d)


if __name__ == "__main__":
    main(sys.argv[1])

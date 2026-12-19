#!/usr/bin/env python3
"""Mutation runner (future-maintainer review). Applies one small change to product code, runs the suite CI runs
for that language, records whether any test failed, and ALWAYS restores the original bytes (try/finally, then a
git-diff check). Never leaves a mutation in place.

    python3 review/future-maintainer/mutate.py py            # all Python mutants
    python3 review/future-maintainer/mutate.py web W3 W7     # selected TS mutants
    python3 review/future-maintainer/mutate.py rs R1 R2      # Rust mutants (cargo test --locked, as CI)
    python3 review/future-maintainer/mutate.py wasm R5       # Rust mutant, rebuild WASM, run the web engine tests
    python3 review/future-maintainer/mutate.py list

Output: one line per mutant: KILLED (some test failed) or SURVIVED (every test passed).
"""
import pathlib
import os
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]

PY = [  # (id, file, old, new, what it breaks)
    ("P1", "pipeline/metrics.py", ").days > max_age_days", ").days >= max_age_days", "stale threshold > 2 -> >= 2 days (C37/Q4)"),
    ("P2", "pipeline/build_data.py", "value < 0:", "value < -1000:", "negative depth/SWE no longer treated as missing (M7)"),
    ("P3", "pipeline/metrics.py", 'TRIPLET = re.compile(r"\\d+:', 'TRIPLET = re.compile(r"[\\w.]+:', "triplet allowlist widened (T5)"),
    ("P4", "pipeline/openmeteo.py", "tolerance=0.5", "tolerance=5.0", "coordinate check 0.5 -> 5 deg (L5)"),
    ("P5", "pipeline/build_forecast.py", "MAX_STALE_HOURS = 24", "MAX_STALE_HOURS = 30", "last-good max age 24 h -> 30 h (F39)"),
    ("P6", "pipeline/build_forecast.py", "timedelta(minutes=-10) <= age", "timedelta(days=-10) <= age", "future-dated last-good accepted"),
    ("P7", "pipeline/build_forecast.py", "if n == 0:", "if n < 0:", "0-station build published as ok (ruling)"),
    ("P8", "pipeline/openmeteo.py", "if e.code in (400, 404):", "if e.code in (400,):", "404 retried 4x"),
    ("P9", "pipeline/openmeteo.py", "if wait > 120:", "if wait > 1200:", "Retry-After up to 20 min honored"),
    ("P10", "pipeline/openmeteo.py", "give_up_after=2", "give_up_after=3", "give up after 3 failed batches"),
    ("P11", "pipeline/metrics.py", "median <= 0", "median < 0", "pct of median with median 0"),
    ("P12", "pipeline/metrics.py", "round(v - past, 1)", "round(v - past)", "3-day change rounded to whole inches"),
    ("P13", "pipeline/metrics.py", "lat >= 45.5", "lat >= 46.5", "Idaho Pacific-time line moved 1 deg"),
    ("P14", "pipeline/build_data.py", "WARN_COVERAGE = 0.9", "WARN_COVERAGE = 0.5", "coverage warning threshold"),
    ("P15", "pipeline/build_forecast.py", "HISTORY_TRIES_PER_DAY = 2 ", "HISTORY_TRIES_PER_DAY = 3 ", "history retried 3x a day (budget)"),
    ("P16", "pipeline/build_forecast.py", "for old in earlier[:-1]:", "for old in earlier:", "yesterday's history deleted (F11/N4)"),
    ("P17", "pipeline/build_forecast.py", "per_minute=500", "per_minute=5000", "per-minute budget 500 -> 5000 (P12)"),
    ("P18", "pipeline/build_forecast.py", 'ledger["calls"] += budget.total', 'ledger["calls"] += 0', "daily ledger never counts calls (Q2)"),
    ("P19", "pipeline/guards.py", "TEXT_LIMIT = 200", "TEXT_LIMIT = 2000", "upstream text limit (T11)"),
    ("P20", "pipeline/guards.py", "if clock() > end:", "if False:", "whole-body read deadline removed"),
    ("P21", "pipeline/build_forecast.py", "ENGINE_SECONDS = (60, 600)", "ENGINE_SECONDS = (60, 6000)", "engine timeout 600 -> 6000 s (F15)"),
    ("P22", "pipeline/metrics.py", "LAT_RANGE = (30.0, 50.0)", "LAT_RANGE = (30.0, 60.0)", "west box widened (T5)"),
    ("P23", "pipeline/build_data.py", "is_stale(asof, local_today)", "is_stale(asof, today)", "stale judged on UTC date, not station date"),
    ("P24", "pipeline/build_forecast.py", 's["elev"] > 0', 's["elev"] >= 0', "elevation 0 accepted for forecast (C4)"),
    ("P26", "pipeline/build_drive_times.py", "MAX_HOURS = 8", "MAX_HOURS = 6", "drive-time table cut at 6 h while the slider goes to 8 (T14)"),
    ("P25", "pipeline/openmeteo.py", "variables / 10", "variables / 20", "call weight halved: budget undercounts (P12)"),
]

WEB = [
    ("W1", "web/src/live.ts", "const MAX_LAG_HOURS = 6;", "const MAX_LAG_HOURS = 12;", "lag guard 6 h -> 12 h (F27)"),
    ("W2", "web/src/live.ts", "const SMOOTH_HOURS = 3;", "const SMOOTH_HOURS = 1;", "no smoothing of hourly spikes (T8)"),
    ("W3", "web/src/live.ts", "stale: daysBetween(day, today) > 2,", "stale: daysBetween(day, today) >= 2,", "live stale >2 -> >=2 (C37)"),
    ("W4", "web/src/live.ts", "return Number.isFinite(ts) && ts <= last;", "return Number.isFinite(ts);", "far-future stamps accepted"),
    ("W5", "web/src/forecast.ts", "return have >= 65 ?", "return have >= 60 ?", "72-h ranking 65/72 rule (C61)"),
    ("W6", "web/src/forecast.ts", "export const MAX_REASON = 200;", "export const MAX_REASON = 400;", "reason length (T11)"),
    ("W7", "web/src/components/ForecastPanel.tsx", "const AUTO_REFRESH_MS = 6 * 3600_000;", "const AUTO_REFRESH_MS = 3 * 3600_000;", "auto refresh 6 h -> 3 h (P15)"),
    ("W8", "web/src/components/ForecastPanel.tsx", "const REFRESH_COOLDOWN_MS = 60_000;", "const REFRESH_COOLDOWN_MS = 0;", "Open-Meteo refresh cooldown removed (P15)"),
    ("W9", "web/src/components/ForecastPanel.tsx", "const REUSE_ON_OPEN_MS = 3600_000;", "const REUSE_ON_OPEN_MS = 0;", "reopen refetches (U7, P15)"),
    ("W10", "web/src/data.ts", "export const DATA_TIMEOUT_MS = 30_000;", "export const DATA_TIMEOUT_MS = 300_000;", "static JSON timeout (F33)"),
    ("W11", "web/src/metrics.ts", "if (v >= t) c = col;", "if (v > t) c = col;", "color stop boundaries"),
    ("W12", "web/src/live.ts", "const BATCH = 40;", "const BATCH = 100;", "NRCS batch size (P5)"),
    ("W13", "web/src/live.ts", "const PARALLEL = 4;", "const PARALLEL = 40;", "NRCS concurrency 4 -> 40 (P5)"),
    ("W14", "web/src/live.ts", "const TIMEOUT_MS = 20_000;", "const TIMEOUT_MS = 200_000;", "NRCS timeout 20 s -> 200 s (P5)"),
    ("W15", "web/src/live.ts", "(s.asof != null && day < s.asof)", "(false)", "older live overwrites newer snapshot (F28)"),
    ("W16", "web/src/live.ts", "} else if (l.swe != null && l.swe !== s.swe) {", "} else if (false) {", "stale % of normal kept (C60)"),
    ("W17", "web/src/App.tsx", "const FAILED_BACKOFF_MS = 60_000;", "const FAILED_BACKOFF_MS = 0;", "failed stations refetched on every slider move (U8)"),
    ("W18", "web/src/App.tsx", "    }, 400);\n    return () => clearTimeout(id);", "    }, 0);\n    return () => clearTimeout(id);", "slider debounce removed (P5)"),
    ("W19", "web/src/App.tsx", "const REFRESH_COOLDOWN_MS = 60_000;", "const REFRESH_COOLDOWN_MS = 0;", "NRCS refresh cooldown removed (U5)"),
    ("W20", "web/src/live.ts", "typeof st.stationTriplet === \"string\" &&", "true &&", "shape check skips triplet (T8)"),
    ("W21", "web/src/forecast.ts", "const now = Math.ceil(nowMs / 1000 / HOUR) * HOUR;", "const now = Math.floor(nowMs / 1000 / HOUR) * HOUR;", "72-h window starts an hour early (C61)"),
    ("W22", "web/src/data.ts", "return Math.round(clamped / HOURS.step) * HOURS.step;", "return Math.floor(clamped / HOURS.step) * HOURS.step;", "hours rounding (T2)"),
    ("W23", "web/src/data.ts", "inRange(s.elev, 30_000)", "inRange(s.elev, 3_000)", "stations above 3000 ft dropped (T12)"),
    ("W24", "web/src/forecast.ts", "      throw new Error(clip(reason));", "      throw new Error(reason);", "upstream reason not clipped (T11)"),
    ("W25", "web/src/forecast.ts", "const i = Math.round((now + h * HOUR - (site.h0 - HOUR)) / HOUR);", "const i = Math.round((now + h * HOUR - site.h0) / HOUR);", "index series read 1 h off (C61)"),
    ("W27", "web/src/data.ts", "export const HOURS = { min: 1, max: 8,", "export const HOURS = { min: 1, max: 10,", "slider past the 8 h drive-time table (T2, T14)"),
    ("W26", "web/src/forecast.ts", "elevation: String(Math.round(s.elev * 0.3048)),", "elevation: String(Math.floor(s.elev * 0.3048)),", "browser elevation differs from pipeline (C27)"),
]

RS = [
    ("R1", "engine/src/obs.rs", "pub const MAX_DAILY_PRECIP: f64 = 6.0;", "pub const MAX_DAILY_PRECIP: f64 = 60.0;", "gauge jump guard (C7)"),
    ("R2", "engine/src/verify.rs", "pub const WET: f64 = 0.05;", "pub const WET: f64 = 0.1;", "wet-day threshold (C8)"),
    ("R3", "engine/src/weights.rs", "const POWER: f64 = 16.0;", "const POWER: f64 = 12.0;", "weight sharpening (C10)"),
    ("R4", "engine/src/weights.rs", "const SHRINK: f64 = 12.0;", "const SHRINK: f64 = 6.0;", "shrink to regional (C11)"),
    ("R5", "engine/src/blend.rs", "let lo = weighted_percentile(&totals, 0.2)", "let lo = weighted_percentile(&totals, 0.25)", "72-h range percentile (C14)"),
    ("R6", "engine/src/blend.rs", "let lo = weighted_percentile(&snows, 0.2);", "let lo = weighted_percentile(&snows, 0.25);", "daily range percentile (C14)"),
    ("R7", "engine/src/publish.rs", "(1..=10).contains(&id.len())", "(1..=100).contains(&id.len())", "triplet id length (T5)"),
    ("R8", "engine/src/hourly.rs", "pub const MAX_FORECAST_HOURS: usize = 18 * 24;", "pub const MAX_FORECAST_HOURS: usize = 180 * 24;", "forecast axis bound (T9)"),
    ("R9", "engine/src/hourly.rs", "(0.0..=12.0).contains(&x)", "(0.0..=120.0).contains(&x)", "hourly precip bound (M7)"),
    ("R10", "engine/src/hourly.rs", "(0.0..=250.0).contains(&x)", "(0.0..=2500.0).contains(&x)", "wind bound (M7)"),
    ("R11", "engine/src/calls.rs", "&& snow < 3.0\n", "&& snow < 4.0\n", "Crust risk snow limit"),
    ("R12", "engine/src/calls.rs", "if tn <= 22.0 {", "if tn <= 20.0 {", "Solid refreeze threshold"),
    ("R13", "engine/src/calls.rs", "(d.rain_share >= 0.4", "(d.rain_share >= 0.5", "rain share for Rain risk"),
    ("R14", "engine/src/calls.rs", "if px >= 34.0 {", "if px >= 35.0 {", "refreeze tag needs a warm day"),
    ("R15", "engine/src/calls.rs", "(Some(x), Some(t)) if t > 34.0 => x,", "(Some(x), Some(t)) if t > 40.0 => x,", "yesterday's precip counted as rain"),
    ("R16", "engine/src/obs.rs", "let plausible = |t: f64| (-80.0..=130.0).contains(&t);", "let plausible = |t: f64| (-800.0..=1300.0).contains(&t);", "observed temperature bound (M7)"),
    ("R17", "engine/src/daily.rs", "pub const MIN_PRECIP_HOURS: u32 = 20;", "pub const MIN_PRECIP_HOURS: u32 = 12;", "day coverage rule (F18, C15)"),
    ("R18", "engine/src/publish.rs", "pub const MAX_WINDOW_DAYS: i64 = 366;", "pub const MAX_WINDOW_DAYS: i64 = 3660;", "window bound (T18)"),
    ("R19", "engine/src/calls.rs", "&& recent_snow >= 3.0;", "&& recent_snow >= 4.0;", "Stayed cold needs recent snow"),
    ("R20", "engine/src/input.rs", "pub const MAX_DEPTH: usize = 32;", "pub const MAX_DEPTH: usize = 320;", "JSON nesting bound"),
]

SUITES = {
    "py": (PY, [["python3", "-m", "unittest", "discover", "-s", "pipeline/tests"]]),
    "web": (WEB, [["npx", "vitest", "run", "--exclude", "src/maintainer.loop2*"]]),
    "rs": (RS, [["cargo", "test", "--locked", "--manifest-path", "engine/Cargo.toml"]]),
    # Rust mutant, then the browser parity tests against the committed engine fixtures (CI builds the WASM before
    # `npm test`, so these are part of what guards the engine).
    "wasm": (RS, [["sh", "engine/build-wasm.sh"], ["npx", "vitest", "run", "src/engine.node.test.ts",
                                                      "src/hostile.engine.node.test.ts", "src/confused-client.node.test.ts"]]),
}


def run(cmds):
    for c in cmds:
        cwd = ROOT / "web" if c[0] == "npx" else ROOT
        r = subprocess.run(c, cwd=cwd, capture_output=True, text=True, timeout=280,
                           env={**os.environ, "REVIEW_MUTATION_RUN": "1"})
        if r.returncode != 0:
            return False, (r.stdout + r.stderr)[-600:]
    return True, ""


def mutate(m, cmds):
    mid, rel, old, new, what = m
    path = ROOT / rel
    orig = path.read_bytes()
    text = orig.decode()
    if text.count(old) != 1:
        return f"{mid:4} SKIP (anchor found {text.count(old)}x) {rel}"
    t = time.time()
    try:
        path.write_text(text.replace(old, new))
        ok, tail = run(cmds)
    finally:
        path.write_bytes(orig)
    verdict = "SURVIVED" if ok else "KILLED"
    return f"{mid:4} {verdict:8} {time.time() - t:5.0f}s  {rel}: {what}"


def main():
    if not sys.argv[1:] or sys.argv[1] == "list":
        for name, (ms, _) in SUITES.items():
            if name != "wasm":
                for m in ms:
                    print(name, m[0], m[1], m[4])
        return
    suite = sys.argv[1]
    ms, cmds = SUITES[suite]
    want = set(sys.argv[2:])
    for m in ms:
        if not want or m[0] in want:
            print(mutate(m, cmds), flush=True)
    if suite == "wasm":
        run([["sh", "engine/build-wasm.sh"]])  # rebuild the unmutated WASM
    dirty = subprocess.run(["git", "diff", "--name-only", "HEAD", "--", "engine", "pipeline", "web", ".github", ".claude", "dist"],
                           cwd=ROOT, capture_output=True, text=True).stdout
    print("product code clean after run:", "yes" if not dirty.strip() else "NO\n" + dirty)


if __name__ == "__main__":
    main()

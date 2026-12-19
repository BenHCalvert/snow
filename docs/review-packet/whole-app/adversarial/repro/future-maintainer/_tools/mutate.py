"""Usage: python3 mutate.py [IDS...] from the repo root (needs node_modules in web/ and a built engine).
Apply one mutation at a time to the worktree, run suites, revert with git checkout. Records results."""
import subprocess, sys, pathlib, json, os
W = pathlib.Path(os.environ.get("REPO", ".")).resolve()  # run from the repo root, or set REPO
ENV = dict(os.environ)
M = [
 ("P1", "pipeline/build_forecast.py", '"obs": obs.get(s["t"])', '"observations": obs.get(s["t"])', ["py"]),
 ("P2", "pipeline/build_forecast.py", '"recent": s.get("dDepth3")', '"recent": s.get("dDepth7")', ["py"]),
 ("P3", "pipeline/metrics.py", ".days > max_age_days", ".days >= max_age_days", ["py"]),
 ("P4", "pipeline/build_forecast.py", "history.update({t: old[t] for t in bad if t in old and t not in history})", "pass", ["py"]),
 ("P5", "pipeline/build_data.py", "pct_of_median(swe, med.get(swe_dt))", "pct_of_median(swe, med.get(dep_dt))", ["py"]),
 ("P6", "pipeline/build_data.py", '"stale": is_stale(asof, today)', '"stale": False', ["py"]),
 ("T1", "web/src/live.ts", "stale: daysBetween(day, today) > 2", "stale: daysBetween(day, today) >= 2", ["ts"]),
 ("T2", "web/src/forecast.ts", "have >= 65", "have >= 50", ["ts"]),
 ("T3", "web/src/forecast.ts", 'export const WIND_LOADING = "Wind loading";', 'export const WIND_LOADING = "Wind-loading";', ["ts"]),
 ("T4", "web/src/components/ForecastPanel.tsx", 'const fileFor = (t: string) => `${t.split(":")[0]}_${t.split(":")[1]}.json`;', 'const fileFor = (t: string) => `${t.split(":")[0]}-${t.split(":")[1]}.json`;', ["ts", "tsc"]),
 ("T5", "web/src/App.tsx", "hub.drive[s.t] <= hours).map((s) => s.t)", "hub.drive[s.t] < hours).map((s) => s.t)", ["ts", "tsc"]),
 ("T6", "web/src/forecast.ts", "const i = Math.round((now + h * HOUR - (site.h0 - HOUR)) / HOUR);", "const i = Math.round((now + h * HOUR - site.h0) / HOUR);", ["ts"]),
 ("R1", "engine/src/blend.rs", "if have.len() * 10 < hours * 9 {", "if have.len() * 10 < hours * 8 {", ["rs"]),
 ("R2", "engine/src/calls.rs", "pub const WIND_SUSTAINED_MPH: f64 = 15.0;", "pub const WIND_SUSTAINED_MPH: f64 = 20.0;", ["rs"]),
 ("R3", "engine/src/weights.rs", "pub const MAX_GRADED_LEAD: u8 = 5;", "pub const MAX_GRADED_LEAD: u8 = 6;", ["rs", "py"]),
 ("R5", "engine/src/publish.rs", "s: d.blend.hourly.clone(),", "s: d.blend.hourly.iter().skip(1).cloned().collect(),", ["rs", "ts"]),
 ("R4", "engine/src/calls.rs", "pub const POWDER_MAX_F: f64 = 31.0;", "pub const POWDER_MAX_F: f64 = 29.0;", ["rs"]),
]
def suite(name):
    if name == "py":
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "pipeline/tests"], cwd=W, capture_output=True, text=True)
    elif name == "ts":
        r = subprocess.run(["npx", "vitest", "run"], cwd=W / "web", capture_output=True, text=True)
    elif name == "tsc":
        r = subprocess.run(["npx", "tsc", "-b"], cwd=W / "web", capture_output=True, text=True)
    elif name == "rs":
        r = subprocess.run(["cargo", "test", "--locked", "-q"], cwd=W / "engine", capture_output=True, text=True, env=ENV)
    tail = (r.stdout + r.stderr).strip().splitlines()[-3:]
    return r.returncode == 0, tail
only = set(sys.argv[1:])
res = {}
for mid, f, old, new, suites in M:
    if only and mid not in only: continue
    p = W / f
    src = p.read_text()
    assert src.count(old) == 1, (mid, src.count(old))
    p.write_text(src.replace(old, new))
    try:
        out = {s: suite(s) for s in suites}
    finally:
        subprocess.run(["git", "checkout", "--", f], cwd=W, check=True)
    survived = all(ok for ok, _ in out.values())
    res[mid] = {"survived": survived, **{k: v for k, v in out.items()}}
    print(mid, "SURVIVED" if survived else "KILLED", {k: v[0] for k, v in out.items()}, flush=True)
    if not survived:
        for k, (ok, tail) in out.items():
            if not ok: print("   ", k, tail)
print(json.dumps(res, indent=1))

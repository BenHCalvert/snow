# Loop 1 fixes: engine

Worktree `/workspace/snow/.claude/worktrees/agent-a08a3cea80402c2d4`, branch `fix/loop1-engine` (from 46ea647).

## Commits
- `6ca459a` Engine: reject bad Open-Meteo time axes and impossible values
- `4f62169` Engine: one bad station never aborts the build
- `b229ead` Engine: match wind blend and ski calls to the documented rules
- `ba88982` Engine: strip WASM name and producers sections

## Findings
- CC-6 / T9 / F12: FIXED. A time axis that is out of order, repeated or off the hour is a clean Err.
- M3: FIXED. The axis is capped at 18 days (forecast) and at the window plus 7 days (history).
- M1 / T18 / F40: FIXED. `Infinity`/`NaN` and overflowing numbers become null, as does nesting deeper than 32. Each station is parsed on its own, and a panic becomes that station's error.
- H1 / T5 (engine): FIXED. Triplets are validated; `detail_file` keeps only letters and digits.
- M7: FIXED. Out-of-bounds values are missing: precipitation [0, 12] in, temperature [-80, 130] °F, wind [0, 250] mph. Observed temperatures are bounded too.
- L3: FIXED. No trap sources remain. The WASM repros pass (8/8).
- CC-15: FIXED. Missing values and repeated or unknown flags are usage errors. A 0-station build exits 1 and writes nothing, which also makes the SA-11 pipeline repro pass.
- M4 (engine side): FIXED. The upstream reason is cut to 200 characters.
- SA-2 (wind) / SA-3 / SA-4: FIXED. SA-3 changed one assertion in an existing test that encoded the bug.
- O4 / P8: FIXED. The WASM went from 420,175 to 233,395 B raw; gzip is 87,815 B.
- SA-7: NEEDS ANOTHER AREA (front-end copy). The engine drops GFS's lead-1 record on purpose.

## Fixtures
Only `490_ID.json` changed.
- Dec 18 lost "Wind loading" (peak just under 15 mph, still shown as 15).
- Dec 22 (0.9") is now "Stayed cold", not "Powder".

## Tests
- Engine: 128 passed (baseline 74).
- Pipeline: 31 passed.
- Web: 53 passed, 0 skipped, with WASM built (includes the 3 parity tests).
- fmt, clippy and tsc are clean.

## Needs another area
- Docs: `DECISIONS.md:90` still says "335 KB" (gate C46).
- Front end: SA-7 copy.
- Pipeline: H1 and the rest of M4.

## Left for the user
- Daily tmax/tmin still use models the snow drops. No rule is stated for this.
- A day can show "15 mph" with no badge; the rounding rule is the user's call.
- Q8, S-a and S-b are untouched.

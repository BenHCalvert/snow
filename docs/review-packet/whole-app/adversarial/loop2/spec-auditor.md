# Spec auditor, loop 2

- Commit: `0e1bc12840eb35e659e291c4350315318ba74b0e` (worktree checked out detached at it).
- Worktree: `/workspace/snow/.claude/worktrees/agent-a34c417fa09c38aab`
- Scope: places where the code contradicts the spec (T, P, W, F, C items and the approved rulings, including the new loop-2 rulings) or README.md, docs/DECISIONS.md, docs/PRODUCT.md, or the in-app help text, and places where those docs now contradict each other.
- Product code: unchanged. `git status` shows only the five new test files listed at the end. `git diff` is empty.
- Live calls: 1 to the Open-Meteo Previous Runs API. I also read the published site's own `data/forecast.json` and 87 detail files from GitHub Pages. That is not an NRCS or Open-Meteo call.

## 1. Attacks, ranked by likely impact

1. The "not used" rule (C15/F18) is applied to snow and wind (SA-2 fix). Is it also applied to the day's high and low, which drive Powder, Dense, and Crust risk?
2. Rounding order: thresholds are checked on unrounded values, but the page shows rounded ones. Do Powder and Wind loading contradict what the panel shows and what its help text says?
3. The Open-Meteo daily budget with cache misses, push runs, and manual runs (ruling Q2, P12, DECISIONS #10, the `build_forecast.py` docstring).
4. Stale fading: whose "today" counts in the pipeline vs in the browser (C37, DECISIONS #5)?
5. The hostile-data rulings (M7 negative NRCS values, L5 coordinates) on the browser path, not only in the pipeline.
6. Whether the UI and published text describe what the code actually does: the stale reason, and "usual strengths" / "prior weights" against regional pooling.
7. Docs against docs: hub count, budget numbers, WASM size, Rust version, snapshot age, roadmap.
8. Re-checking the rest of my list: the 60-day window, weights and priors, weighted mean and range, circular mean, wind thresholds, day labels, drive times and hours, % of median, fallbacks, and bundle and WASM sizes.

## 2. Confirmed findings (each has a failing test)

### SA2-1 (medium): a day's high and low include models that are "not used" that day, and that changes the ski call
- **Spec:** C15/F18 (README.md:81-82, "A model that doesn't cover a day ... gets no weight that day"). C18 (README.md:83-84 and the panel's help at ForecastPanel.tsx:430, "Powder is 4" or more with highs at or below 31°F"). This is the same class of bug as SA-2, which was fixed for wind.
- **Code:** engine/src/blend.rs:301-305. The temperatures are pushed before the coverage check:
  ```rust
  if let (Some(x), Some(n_)) = (d.tmax, d.tmin) {
      tmaxes.push((x, w));
      tmins.push((n_, w));
  }
  let (Some(s), Some(pr)) = (d.snow, d.precip) else { continue };
  ```
  Why it happens: daily.rs counts a day's high/low once 18 temperatures are present (`MIN_TEMP_HOURS`), but needs 20 precipitation hours to cover the day's snow (`MIN_PRECIP_HOURS`). Precipitation hours are also shifted by one hour (`interval_day`). So when HRRR's or RRFS's run ends between about 5 and 7 PM local time, that model contributes to the day's high and low but not to its snow.
- **Reproduction:** `cargo test --test spec_audit_loop2` (engine/tests/spec_audit_loop2.rs):
  - `c15_c18_a_day_s_high_comes_only_from_models_used_that_day`: got 31.0, expected 28.0.
  - `c15_a_day_s_low_comes_only_from_models_used_that_day`: got 31.0, expected 28.0.
  - `c18_the_call_ignores_models_not_used_that_day`: "Sat: Some(6.5)" at a shown high of Some(31.0)°F is called Some(Dense)". ECMWF holds 100% of Saturday's weight and snows 6.5" at 28°F. HRRR is "not used" that day, but its 36°F pulls the high to 31.3°F, so the call is Dense instead of Powder.
- **In production:** in the live `forecast.json` built at 2026-12-19T05:12Z, 64 of 609 station-days blend HRRR into the high even though HRRR is "not used" that day. All 64 are Dec 20, HRRR's last, partial day. In that run the effect was at most about 0.4°F.
- **Which is wrong:** the code.

### SA2-2 (low to medium): the daily Open-Meteo total can pass 10,000 when the cache fails
- **Spec:**
  - Ruling Q2 ("under 10,000/day including the cache-miss case") and the loop-2 ruling "Budget under cache failure".
  - P12 ("including ... push and manual runs").
  - The `build_forecast.py` docstring: "even a day of cache misses stays under the free tier's 10,000".
  - DECISIONS.md:89-90: "even 8 such runs stay under 10,000".
- **Code:**
  - pipeline/build_forecast.py:216, `cap, ledger = COLD_RUN_CALLS_CAP, {"day": day, "calls": 0.0, "history_tries": 0}`. Every cold run starts a new ledger at 0 and forgets what the day has already spent.
  - pipeline/build_forecast.py:119, `return {"day": day, "calls": 0.0, "history_tries": 0}`. A ledger dated an earlier UTC day counts as zero, which the new loop-2 ruling now forbids.
- **Reproduction:** `python3 -m unittest pipeline/tests/test_spec_audit_loop2.py`:
  - The cache is never restored, and there are 8 cron runs plus 1 push and 1 manual run: **11,983** calls.
  - Warm runs, with the cache lost before runs 2, 4 and 6: **10,181** calls.
- **Which is wrong:** the code. The doc's arithmetic is right for exactly 8 cold runs. This overlaps UGC2-1/UGC2-2; these tests can serve as regression checks for that fix.

### SA2-3 (low to medium): the browser keeps negative NRCS depth and SWE (ruling M7)
- **Spec:** ruling M7, "Same idea for NRCS (negative depth/SWE treated as missing)". The pipeline does this (build_data.py:63, `if e in NON_NEGATIVE and value is not None and value < 0:`). The browser's hourly overlay (T8) does not.
- **Code:** web/src/live.ts:64-65, `pts.filter((p) => typeof p.value === "number")`.
- **Reproduction:** `npx vitest run src/spec_audit_loop2.test.ts`, 3 tests fail:
  - Three readings of -2 are shown as a depth of -2".
  - 25 hours at -10" followed by a steady 30" gives a 24-hour change of **+40"**, which ranks the station first under "New snow (24 hr)".
  - A SWE of -0.5" is shown.
- **Which is wrong:** the code.

### SA2-4 (low): in the browser, a station turns stale by the viewer's date, not the station's
- **Spec:** C37 / DECISIONS #5, "more than 2 days". The pipeline counts from the station's own local date (build_data.py:119-120, `local_today = (now + timedelta(hours=std_offset_hours(...))).date()`).
- **Code:** web/src/App.tsx:143, `const today = localDate(new Date(now));`. That date goes into `applyLive`, which marks the station stale at web/src/live.ts:110 (`stale: daysBetween(day, today) > 2`).
- **Reproduction:** `npx vitest run src/spec_audit_loop2.app.test.tsx`.
  - A Washington station's last reading is 2026-12-09 23:00 PST. Seen from a Boise browser at 00:30 MST Dec 12, it is listed "Quiet Ridge WA · 5,000' · stale".
  - The same data in a Pacific-time browser is not stale (control test, passes).
  - In the station's own days it is 2 days old, so under the rule it is not stale.
- **Which is wrong:** the code. It is inconsistent with the pipeline, but it only matters near midnight for a station right at the 2-day line.

### SA2-5 (low): browser Refresh accepts an Open-Meteo answer for another place (ruling L5; T10 "As T9")
- **Code:** web/src/components/ForecastPanel.tsx:126, `hourly: eng.fromOpenMeteo(raw, detail.ctx.offset)`. Nothing compares the response's `latitude`/`longitude` with the station. The pipeline does compare them (`same_place`, openmeteo.py:163).
- **Reproduction:** in `src/spec_audit_loop2.panel.test.tsx`, an answer for 13.87, -84.71 re-blends Galena Summit (43.87, -114.71). The status reads "Re-blended in your browser from the latest model run".
- **Which is wrong:** the code, if L5 covers the browser. T10 says it validates "As T9", so I read it as covering the browser.

### SA2-6 (low): the stale label always blames Open-Meteo
- **Code:** ForecastPanel.tsx:217 always shows `" (Open-Meteo didn't answer the last update)"` when the status is stale.
- **Why that's wrong now:** since ruling Q6, `build_forecast.py` also republishes last-good as stale when:
  - the engine is missing, fails or times out
  - the call cap is reached
  - the step runs out of time

  In test_budget's push-heavy day, 30 of 48 runs fall back on the call cap, and Open-Meteo was never asked. The real cause is in `staleReason`, which the page never shows.
- **Reproduction:** in the panel test, a stale index with `staleReason: "engine failed: ..."` still shows "Open-Meteo didn't answer".
- **Which is wrong:** the UI text (W5, Q6).

### SA2-7 (low): text says "usual strengths" or "prior weights" for stations that are weighted by the regional record
- **Spec:** C11 (README.md:76-77). The panel's own help at ForecastPanel.tsx:426 says "usual strengths" means the case with "no record anywhere".
- **Code:**
  - forecast.ts:252, `"No graded history yet, so models are weighted by their usual strengths."`
  - publish.rs:240, `"history unusable, using prior weights: {e}"`. This is published in `warnings`.
- **What actually happens:** with regional pooling on (DECISIONS #14), a station with no record of its own gets the regional record's weights.
- **Reproduction:**
  - Engine test `c11_a_station_without_its_own_record_leans_on_the_regional_record_not_the_priors` **passes**: the code is right. GFS's weight falls from 0.099 to 0.016.
  - `c11_the_published_warning_names_the_weights_actually_used` fails.
  - The panel test "doesn't say 'usual strengths' when the region has a record" fails.
- **Which is wrong:** the text.

### SA2-8 (low, docs): "Rust 1.80+" is false for `cargo test`
- **Doc:** README.md:115, `The forecast engine (Rust 1.80+):`, followed by `cd engine && cargo test`.
- **Code:** engine/tests/hostile_input.rs:162 uses `f3.is_none_or(...)`, which became stable in Rust 1.82.
- **Reproduction:** `cargo +1.80.0 test --locked --no-run` fails with E0599 "no method named `is_none_or`". `cargo +1.80.0 build --release --locked` succeeds. I installed toolchain 1.80.0 for this, then removed it.
- **Which is wrong:** either; the simpler fix is in the test.

### SA2-9 (low, docs): the Powder rounding order isn't documented, and the page shows values that contradict it
- **The inconsistency:**
  - README.md:88 says the wind thresholds apply "before rounding".
  - README.md:83-84 and the panel help (ForecastPanel.tsx:430) state the Powder rule without that caveat. The panel's own Wind loading help (ForecastPanel.tsx:434) also leaves it out.
  - The engine checks the unrounded values (loop-1 test `c18_powder_boundaries_on_the_unrounded_values`) but publishes the high in whole °F.
- **Evidence:** the live `forecast.json` from 05:12Z Dec 19 has 4 station-days shown as ≥4" with a 31° high but called **Dense**:

  | Station | Day | Shown snow | Shown high |
  |---|---|---|---|
  | 425:ID | Dec 18 | 6.6" | 31° |
  | 594:ID | Dec 18 | 4.6" | 31° |
  | 520:ID | Dec 19 | 7.3" | 31° |
  | 411:ID | Dec 21 | 6.2" | 31° |

  SA2-1 can produce the same symptom.
- **Which is wrong:** the docs (add "before rounding"), or show the high with a decimal. Where to fix it is the user's choice.

### SA2-10 (low, docs against docs) — inspection only, no test
- DECISIONS.md:10, "Data can be up to 3 hours old", still contradicts README.md:53, "the snapshot can be many hours old". Q5 only declined a new warning threshold; the two texts still disagree.
- PRODUCT.md:87-88 still lists `new72`/`new24` as future work. But "New snow (24 hr)" (key `dDepth24`) and an hourly 3-day change have shipped (README.md:55), under keys other than the ones the roadmap names.

## 3. Still open (UNDECIDED; not counted as findings)
- **Q8:** for today, the Wind loading badge ignores yesterday's snow (calls.rs:84, `(p.tmax, rain, 0.0)`). README.md:87-88 now says "that day or the day before" with no caveat.
- **S-a:** the definition of the weighted percentile. **SA-14:** whether a lagging station keeps the snapshot's 3-day change.

## 4. Suspicions (no failing test; not presented as bugs)
- **The panel's "Next 72 hours" is counted from the build time.** It comes from the published `blend.next72`, and a toggle re-blends with `now = detail.built`. The ranking counts from the page's clock. For up to 6 hours, until the panel's auto-refresh, the two can differ for the same station.
- **A temperature correction runs that the docs never mention.** Each model's temperature is shifted by up to ±3°F from its record at the station (weights.rs:26 and 156-165), and that feeds the rain/snow split and the ski calls. DECISIONS #14 says "turn off the bias correction", which refers to precipitation; neither README nor DECISIONS mentions the temperature shift.
- **Days no model fully covers** (the `!any_cover` fallback in blend.rs:257-261) can publish a snow value while every model is "not used". This only happens at the ends of the window.
- **Last-good age:** README says "under a day old"; the code accepts ≤ 24 h (build_forecast.py:168). The spec (T13, F39) also says ≤ 24 h, so this is wording only.

## 5. What held up
- **C1/C2 snow ratio and rain/snow split:** 8:1 rising to 13:1 at 12°F; all snow at or below 32°F, all rain at or above 35°F. slr.rs matches the README and the panel help.
- **C5, C6, C8: the 60-day window.**
  - Graded local days run from today-60 to today-1; history covers UTC dates today-61 to today; observations start at today-62; leads 1-5 are graded.
  - A wet day is one where the gauge or the forecast is above 0.05".
  - Loop-1 test `c6` passes.
- **C10:** the power is 16. In the live run, tomorrow's top model has a median weight of 0.45 and the second 0.23, across 87 stations. That matches "about half ... and a quarter".
- **C11-C13:**
  - Regional pooling and the hand-set priors work as documented.
  - Precipitation bias correction is off by default.
- **C15/F18, and the GFS text:**
  - In the live run HRRR is "not used" on Dec 20.
  - One live Previous Runs call shows GFS's lead-1 equal to HRRR's in 96 of 96 hours, with GFS's own lead 2 present. So the panel's sentence "GFS ... its day-2 record stands in" is correct.
- **C17:** the list of calls matches the README. **C20:** the circular mean of 350° and 10° is north, and the compass matches.
- **C22:** the wind thresholds are inclusive and checked before rounding (loop-1 tests).
- **Day labels in the station's time zone:** loop-1 tests pass.
- **Drive times and hours:**
  - The drive-time filter is inclusive (≤ hours).
  - There are 18 hubs, in all three docs and in hubs.json / drive_times.json, and no drive time is above 8.0 h.
  - `hours` follows ruling Q11.
- **The budget numbers match the docs.**
  - Normal day, measured by test_budget:

    | | Measured | Docs |
    |---|---|---|
    | Forecast | 2,784 | ~2,800 |
    | History | 1,849 | ~1,850 |
    | Total | 4,633 | ~4,600 |

  - The other documented figures also hold:
    - the forecast costs 2.5x a precipitation-only request
    - about 53 calls a day per added station
    - ≤ 500 calls per rolling minute and < 5,000 per hour
    - 8 cold runs cost 9,586
  - deploy.yml saves the cache after the forecast step even when a later step fails.
  - No new request starts after 10 minutes.
- **Fallbacks:**
  - A failure of the engine's `models` command falls back to last-good.
  - A build with 0 stations falls back.
  - Last-good must be ≤ 24 h old, and a future-dated one is rejected.
  - A missing `forecast.json` shows "unavailable".
- **WASM and bundle size:**
  - The WASM is 233,395 B raw and 87,815 B gzipped; DECISIONS #11 says "about 233 KB ... about 88 KB gzipped". It is within P8.
  - The WASM build reproduces the native fixture: `engine.node.test.ts` passes 3 of 3 with the WASM built.
  - The initial JS is 274 KB gzipped, within P2. Recharts is in a lazy 119 KB chunk.
- **Plausibility bounds and units:**
  - The bounds in hourly.rs match ruling M7 (inclusive).
  - The pipeline and the browser both ask for inches, °F and mph.

## 6. Test files (all new; copied to repro/spec-auditor/)
- `engine/tests/spec_audit_loop2.rs`: SA2-1 (3 tests), SA2-7 (1 passes, 1 fails).
- `pipeline/tests/test_spec_audit_loop2.py`: SA2-2 (2 tests). Reuses test_budget.py.
- `web/src/spec_audit_loop2.test.ts`: SA2-3.
- `web/src/spec_audit_loop2.app.test.tsx`: SA2-4, plus a control test.
- `web/src/spec_audit_loop2.panel.test.tsx`: SA2-5, SA2-6, SA2-7.

`cargo fmt --check` and `npx tsc -b` are clean. With these files the full suites show:
- **Web:** 7 failures, all mine (145 pass).
- **Pipeline:** 2 failures, both mine.
- **Engine:** 4 failures in spec_audit_loop2.

# Spec auditor: Snow Within Reach (whole app)

- Commit: `46ea64769de440d5acfa8d96f2eb5a0cffb4925b` (worktree `/workspace/snow/.claude/worktrees/agent-a0ce8d0844179b8fa`, verified with `git rev-parse HEAD`)
- Spec: `docs/review-packet/whole-app/specs.md`, including the interim rulings and the loop-1 orchestrator rulings
- Tests written (copied to `adversarial/repro/spec-auditor/` with repo-relative paths):
  - `engine/tests/spec_audit.rs`: 18 tests, 7 fail (6 confirmed + 1 suspicion)
  - `pipeline/tests/test_spec_audit.py`: 13 tests, 8 fail
  - `web/src/spec_audit.test.ts`: 10 tests, 4 fail
  - Tests named `contradiction_*` / "contradiction: ..." are reproductions and fail at this commit. All other tests pass. The existing suites still pass (`cargo test`, `python -m unittest discover -s pipeline/tests`, `vitest run`); the only failures are the audit tests. `cargo fmt --check` and `npx tsc -b` are clean.
- Live API calls: 2 of 20 (one Open-Meteo Forecast call and one Previous Runs call, for Galena Summit with HRRR and GFS only). They were used to check whether two engine edge cases happen with real data.
- Run them: `cd engine && cargo test --test spec_audit` · `python3 -m unittest pipeline/tests/test_spec_audit.py -v` (needs the engine built) · `cd web && npx vitest run src/spec_audit.test.ts`

## 1. What I checked, ranked by impact on a skier's decision

1. Day labels and day boundaries in the forecast panel (Today/Tomorrow, local vs UTC day)
2. Ski calls (C17, C18) and their thresholds
3. Wind loading badge (C21, C22): weights, thresholds, and the day before
4. Snow ratio and rain/snow split (C1, C2)
5. Blend: weighted mean, 20th-80th percentile range, "not used", GFS duplicate handling (C14, C15, C16, F18)
6. Verification: 60-day window, wet days, lead days, gauge differencing (C5-C8)
7. Weights: power 16, shrink 12, regional pooling, lead-time priors, no bias correction (C10-C13)
8. Walk-forward scorecard (C25, C26) and the UI's description of it
9. 72-hour ranking from the page clock (C61), live % of median (C60), live lag guard (F27)
10. Stale fading (C37, C53) and the time zone it is judged in
11. Drive-time filtering and URL `hours` / `from` (T1, T2, C50, C51)
12. Forecast fallbacks (F7, F11, F13, F15, F39, the loop-1 zero-station ruling) and the Open-Meteo budget (P12-P14, C48)
13. Doc counts and wording (C35, C36, C55, C56, C62)

## 2. Confirmed contradictions

Severity reflects what a skier would see, or what breaks the "never fails the deploy" promise.

### SA-1 (High): After local midnight the panel shows yesterday as "Today" and today as "Tomorrow"
- **Reproduction:** `web/src/spec_audit.test.ts`, "Day boundaries in the forecast panel" (2 failing tests). The fixture was built 05:30 UTC Dec 18, which is 10:30 PM MST Dec 17. Opened at 1:00 AM MST Dec 18, the day labeled "Today" is `2026-12-17` and "Tomorrow" is `2026-12-18`.
- **Code:**
  - `web/src/forecast.ts:159-160`: `if (lead === 0) return "Today";` / `if (lead === 1) return "Tomorrow";`. The lead is the build's, not the viewer's.
  - `web/src/components/ForecastPanel.tsx:30`: `const AUTO_REFRESH_MS = 6 * 3600_000;`. The published blend is shown unchanged for up to 6 h.
- **Spec violated:**
  - C27/F29: `README.md:94-95` "so the detail view is current even when the scheduled job runs late"
  - The caller's day-boundary check
- **Impact:** For up to 6 h after each local midnight, and longer when GitHub runs the job late, a skier who reads the "Tomorrow" row to plan tomorrow gets today's forecast and call. The 23:17 MST scheduled run makes this happen every night.
- **Related:** When a Refresh re-blends after midnight, `ctx.prev` and `ctx.recent` still describe the build's "yesterday" (`blend.rs:30-35`, fed from `publish.rs:185`).
- **Which side is wrong:** The code. Relabel by the viewer's local date at the station's offset, or auto-refresh when the station's local date has changed.

### SA-2 (Medium): Wind uses a model the snow blend leaves out, which can raise a false "Wind loading" badge
- **Reproduction:** `engine/tests/spec_audit.rs::contradiction_c21_wind_uses_a_model_the_snow_blend_does_not_use`.
  - HRRR has 19 precip hours on Dec 18 (fewer than the 20 needed), so it is "not used" for snow. It has 20 wind hours (the minimum is 18).
  - Result: blended wind max 25 / gust 38 instead of ECMWF's 5 / 10, and the badge fires.
- **Confirmed with live data** (2026-12-19 Open-Meteo run, Galena, MST): on Dec 20, HRRR has **17 precip hours (not used) and 18 wind hours (used in the wind blend)**.
- **Code:**
  - `engine/src/blend.rs:280-282`: `let wind = model_wind[k].get(&day).copied(); if let Some(a) = wind.filter(|_| w > 0.0) { winds.push((a, w));`. This checks only the weight, not whether the model covers the day.
  - `engine/src/daily.rs:173`: `.filter(|(_, w)| w.n >= MIN_TEMP_HOURS)` (18) versus 20 for precipitation.
- **Spec violated:**
  - C21: `DECISIONS.md:138-139` "Blend each day's peak sustained wind, peak gust, and prevailing direction with the same weights as the" "snow."
  - `README.md:84-85` "are blended with the same weights"
- **Which side is wrong:** The code. The day's tmax/tmin (`blend.rs:285-288`) has the same gap.

### SA-3 (Medium): "Powder" is called on days with well under 4" of new snow
- **Reproduction:** `contradiction_c18_powder_on_a_day_with_under_4_inches`. A 0" day after a 5" day is called Powder. In the committed fixture, Dec 22 has **0.9" and is called "Powder"**.
- **Code:** `engine/src/calls.rs:98`: `|| (prev_snow >= POWDER_IN && le(d.tmax, POWDER_MAX_F - 1.0)));`
- **Spec violated:** C18, from the UI copy at `ForecastPanel.tsx:372`: "Powder is 4" or more with highs at or below 31°F".
- **Which side is wrong:** Per ruling Q9 the doc follows the code, so the UI copy is wrong. It should say "or the morning after a 4"+ day that stays at or below 30°F". A skier currently sees "Powder" on a 0.9" day with no explanation.

### SA-4 (Low-Medium): The wind threshold is applied after rounding
- **Reproduction:** `contradiction_c22_wind_threshold_is_applied_after_rounding`. Two models at 14.0 and 15.2 mph average to 14.6, which is rounded to 15, and the badge fires.
- **Code:**
  - `engine/src/blend.rs:82`: `Some(WindDay { mean: mean.round(), max: max.round(), gust: gust.map(f64::round), ...`
  - The compare happens afterwards at `calls.rs:63`: `wind_max.is_some_and(|w| w >= WIND_SUSTAINED_MPH) || gust.is_some_and(|g| g >= WIND_GUST_MPH)`
- **Spec violated:** C22: `DECISIONS.md:139-140` "a peak sustained wind of at least 15 mph or gusts of at least 30 mph". The effective thresholds are 14.5 and 29.5 mph.
- **The opposite inconsistency:** Snow and highs are compared unrounded but displayed rounded. 1.96" shows as 2" with no badge. 3.96" and 31.4°F show as 4" and 31° with no Powder call (`c18_powder_boundaries_on_the_unrounded_values` documents this).
- **Which side is wrong:** The code. Pick one rounding rule for both the thresholds and the display.

### SA-5 (Medium, known; ruling Q8 UNDECIDED): Today's Wind loading ignores yesterday's snow
- **Reproduction:** `contradiction_c22_today_ignores_yesterdays_snow`. Yesterday the gauge measured 0.6" of water at 18°F, and the sensor shows +7" over 3 days. Today has 25 mph wind and 45 mph gusts. Result: no badge, only "Stayed cold".
- **Code:** `engine/src/calls.rs:84`: `(p.tmax, rain, 0.0)`
- **Spec violated:** C22: `DECISIONS.md:139` "at least 2" of new snow that day or the day before".
- **Which side is wrong:** Undecided per Q8. Reported, not for fixing.

### SA-6 (Medium): A failed Idaho station is told it is "next on the list"
- **Evidence:** Code reading. `covered` is `forecast.sites[site.t] != null`, and failed stations are only in `failed`.
- **Code:** `web/src/components/ForecastPanel.tsx:141`: `` `The multi-model forecast covers Idaho stations for now. ${site.st} is next on the list.` ``
- **Spec violated:** F10 ("the UI says the station's forecast is unavailable (not 'not covered')") and C43.
- **Which side is wrong:** The code. An Idaho skier is told their own state isn't covered yet.

### SA-7 (Medium): The UI says GFS's next-day record is HRRR's, but the engine discards it
- **Evidence:**
  - Live Previous Runs call: GFS `precipitation_previous_day1` and `temperature_2m_previous_day1` equal HRRR's for **168 of 168 hours**.
  - `hourly.rs:92-103` therefore nulls GFS's whole lead-1 history.
  - The committed fixture board has `gfs_seamless n=0, w1=None`, so the leaderboard shows "no record" for GFS.
- **Code:** `ForecastPanel.tsx:349-350`: "GFS uses HRRR's numbers for the first two days in the US, so its next-day record is HRRR's."
- **Spec violated:** C16. The UI copy contradicts `weights.rs:91-92` ("GFS has no next-day record of its own because it copies HRRR then, so its day-2 record stands in").
- **Which side is wrong:** The doc (UI copy). It should say GFS has no next-day record of its own and borrows its day-2 record for weighting.

### SA-8 (Medium): A forecast-engine hang fails the deploy (F15; ruling Q6)
- **Reproduction:** `test_contradiction_f15_engine_hang_falls_back_without_failing`. `subprocess.TimeoutExpired` escapes `build()`.
- **Code:** `pipeline/build_forecast.py:217-218`: `res = subprocess.run([... "build" ...], capture_output=True, text=True, timeout=600)`, with no `except`.
- **Spec violated:** `README.md:97-98` "marks the forecast unavailable without failing the deploy"; F15; Q6.
- **Which side is wrong:** The code.

### SA-9 (Medium): An engine `models` failure skips the last-good forecast (F13; ruling Q6)
- **Reproduction:** `test_contradiction_f13_engine_models_failure_tries_last_good_first`. A good build runs first; 3 h later the engine binary exits 1. The result is `unavailable`, although a 3 h-old last-good exists.
- **Code:** `build_forecast.py:163-165`: `models = engine_models(engine)` … `write_unavailable(out_dir, f"engine not available: {e}", now)`
- **Spec violated:** `build_forecast.py:156-157` "If Open-Meteo or the engine fails, it republishes the last good forecast (if under a day old) marked stale"; Q6.
- **Which side is wrong:** The code.

### SA-10 (Medium): A partial history failure throws away yesterday's history (F11)
- **Reproduction:** `test_contradiction_f11_partial_history_failure_uses_yesterdays_history`. Day 2's history call succeeds for A and fails for B. The engine receives `history: null` for B although B was in yesterday's cache.
- **Code:**
  - `build_forecast.py:194`: `save_history_cache(cache, day, history)`. This deletes the other days' files (`:89` `old.unlink()`).
  - Then `:197`: `old = latest_history_cache(cache)`, which now reads today's file.
- **Spec violated:** F11 and the code comment at `build_forecast.py:196`: "Yesterday's history is still a fine record of skill; better than priors alone."
- **Impact:** Station B silently drops to regional/prior weights for the rest of the UTC day.
- **Which side is wrong:** The code.

### SA-11 (Medium): A build with 0 stations is published as `ok` and promoted to last-good
- **Reproduction:** `test_contradiction_zero_station_build_is_not_ok`. Every forecast response is unusable, the engine builds 0 sites, and `build()` returns `"ok"` and writes `cache/last-good`.
- **Code:** `build_forecast.py:223-224`: `save_last_good(cache, out_dir)` / `return "ok"`
- **Spec violated:** Orchestrator loop-1 ruling: "Treat it as an engine failure: never publish it as `ok` and never promote it to last-good."
- **Which side is wrong:** The code.

### SA-12 (Medium): Open-Meteo use doesn't match the docs, and a cache-miss day exceeds the free tier (P13, C48, Q2)
- **Reproduction:** `CallBudget` tests, using the pipeline's own `query_weight` with 87 stations, 8 models and 8 runs a day.
  - Steady state: **4,633 calls/day** (8 runs x 348 + one history fetch of 1,849). The docs say about 3,000.
  - Cache-miss day: **17,579 calls/day**. `actions/cache` saves only when the job succeeds, so a day of failing jobs refetches history on every run.
- **Code:** `build_forecast.py:17` "~2,800 a day at 8 runs" (forecast only). Also `DECISIONS.md:113` "About 3,000 calls a day" and `DECISIONS.md:146` "(~2,800 a day for Idaho)".
- **Spec violated:** P13, C48, and ruling Q2 ("under 10,000/day **including** the cache-miss case"; doc numbers must match the code).
- **Which side is wrong:** Both. Update the docs, and per Q2 add a cap or a cheaper cache-miss path.

### SA-13 (Low-Medium): The snapshot decides staleness by the UTC date, not the station's date
- **Reproduction:** `test_contradiction_c37_snapshot_judges_staleness_by_the_utc_date`.
  - The 01:17 UTC Dec 19 run (6:17 PM MST Dec 18) marks a station last reported Dec 16 as stale.
  - By the code's own `> 2 days` rule in local time, that station is 2 days old and not stale. `live.ts:100` uses the browser's local date and would agree.
- **Code:** `pipeline/build_data.py:28`: `today = date.today()` (the runner is UTC), compared with station-local `asof` at `:64`.
- **Spec violated:** C37/C53 with ruling Q4 (`> 2` days). The stations fade a day early in 3 of 8 runs (00:17, 03:17, 06:17 UTC), which also lowers `meta.json` `reporting`.
- **Which side is wrong:** The code.

### SA-14 (Low-Medium): A lagging station still ranks on "New snow (3 days)"
- **Reproduction:** `web/src/spec_audit.test.ts` "F27 ... contradiction: applyLive puts the snapshot's 3-day change back". `summarize` returns `dDepth3: null` for a station more than 6 h behind, but `applyLive` restores the snapshot's 14".
- **Code:** `web/src/live.ts:96`: `dDepth3: l.dDepth3 ?? s.dDepth3,`
- **Spec violated:** F27 (ASSUMED) and the code's own claim at `live.ts:12-13`: "gets no 24-hr/3-day change, so an old storm can't rank as new snow".
- **Which side is wrong:** The code, if F27 holds. Note that `live.test.ts` "keeps snapshot values the live data lacks" asserts this fallback on purpose, so the author's intent conflicts with the lag-guard comment. **This needs a ruling.**

### SA-15 (Low): The README's rain/snow wording doesn't match the code
- **Reproduction:** `contradiction_c1_readme_implies_snow_not_rain_up_to_35f`. At 34°F the code makes 67% rain, and at exactly 35°F it is all rain.
- **Code:** `engine/src/slr.rs:30`: `((ALL_RAIN_F - t_f) / (ALL_RAIN_F - ALL_SNOW_F)).clamp(0.0, 1.0)`, with the docstring `slr.rs:6` "all rain at or above 35°F, linear in between".
- **Spec violated:** C1/C2: `README.md:70-71` and `ForecastPanel.tsx:365-366` "8:1 near freezing, up to 13:1 when cold, rain above 35°F".
- **Which side is wrong:** The doc. It should mention the 32-35°F mix.

### SA-16 (Low, doc; ruling Q9): The calls list is incomplete
- **Reproduction:** `contradiction_c17_calls_outside_the_documented_five`. The code emits `Light snow` (and `No new snow`).
- **Code:** `calls.rs:146`, `:148`
- **Doc:** `README.md:82` "Powder, Dense, Rain risk, Crust risk, Stayed cold."
- **Which side is wrong:** The doc.

### SA-17 (Low, doc; ruling Q4): "2+ days" wording
- **Reproduction:** `test_contradiction_c37_doc_says_two_or_more_days` (Python) and "C37 ... contradiction" (vitest). A station 2 days old is not faded.
- **Doc:** `DECISIONS.md:37`, `PRODUCT.md:43`, `App.tsx:193` "haven't reported in 2+ days"; `PRODUCT.md:65` "within 48 h"
- **Code:** `metrics.py:42` `> max_age_days`; `live.ts:100` `> 2`
- **Which side is wrong:** The doc, per Q4.

### SA-18 (Low; ruling Q11): Invalid `hours` in the URL isn't handled
- **Evidence:** Code reading. `web/src/App.tsx:22`: `useState(Number(params.get("hours") ?? 4))`.
  - `?hours=abc` gives NaN: every drive-time comparison is false, the list is empty, and the label reads "NaN hr".
  - `?hours=99` lists stations up to the committed 8 h limit with the slider out of range.
- **Spec violated:** T2 and Q11 (fall back to 4, clamp to [1, 8]).
- **Which side is wrong:** The code.
- **Related (T1, partly ASSUMED):** `App.tsx:53` falls back to `hubs[0]` (Boise, which is also the default), but `App.tsx:42` writes the bad `from` back into the URL.

### SA-19 (Low, doc; ruling Q1): Hub count
- **Docs:** `README.md:45`, `:56`; `DECISIONS.md:14`, `:17`; `PRODUCT.md:39` say 15.
- **Code:** `pipeline/hubs.json` and `drive_times.json` have 18 hubs.
- **Which side is wrong:** The doc.

## 3. Suspicions (not proven contradictions)

- **S-a: The 80th percentile is driven by low-weight models.** `blend.rs:144-171` uses midpoint interpolation. With weights 0.9 at 0" and 0.1 at 10", P80 is 7.0" (test `suspicion_c14_low_weight_model_drags_the_80th_percentile`, which passes and documents the behavior). A CDF-inversion weighted percentile would give 0". With power-16 weights this widens the "likely" range toward models the blend barely trusts. README:79 doesn't define the percentile. **Question for the user: which definition is the spec?**
- **S-b: GFS is dropped for a whole day it only partly copies.**
  - `hourly.rs:93` marks a local day as duplicate when all of at least 6 overlapping hours match, then nulls GFS for the whole day (`:100`, `:106`). That includes GFS's own hours after HRRR ends, on a day HRRR doesn't cover. In the test (`suspicion_c16_...`), that day loses both models.
  - The live sample did **not** trigger it: GFS diverged from HRRR for HRRR's last 3 hours, so the Dec 20 local day was kept. This is an edge case and depends on how Open-Meteo blends GFS and HRRR.
- **S-c: The "Next 72 hours" number in the panel can differ from the list's.** The panel header shows `blend.next72` from build time (`ForecastPanel.tsx:201`), while the list ranks from the page clock (C61). For up to 6 h, the same station shows two different 72-hour totals.
- **S-d: The walk-forward scorecard is slightly more optimistic than production.**
  - Walk-forward weights for day *d* use day *d-1*'s gauge reading, which isn't complete until day *d* begins (`eval.rs:97-101` adds day *d* after blending it).
  - Production's lead-1 forecast for tomorrow can only use gauge readings through yesterday.
  - This still satisfies "using only what was known before it" (`README.md:89`), but the reported 0.245" is one day fresher than what the live blend can achieve.
- **S-e: "Best model gets about half the weight" (C10).** In the committed Galena fixture, ICON has 82% of tomorrow's weight. That is synthetic data; the live-run distribution would settle this.
- **S-f: A day nobody covers fully can still get a total.** `blend.rs:238-242` blends any model on a day no model covers fully. If two partial models together reach 20 hours, the day gets a snow total while `w` is empty, so every chip says "not used". Not seen with real horizons.

## 4. Spec items checked that held up

| Item | Evidence |
|---|---|
| C1 ratio 8:1 at 32-35°F, rising 0.25/°F, capped at 13:1 (from 12°F); all rain above 35°F | `c1_*` tests pass |
| C3 eight models; C4 elevation (ft to m) sent | `model.rs:20-49`, `openmeteo.py:58`, `forecast.ts` `openMeteoUrl` |
| C5 leads 1-5 from Previous Runs; lead 0 borrows 1, lead 6 borrows 5 | `openmeteo.py:73-75`, `weights.rs:87-89` |
| C6 rolling 60 **local** days, today-60..today-1, also when the UTC date has rolled over | `c6_window_is_the_60_local_days_before_today` |
| C7 gauge = PREC(d+1) - PREC(d); negatives become 0; over 6" dropped; Oct 1 reset skipped | `obs.rs:39-63` and its tests |
| C8 wet day = gauge or forecast > 0.05" | `verify.rs:13`, `:44` |
| C9 / P14 history about 21.3 calls per station, once per UTC day | `test_p14_*`; existing cache test |
| C10 skill = 1/(MAE+0.05)^16 | `weights.rs:42`, `:132` |
| C11 shrink 12 toward the pooled regional record (every built Idaho station) | `weights.rs:138`, `publish.rs:249-256`, `:190`; existing tests |
| C12 priors: US short-range models top for days 0-1, ECMWF and AIFS top for days 3+; no history gives exactly the priors | `c12_*` |
| C13 bias correction off by default and in the pipeline | `weights.rs:68`; `publish.rs:55` default false |
| C14 weighted mean and weighted 20/80 range (with S-a caveat); widening to include the mean is a no-op for 2 models and in tested cases | `c14_*` |
| C15 / F18 a model not covering a day gets no weight; others renormalize to 1; chips, table and tooltip say "not used" | `c15_f18_*`; `ForecastPanel.tsx:306`, `:338`, `:418` |
| C20 circular mean, 350° and 10° average to 0° (N) | `c20_*` |
| C22 thresholds inclusive (>= 2", >= 15 mph, >= 30 mph, before SA-4 rounding); the day before counts from lead 1 | `c22_wind_loading_snow_and_wind_thresholds_inclusive` |
| C23 badge beside the call, lee-slope copy, avalanche.org link; C19/C41 never a rating | `ForecastPanel.tsx:236-256` |
| C24 wind not graded | history query has no wind (`openmeteo.py:75`) |
| C25 walk-forward point for day d ignores day d and later | `c25_*` |
| C26 `skill.tuning` published | `publish.rs:321-325` |
| C42 / C43 Idaho only, and the help text says so (except failed stations, SA-6) | `build_forecast.py:179`, `metrics.ts:229` |
| C60 live % of median rescales by the implied median, or drops when it can't | vitest "C60" |
| C61 page-clock 72 h window matches the engine's (next whole hour; on-the-hour inclusive; blank under 65 of 72 hours) | vitest "C61" |
| F39 / W5 last-good republished as stale within 24 h, unavailable after | `test_f39_*` |
| P12 steady state (4,633) under 10,000 | `test_p12_*` |
| Drive-time filter inclusive (`<= hours`, `App.tsx:55`, `:98`); committed times all <= 8 h; T1 fallback hub is Boise | data check |
| C44 / P8 WASM loaded lazily from the forecast panel only | `ForecastPanel.tsx:67-69`, `engine.ts:71-84` |
| C49 Open-Meteo CC BY 4.0 attribution in footer and panel | `App.tsx:194-195`, `ForecastPanel.tsx:382-383` |

**Not verified:** C45 (WASM matches native exactly). `wasm-bindgen` isn't installed here, so `engine.node.test.ts` is skipped. CI builds it before `npm test`.

**Out of my scope (read, not tested):** T5-T19, W1-W2, W8-W14, P1-P11, P15-P18.

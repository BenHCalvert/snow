# Gates: Snow Within Reach (whole app)

- Pinned SHA: `46ea64769de440d5acfa8d96f2eb5a0cffb4925b` (no product code changed; only new test files)
- Worktree where the gates were written and run: `/workspace/snow/.claude/worktrees/agent-aaf8a52205c49ffc9`
- Copies of every new test file: `packet/tests/` (repo-relative paths preserved)
- Spec IDs refer to `../specs.md` (including its "Interim rulings" table) and `../inventory.md`.
- Live calls used: 0 of the 20 allowed. Every NRCS/Open-Meteo response is a stub or a committed fixture.

## Status rules

- **PASSING**: the gate passes now, and it failed on a deliberate violation (fail-first) that was then reverted.
  The mutation and the failing line are listed for each.
- **FAILING**: the gate fails against current code. This is a finding; the test is kept as is. Fail-first is
  implicit (it fails now); a FAILING gate has not yet been shown to pass on fixed code.
- **UNVERIFIED / N/A / UNDECIDED**: no gate (reason given in the last section).

## Summary

| Suite | File | Gates | PASSING | FAILING |
|---|---|---|---|---|
| Engine (Rust, `cargo test --locked`) | `engine/tests/review_gates.rs` | 10 | 4 | 6 |
| Pipeline + workflow + data (Python unittest) | `pipeline/tests/test_review_gates.py` | 21 | 9 | 12 |
| Docs follow the code (Python unittest) | `pipeline/tests/test_review_docs.py` | 4 | 0 | 4 |
| Front end (vitest) | `web/src/{app,panel,live}.gates.test.ts(x)`, `web/src/budgets.gates.node.test.ts` | 32 | 20 | 12 |
| Existing tests mapped to spec items (fail-first run here) | `pipeline/tests/test_forecast.py`, `web/src/engine.node.test.ts` | 6 | 6 | 0 |
| **Total** | | **73** | **39** | **34** |

Suite runs after adding the gates (worktree, WASM built with `sh engine/build-wasm.sh`, wasm-bindgen 0.2.130):

```text
engine:   cargo fmt --check -> clean
          src/lib.rs 64 passed; tests/cli.rs 3 passed; tests/galena.rs 7 passed      (baseline 74, unchanged)
          tests/review_gates.rs: test result: FAILED. 4 passed; 6 failed
pipeline: Ran 56 tests ... FAILED (failures=16)    (31 baseline pass; 9 new pass; 12 + 4 new fail)
web:      npx tsc -b -> clean
          Test Files  4 failed | 3 passed (7)
          Tests  18 failed | 75 passed (93)        (baseline 50 + 3 WASM tests now run and pass)
```

Test harness note: there is no DOM library in `web/` and adding one is a new dependency (not approved). Component
gates therefore run `App` and `ForecastPanel` on a small hook runtime, `web/src/test/hooks-harness.ts`, which replaces
React's five hooks (`useState`, `useEffect`, `useMemo`, `useCallback`, `useRef`) via `vi.mock("react")`, runs effects
and timers (vitest fake timers), and reads the rendered element tree. Child components (`SnowMap`, `SiteDetail`, chart
components) are not rendered. This drives the real component code, state and effects, but not real React scheduling,
the DOM, MapLibre or WebGL. A Playwright runner (scenarios S1-S30) would cover those; it needs a new dev dependency.

**CI warning:** merging these files as they are turns the `build` job red (34 failing gates), which blocks every
deploy (the deploy job `needs: build`). Land them together with fixes, or run them in a separate, non-blocking job
until they pass. `budgets.gates.node.test.ts` P2/P3 only run when `web/dist` exists; CI builds `dist` after
`npm test` (`deploy.yml:65-69` before `:85-87`), so enforcing P2/P3 in CI needs a step after "Build site".

---

## Engine gates (`engine/tests/review_gates.rs`)

| ID | Spec items | Test | Status | Evidence |
|---|---|---|---|---|
| G-E1 | T9, F12 | `gate_t9_out_of_order_time_axis_fails_cleanly` | **FAILING** | `"[\"2026-12-18T07:00\", \"2026-12-18T08:00\", \"2026-12-18T06:00\"] -> Ok(Ok(0))"` (accepted, every series empty) and `"... \"2026-12-17T00:00\"] -> Err(\"panicked: capacity overflow\")"` |
| G-E2 | T9, F12 | `gate_t9_time_axis_length_is_bounded` | **FAILING** | `a 2-year hourly axis (17,500+ slots per variable) was accepted: Ok(Ok(17545))` |
| G-E3 | T18, F40 | `gate_t18_one_hostile_station_cannot_abort_the_build` | **FAILING** | `build must isolate a bad station, got Err("panicked: capacity overflow")` (one station with a backwards time axis aborts the whole build) |
| G-E4 | T5, R7 | `gate_t5_detail_file_names_cannot_traverse` | **FAILING** | `"../../escape:ID:SNTL" -> "../../escape_ID.json" is not a bare file name` |
| G-E5 | T5, R7, W9 | `gate_t5_cli_writes_only_inside_out_dir` | **FAILING** | `the engine wrote /tmp/snow-gate-t5-21515/a/escape_ID.json outside the output directory` |
| G-E6 | C1, C2 | `gate_c1_c2_snow_ratio_and_split` | PASSING | Mutation `slr.rs` `SLR_CAP: f64 = 13.0` -> `14.0`: `assertion 'left == right' failed: capped at 13:1`; reverted, passes |
| G-E7 | C3, C12 | `gate_c3_c12_models_and_priors` | PASSING | Mutation `model.rs` ECMWF `prior: [1.0, 1.3, 1.4]` -> `[1.0, 1.3, 0.8]`: `assertion 'left == right' failed: lead 3`; reverted, passes |
| G-E8 | C13, C6 | `gate_c13_bias_correction_off_by_default` | PASSING | Mutation `weights.rs` `bias_correct: false` -> `true` in `Default`: `assertion failed: !Config::default().bias_correct`; reverted, passes |
| G-E9 | F19 | `gate_f19_all_null_model_is_excluded` | PASSING | Mutation `hourly.rs` `if p.iter().all(Option::is_none) {` -> `if false {`: `gate_f19_all_null_model_is_excluded --- FAILED`; reverted, passes |
| G-E10 | C17 (Q9 "Docs follow the code") | `gate_c17_readme_lists_every_call` | **FAILING** | `README.md does not name these calls the engine emits: ["Light snow", "No new snow"]` (an exhaustive `match` breaks compilation if a new call is added without updating the gate) |

## Pipeline, workflow and committed-data gates (`pipeline/tests/test_review_gates.py`)

Forecast tests run the real release engine (`engine/target/release/snow-engine`), with Open-Meteo and NRCS stubbed
through `build_forecast.build(fetch=...)`, a shell stand-in engine, or `mock.patch`. They skip if the engine isn't built
(as the existing `Build` tests do); CI builds it first (`deploy.yml:57-60`).

| ID | Spec items | Test | Status | Evidence |
|---|---|---|---|---|
| G-P1 | F13, Q6 | `ForecastFailureModes.test_f13_engine_models_failure_republishes_last_good` | **FAILING** | `AssertionError: 'unavailable' != 'stale'` (a 3-hour-old last-good exists but `models` failing goes straight to unavailable) |
| G-P2 | F14 | `ForecastFailureModes.test_f14_engine_build_failure_falls_back` | PASSING | Mutation `build_forecast.py` `if res.returncode != 0:` -> `if False:`: `FileNotFoundError: [Errno 2] No such file or directory: '/tmp/tmpczqazkxz/data/forecast'`; reverted, passes |
| G-P3 | F15, C30, Q6 | `ForecastFailureModes.test_f15_engine_timeout_falls_back_instead_of_raising` | **FAILING** | `engine timeout escaped build_forecast.build and would fail the deploy: TimeoutExpired([... 'snow-engine', 'build', '--input', ...], 600)` |
| G-P4 | Q6, N3 | `ForecastFailureModes.test_q6_missing_stations_json_does_not_raise` | **FAILING** | `build_forecast.build raised FileNotFoundError(2, 'No such file or directory'); the 'never fails the deploy' step would fail` |
| G-P5 | F11, N4 | `ForecastFailureModes.test_f11_partial_history_failure_uses_yesterdays_cache` | **FAILING** | `AssertionError: None != 'yesterday' : the station whose history fetch failed should fall back to yesterday's cached history` |
| G-P6 | T13, F17 | `ForecastFailureModes.test_t13_f17_corrupt_cache_is_ignored` | PASSING | Mutation `load_history_cache` `except Exception as e:` -> `except KeyError as e:`: test errors at `self.assertEqual(bf.build(...), "ok")`; reverted, passes |
| G-P7 | F6 | `ForecastFailureModes.test_f6_observation_batch_failure_is_not_fatal` | PASSING | Mutation `fetch_obs` `continue` -> `raise`: `urllib.error.URLError: <urlopen error down>`; reverted, passes |
| G-P8 | P12 (minute budget) | `ForecastFailureModes.test_p12_minute_budget_is_at_most_500` | PASSING | Mutation `openmeteo.Budget(per_minute=500)` -> `700`: `AssertionError: False is not true : [700]`; reverted, passes |
| G-P9 | P12, F16, Q2 ("under 10,000/day including the cache-miss case") | `OpenMeteoDailyBudget.test_p12_daily_calls_stay_under_10000_even_when_the_cache_is_lost` | **FAILING** | `17578.97142857143 not less than 10000 : forecast 348/run + history 1849/run x 8 runs = 17579 calls/day` |
| G-P10 | T5, R7 | `SnapshotTrust.test_t5_hostile_triplet_cannot_write_outside_series` | **FAILING** | `Lists differ: [PosixPath('/tmp/tmp6_kjwwoo/site/evil_ID.json')] != []` |
| G-P11 | T5 | `SnapshotTrust.test_t5_invalid_station_metadata_is_skipped` | **FAILING** | `Lists differ: ['../../evil:ID:SNTL', '777:ID:SNTL'] != []` (bad triplet and a station at 0°, 0° are published) |
| G-P12 | T6 | `SnapshotTrust.test_t6_negative_depth_and_swe_are_treated_as_missing` | **FAILING** | `AssertionError: -99.0 is not None : negative snow depth was published` |
| G-P13 | F1, F4 | `SnapshotTrust.test_f1_f4_nrcs_down_or_malformed_fails_closed` | PASSING | Mutation `build_data.py` wraps `sts = [s for st in states for s in stations(st)]` in `try/except: sts = []`: `AssertionError: Exception not raised`; reverted, passes |
| G-P14 | F3, C37, Q4 (keep `> 2 days`) | `SnapshotTrust.test_f3_c37_missing_station_is_stale` | PASSING | Mutation `metrics.py` `return asof is None or` -> `return asof is not None and`: `self.assertTrue(recs["491:ID:SNTL"]["stale"]) AssertionError: False is not true`; reverted, passes |
| G-P15 | T14 | `CommittedInputs.test_t14_drive_times_are_within_8_hours_for_every_hub` | PASSING | Mutation `drive_times.json` `"1000:OR:SNTL":2.63` -> `9.63`: `AssertionError: False is not true : bend -> 1000:OR:SNTL: 9.63 h`; reverted, passes |
| G-P16 | C47 | `CommittedInputs.test_c47_pipeline_imports_only_the_standard_library` | PASSING | Mutation: `import yaml` added to `metrics.py`: `Lists differ: ['metrics.py: yaml'] != []`; reverted, passes |
| G-P17 | C31, C54 | `Workflow.test_c31_c54_schedule_is_every_3_hours` | PASSING | Mutation `deploy.yml` cron `"17 */3 * * *"` -> `"17 */6 * * *"`: `AssertionError: '*/6' != '*/3'`; reverted, passes |
| G-P18 | T17, Q16 | `Workflow.test_t17_actions_are_pinned_to_a_commit_sha` | **FAILING** | `Lists differ: ['actions/checkout@v4', 'actions/setup-pyt[199 chars]@v4'] != []` (all 9 `uses:` are tag or branch pins) |
| G-P19 | T17, Q16 | `Workflow.test_t17_write_permissions_are_scoped_to_the_deploy_job` | **FAILING** | `'pages: write' unexpectedly found in 'name: Refresh data and deploy ... permissions:\n  contents: read\n  pages: write\n  id-token: write' : pages: write granted at workflow level` |
| G-P20 | T15 | `ManualTools.test_t15_negative_osrm_duration_aborts` | **FAILING** | `negative OSRM duration accepted: [-1.0, 2.0]` |
| G-P21 | T19 | `ManualTools.test_t19_csv_output_has_no_formula_cells` | **FAILING** | `Lists differ: ['"=HYPERLINK(""http://x""', '@SUM(1)'] != []` |

## Docs-follow-the-code gates (`pipeline/tests/test_review_docs.py`)

These encode the interim rulings that the code is the truth and the docs must match (Q1, Q2, Q3, Q4).

| ID | Spec items | Test | Status | Evidence |
|---|---|---|---|---|
| G-D1 | C35, C36, C51, Q1 | `test_q1_hub_count_in_docs_matches_hubs_json` | **FAILING** | 5 stale claims; `pipeline/hubs.json` has 18: README `15 hub cities`, `15 mountain-west cities`; DECISIONS `15 hub cities`, `15 mountain-west hubs`; PRODUCT `15 mountain-west hub cities` |
| G-D2 | C48, P13, Q2 | `test_q2_documented_daily_open_meteo_total_matches_the_code` | **FAILING** | `DECISIONS.md says about 3000/day; the code makes ~4633/day (2784 forecast + 1849 history), before retries and push/manual runs` |
| G-D3 | C56, Q3 | `test_q3_decisions_do_not_claim_nrcs_never_sees_visitors` | **FAILING** | `web/src/live.ts calls NRCS from every visitor's browser, but DECISIONS.md #1 says NRCS sees one request batch every 3 hours instead of one per visitor` |
| G-D4 | C37, C53, Q4 | `test_q4_stale_wording_matches_the_threshold` | **FAILING** | `Lists differ: ['docs/DECISIONS.md', 'docs/PRODUCT.md', 'web/src/App.tsx'] != []` (all say "2+ days"; code is `> 2` days). The "reporting within 48 h" check comes after this assertion and will also fail (PRODUCT.md:65) |

## Front-end gates (vitest)

`web/src/app.gates.test.tsx` (App on the hook harness, network stubbed; `SnowMap` and `SiteDetail` mocked):

| ID | Spec items | Test | Status | Evidence |
|---|---|---|---|---|
| G-W1 | T3 | `T3: an unknown metric falls back to depth in the page and the URL` | PASSING | Mutation `App.tsx` `isMetric` -> `m != null && true`: `× ... T3: an unknown metric falls back to depth`; reverted, passes |
| G-W2 | T2, Q11, C50, C51 | `T2: hours=%s becomes %s in the URL and the label` (6 cases) | **FAILING** | `hours=abc`: `expected 'NaN' to be '4'`; `hours=`: `expected '0' to be '4'`; `hours=99`: `expected '99' to be '8'`; `hours=0`: `expected '0' to be '1'`; `hours=-3`: `expected '-3' to be '1'`; `hours=3.5` passes |
| G-W3 | T1, W14 | `T1: an unknown hub shows the default hub and rewrites the URL to it` | **FAILING** | `expected 'nowhere' to be 'boise'` (page shows Boise; URL keeps `from=nowhere`) |
| G-W4 | T4 | `T4: a site param that matches no station opens no detail and builds no request` | PASSING | Mutation `App.tsx` `sel = ... ?? null` -> `?? (selected && reachable[0] ? { ...reachable[0], t: selected } : null)`: `× ... T4: a site param that matches no station ...`; reverted, passes |
| G-W5 | F26, T8 | `F26: a malformed NRCS body doesn't leave the header stuck on 'Getting live readings…'` | **FAILING** | `expected '❄️ Snow Within ReachGetting live read…' not to contain 'Getting live readings'`; vitest also reports `Unhandled Rejection TypeError: Cannot read properties of null (reading 'data') ❯ el src/live.ts:135:51` |
| G-W6 | F24, F25 | `F24: NRCS down shows the snapshot, says so, and offers Retry` | PASSING | Mutation `App.tsx` `bad.forEach((t) => next.add(t));` -> `void bad;`: `× ... F24: NRCS down shows the snapshot`; reverted, passes |
| G-W7 | P5, A2, A3, A4 | `P5: dragging the slider sends one request for the new stations; changing the metric sends none` | PASSING | Mutation debounce `400` -> `0`: `× ... P5: dragging the slider`; second mutation (refetch all in range, `metric` in deps): `× ... P5`; both reverted, passes |
| G-W8 | P15 | `P15: the page makes no Open-Meteo call on load` | PASSING | Mutation: a `fetch("https://api.open-meteo.com/...")` added to the load effect: `× ... P15: the page makes no Open-Meteo call on load`; reverted, passes |
| G-W9 | F30 | `F30: a missing stations.json shows the error screen` | PASSING | Mutation `.catch(() => setError(true))` -> `.catch(() => {})`: `× ... F30: a missing stations.json shows the error screen`; reverted, passes |
| G-W10 | F31, K1 | `F31: an unavailable forecast leaves the map working and says so on the forecast metric` | PASSING | Mutation help condition `!usable(forecast)` -> `false`: `× ... F31: an unavailable forecast ...`; reverted, passes |
| G-W11 | F33 | `F33: a hung snapshot request ends in an error or the data, not an endless loading screen` | **FAILING** | `expected 'Loading snow data…' not to contain 'Loading snow data'`. The spec gives no number ("no infinite wait"); the gate allows 60 s, three times the 20 s the page gives NRCS and Open-Meteo. Change the bound if the user picks another |
| G-W31 | T12 | `T12: a stations.json that isn't a list shows the error screen` | **FAILING** | `expected 'TypeError: stations.filter is not a f…' to be ''` (render throws; with no error boundary the real page would go blank) |
| G-W12 | C49 | `C49: the footer carries the Open-Meteo CC BY 4.0 attribution` | PASSING | Mutation `>CC BY 4.0</a>` -> `>license</a>`: `× ... C49`; reverted, passes |

`web/src/live.gates.test.ts`:

| ID | Spec items | Test | Status | Evidence |
|---|---|---|---|---|
| G-W13 | T8, F26 | `T8: %s resolves with the batch listed as failed` (4 bodies) | **FAILING** | 3 of 4 reject: `"rejected": "TypeError: Cannot read properties of null (reading 'data')"` for `[null]`; also a data element without `stationElement`, and a value without `date`. A non-array body is already handled (passes) |
| G-W14 | P5 | `P5: 345 stations (Salt Lake City at 8 h) are 9 requests, never more than 4 at once, each with a timeout` | PASSING | Mutation `live.ts` `PARALLEL = 4` -> `8`: `× fetchLive load on NRCS (P5) > P5: 345 stations ...`; reverted, passes |

`web/src/panel.gates.test.tsx` (ForecastPanel on the hook harness; engine loader mocked; fixtures `490_ID.json` and `forecast.json`):

| ID | Spec items | Test | Status | Evidence |
|---|---|---|---|---|
| G-W15 | F10, N5 | `F10: a failed Idaho station is told its forecast is unavailable` | **FAILING** | `expected 'Snow forecastThe multi-model forecast…' not to contain 'next on the list'` (fixture index lists `999:ID:SNTL` in `failed`) |
| G-W16 | C43, C44, P8 | `C43: a station outside Idaho says the forecast covers Idaho for now` | PASSING | Mutation string `covers Idaho stations for now` -> `covers some stations for now`: `× ... C43`; reverted, passes |
| G-W17 | F31 | `F31: an unavailable forecast says it isn't available right now` | PASSING | Mutation `: forecast?.status === "unavailable"` -> `: false`: `× ... F31: an unavailable forecast says it isn't available right now`; reverted, passes |
| G-W32 | F32 | `F32: a missing forecast detail file says so` | PASSING | Mutation `.catch(() => setLoadErr(true))` -> `.catch(() => {})`: `× ... F32: a missing forecast detail file says so`; reverted, passes |
| G-W18 | F21, C29, K3 | `F21: no engine shows the published forecast with the toggles disabled and explained` | PASSING | Mutation `disabled={engine === null}` -> `disabled={false}`: `× ... F21`; reverted, passes |
| G-W19 | F22, K3 | `F22: a throwing re-blend keeps the published forecast` | PASSING | Mutation `console.warn("Re-blend failed; ...", e)` -> `throw e`: `× ... F22`; reverted, passes |
| G-W20 | F23, T10, C29 | `F23: Open-Meteo 429 on Refresh shows the reason and keeps the published forecast` | PASSING | Mutation catch block `setFetching("error")` -> `setFetching("idle")`: `× ... F23`; reverted, passes |
| G-W21 | T11 | `T11: a very long upstream reason is cut to 200 characters` | **FAILING** | `expected 5000 to be less than or equal to 200` |
| G-W22 | P15, F29 | `P15: one automatic Open-Meteo call only when the published forecast is over 6 hours old` | PASSING | Mutation `AUTO_REFRESH_MS = 6 * 3600_000` -> `0`: `× ... P15: one automatic Open-Meteo call ...`; reverted, passes |
| G-W23 | C44, P8 | `C44: the engine is requested when a covered site opens` | PASSING | Mutation `if (covered) loadEngine()` -> `if (false) loadEngine()`: `× ... C44`; reverted, passes |
| G-W24 | C28, A8 | `C28: the last enabled model can't be turned off` | PASSING | Mutation `enabled.length > 1 ? [...o, id] : o` -> `[...o, id]`: `× ... C28`; reverted, passes |
| G-W25 | C19, C23, C41 | `C23: wind loading days carry the lee-slope note and the avalanche center link` | PASSING | Mutation `so likely drifting on lee slopes` -> `so drifting`: `× ... C23`; reverted, passes |

`web/src/budgets.gates.node.test.ts` (measures build output; WASM built with rustc 1.97.0 here, CI uses `stable`, so sizes can drift by toolchain):

| ID | Spec items | Test | Status | Evidence |
|---|---|---|---|---|
| G-W26 | P8 | `P8: the WASM is at most 400 KB raw and 150 KB gzipped` | **FAILING** | `expected { raw: false, gzip: true } to deeply equal { raw: true, gzip: true }`: `snow_engine_bg.wasm` is 416,729 bytes raw (limit 409,600), 100,340 bytes gzip -9 |
| G-W27 | C46 | `C46: the WASM is about 335 KB as documented` | **FAILING** | `expected 0.21481168376865667 to be less than 0.15` (417 KB vs "about 335 KB", DECISIONS.md:90) |
| G-W28 | P2 | `P2: critical-path JS is at most 350 KB gzipped` | **FAILING** | `expected 381 to be less than or equal to 350` (one 1,406,930-byte JS chunk; vite reports `gzip: 391.48 kB`) |
| G-W29 | P3 | `P3: Recharts is lazy-loaded, or the critical path still fits P2` | **FAILING** | `expected false to be true` (Recharts is in the single entry chunk and the chunk is over P2) |
| G-W30 | P8 | `P8: index.html does not preload the engine` | PASSING | Violation: `<link rel="preload" href="./engine/snow_engine_bg.wasm">` added to `dist/index.html`: `× ... P8: index.html does not preload the engine`; restored, passes |

## Existing tests mapped to spec items (fail-first run in this worktree)

| ID | Spec items | Existing test | Status | Evidence |
|---|---|---|---|---|
| G-X1 | F7, W5, W6, F39, C30 | `test_forecast.Build.test_open_meteo_down_republishes_a_recent_build_as_stale` (+ `..._with_no_previous_build_is_unavailable`) | PASSING | Mutation `MAX_STALE_HOURS = 24` -> `48`: `AssertionError: 'stale' != 'unavailable'`; reverted, passes |
| G-X2 | F8 | `test_forecast.FetchBatched.test_daily_limit_fails_the_rest_without_calling` | PASSING | Mutation `break  # the rest would fail the same way` -> `pass`: `AssertionError: 6 != 2`; reverted, passes |
| G-X3 | F8 | `test_forecast.Get.test_daily_limit_is_not_retried` | PASSING | Mutation drop `"daily" in reason.lower() or`: `"Daily API request limit" does not match "IndexError: pop from empty list"`; reverted, passes |
| G-X4 | P14, C9 | `test_forecast.Build.test_builds_idaho_and_caches_history_for_the_day` | PASSING | Mutation `missing = [...]` -> `missing = sts`: `Lists differ: ['forecast', 'history'] != ['forecast']`; reverted, passes |
| G-X5 | T9 (location count) | `test_forecast.FetchBatched.test_a_short_response_fails_the_batch` | PASSING | Mutation `if len(res) != len(chunk):` -> `if False:`: `AssertionError: {'490:ID:SNTL': {}} != {}`; reverted, passes |
| G-X6 | C45, S28 | `web/src/engine.node.test.ts` (3 tests; skipped at baseline because the WASM wasn't built) | PASSING | Mutation `SLR_CAP 13.0 -> 14.0`, WASM rebuilt: `× WASM engine > re-blends the published forecast to exactly what the native engine wrote`; reverted and rebuilt: `Tests 3 passed (3)` |

Other existing tests that already cover spec items (not fail-first checked here, so UNVERIFIED as gates): F18/C15/C16
(`blend.rs` `a_model_missing_for_a_day_gets_no_weight_that_day`, `hourly.rs` `gfs_is_dropped_only_on_days_it_copies_hrrr`,
`tests/galena.rs`), F20 (`calls.rs` `out_of_range_days_get_no_call`), C7/T6 gauge (`obs.rs` tests), C8 (`verify.rs`
`grades_only_wet_days`), C14 (`blend.rs` `weighted_percentiles_interpolate`, `the_range_reflects_model_disagreement`),
C20/C21 (`daily.rs` `circular_mean_wraps_around_north`, `blend.rs` `wind_blends_per_day_and_wraps_direction`), C22
(`calls.rs` `wind_loading_needs_new_snow_and_strong_wind`), C25 (`eval.rs` `walk_forward_learns_only_from_the_past`),
C11 (`weights.rs` `stations_shrink_toward_the_regional_record_when_pooled`), F27/F28/C60 (`live.test.ts` summarize and
applyLive), C61 (`forecast.test.ts` `next72`).

## Spec items with no gate

| Items | Status | Why / what would verify it |
|---|---|---|
| T7, F5, W1 data sanity gate, S25 | UNDECIDED | Q12 ruling: "UNDECIDED (would block deploys)". No gate built. |
| W4, N6 (promote a mostly-failed build to last-good) | UNDECIDED | Q7 ruling: "UNDECIDED (changes what is published)". |
| C22 day-0 wind loading, N8 | UNDECIDED | Q8 ruling: "UNDECIDED (user-visible badge logic)". |
| C55, Q5 | N/A | Q5 ruling: "No new warning threshold." |
| F2, P11 | N/A | Q14 ruling: "No overall upstream deadline required." |
| F34, F35, T16, S16 | UNVERIFIED | Needs a real browser (WebGL, MapLibre style/tile failure). Playwright with request routing; new dev dependency needs approval. |
| P1, P4, P6, P7, P9, P10, P16, P17, P18, C10, S1, S7, S8, S18 | UNVERIFIED | Need real data or timing: the approved Phase 5 live run and the perf review. P4 needs a real `forecast.json` (the fixture has 2 sites). |
| S1-S30 as scenarios | UNVERIFIED | No scenario runner in the repo. Many S rows are covered piecemeal by the gates above (S5 by G-W1..W4, S12 by G-W6, S13 by G-W5/W13, S14 by G-W20/W21, S15 by G-W18, S17 by G-W15/W16, S19-S21 by G-X1/G-P1..P3, S22 by G-X4, S23 by G-P5, S24 by G-P13, S26 by G-P10/E4/E5, S27 by G-E1..E3, S28 by G-X6). |
| T12 for SF4-SF6 shapes | UNVERIFIED | Only the SF1 shape is gated (G-W31). |
| W2 atomic writes, W3 (forecast/ deleted before the engine runs), W7, W9 ordering | Code reading only | See code-map.md items 2 and 3. |
| C2 doc wording ("rain above 35°F" vs code all rain at 35°F) | Code PASSING (G-E6); doc wording not gated | Not covered by an interim ruling; noted for the user. |

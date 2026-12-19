# Loop 2: future-maintainer review

- Commit reviewed: `0e1bc12840eb35e659e291c4350315318ba74b0e` (`git rev-parse HEAD` confirmed; the worktree was on 46ea647 and was moved with `git checkout --detach`).
- Worktree: `/workspace/snow/.claude/worktrees/agent-a58b5f1f5d22c9b19`
- Perspective: where the next change is likely to break things without a test noticing.
- Product code: **unchanged**. `git diff --stat HEAD` is empty; `git status` shows only the untracked review files listed under "Repro files". Every mutation was applied and restored by script (try/finally), and each run ends with a `git diff` check that printed "clean".
- Baseline: `cargo test --locked` (128 tests) passes in about 12 s, `python -m unittest discover -s pipeline/tests` (110) in about 7 s, and `npx vitest run` (143, plus 3 skipped) in about 9 s. All pass with the WASM built.
- Live calls: 1 NRCS station-list request (used to check whether any real station sits on the rounding edge in M-6). No Open-Meteo calls.

## 1. Attacks, ranked by likely impact

1. JSON contracts with no shared schema: pipeline to engine input, engine to front end index and detail, and pipeline to front end `stations.json`. Test: rename a field on one side only and see whether any suite fails.
2. Engine tuning constants and inline thresholds that decide what users see. Test: mutate them and see whether any suite fails, including the WASM parity tests that CI runs.
3. Validation rules copied across Python, Rust and TypeScript: triplet rule, negative depth/SWE, elevation rounding, stale threshold, 72-hour rule. Test: show that the copies differ.
4. UI copy that restates engine and pipeline numbers (thresholds, model count, "Idaho only"). Test: make a realistic maintainer change and see whether anything fails.
5. Gates that never run in CI (size budgets) and fixtures that can drift from real engine output.
6. Magic numbers for budgets and cooldowns (browser Open-Meteo auto-refresh, NRCS timeout, lag guard, retry policy). Test: mutation.
7. Test reliability: wall-clock dependence, network dependence, slow tests, weak assertions, and the custom React hook emulator.
8. Version coupling: wasm-bindgen CLI vs the crate, pinned action SHAs vs their tags, and `dist/snotel-data.skill` vs its source.

## 2. Confirmed findings

### M-1 (High): renaming a pipeline-to-engine input key silently strips verification, and every test passes
- `engine/src/publish.rs:43-44`: `#[serde(default)]` / `pub obs: Option<ObsInput>,`. Every `StationInput` field except `t` and `offset_h` is defaulted, and unknown keys are ignored.
- `pipeline/build_forecast.py:281`: `"history": history.get(s["t"]), "obs": obs.get(s["t"]), "recent": s.get("dDepth3"),`. The contract exists only as string keys.
- **Repro, scenario:** `python3 review/future-maintainer/drift.py rename_obs` renames `"obs"` to `"observed"` in build_forecast.py. Result: **cargo PASS, unittest PASS, vitest PASS**.
- **Repro, failing test:** `engine/tests/maintainer_loop2.rs` (`cargo test --test maintainer_loop2`) fails with `unknown key 'observed' was dropped without a trace; warnings: {}`. The build succeeds, the station gets no warning, and `failed` is empty. `build_forecast.py` would publish the result as `ok` and promote it to last-good (`build_forecast.py:306`).
- **Why no test catches it:** the pipeline's real-engine tests feed empty history and observations (`test_failure_modes.py:343` `"history": lambda: ({}, {}), "obs": lambda: {}`), and the engine tests build their own input.
- **Spec:** C6 ("computes, per station, model, and lead day, the typical miss"), C11, and T18 (serde schema as the validation for E2).
- Renaming `history` is caught, but only incidentally (`test_partial_history_failure_uses_yesterdays_history_all_day` hits a KeyError).

### M-2 (High): nothing checks that the committed web fixtures still match engine output, so engine changes skip the front-end tests
- `engine/tests/galena.rs:146-148`: `if std::env::var("SNOW_WRITE_FIXTURES").is_err() { return; }`. Fixtures are only ever written, never compared.
- Today they do match: regenerating them gave no diff (this part held).
- **Repro, field rename:** `drift.py rename_h0` adds `#[serde(rename = "start")]` to `IndexSite.h0` (`publish.rs:163`). Result: **cargo PASS, unittest PASS, vitest PASS**. In production `next72` (`forecast.ts:109`, which reads `site.h0`) would return null for every station, so the "Forecast snow" ranking goes blank site-wide.
- **Repro, behavior change:** `mutate.py rs R3` changes `POWER` from 16.0 to 12.0 (`weights.rs:42`, C10 "error to the 16th power"). The mutant **survives cargo test and the WASM parity tests** (`mutate.py wasm R3`). `equivalence.sh` shows it changes 55 lines of `forecast.json` and the Galena detail, so it is not an equivalent mutant.
- **Same result for `WET`** from 0.05 to 0.1 (`verify.rs:13`, C8 "Only wet days count"): it changes 110 lines of `forecast.json` and nothing fails.
- **Why the parity test misses these:** the WASM parity test re-blends the fixture's own `params`, so changes to grading or weighting never show up there.
- **Spec:** C10, C8, C45 (parity is checked against a fixture that can be stale), and T12.

### M-3 (Medium): browser live readings skip the pipeline's negative depth/SWE rule, so the page can show negative depth and % of normal
- The pipeline treats negative depth/SWE as missing: `pipeline/build_data.py:107` `NON_NEGATIVE = ("WTEQ", "SNWD")  # ... a negative reading is a sensor fault` and `:139` `if e in NON_NEGATIVE and value is not None and value < 0:`.
- The browser copy keeps any number: `web/src/live.ts:64-65` `pts.filter((p) => typeof p.value === "number")`.
- **Repro:** `web/src/maintainer.loop2.test.ts` has 2 tests, and both fail. One reads `expected -4 to be null` (live depth). The other shows `applyLive` replacing a good snapshot (20", 80%) with -4" depth and -20% of normal.
- **Spec:** the loop-1 ruling on hostile data (M7, "Same idea for NRCS (negative depth/SWE treated as missing)"), plus T6 and T8.

### M-4 (Medium): in-app help text restates engine thresholds, and no test reads it
- `ForecastPanel.tsx:430`: `Powder is 4" or more with highs at or below 31°F`.
- `:434-435`: `at least 2" ... 15 mph or gusts of at least 30 mph`.
- `:423`: `8:1 near freezing, up to 13:1`, plus the 32°F and 35°F split.
- `pipeline/tests/test_review_docs.py` ties README and DECISIONS to the Rust constants. Of the app's own text it checks only the App.tsx footer.
- **Repro:** `drift.py gust` and `drift.py powder` change the constant and the README/DECISIONS text the way a maintainer would after the docs test fails. Result: **unittest PASS, vitest PASS**, while the panel still says 30 mph / 4". Cargo fails only on Rust tests that pin the literal value, which the maintainer updates as part of the change. A guard would be the same `rust_const` checks applied to `ForecastPanel.tsx`.
- **Spec:** C1, C18, C22 and C23 (the user-facing copy is the claim).

### M-5 (Medium): `FORECAST_STATES` is described as "one setting" but is coupled to UI copy and to regional pooling
- `pipeline/build_forecast.py:43-44`: `# Idaho first ... Add states here to expand.` / `FORECAST_STATES = ["ID"]`.
- **Repro:** `drift.py states` sets it to `["ID", "OR"]`. Result: **all three suites PASS**.
- **What then goes wrong:** the text stays Idaho-only (`metrics.ts:47` "Idaho stations only for now", `ForecastPanel.tsx:196` "covers Idaho stations for now", `:412` "{n} Idaho stations", `:425` "across all Idaho stations").
- **Hidden coupling:** the engine pools every input station into one regional record (`publish.rs:335-342`, `region.entry(id)...merge(st)` with no per-state key). Adding Oregon therefore changes Idaho stations' weights, which no longer matches "leans on the record of every Idaho station combined".
- **Spec:** C42, C11 and C43.

### M-6 (Low, latent): the browser's Open-Meteo request is not the same request as the pipeline's
- `forecast.ts:121` says "The same request the scheduled job makes". But `forecast.ts:126` uses `String(Math.round(s.elev * 0.3048))`, while `openmeteo.py:83` uses `str(round(s["elev"] * 0.3048))`.
- Python rounds halves to even, so 5,625 / 6,875 / 8,125 ft become 1714 / 2096 / 2476 m in Python and 1715 / 2097 / 2477 m in the browser.
- **Repro:** `pipeline/tests/test_maintainer_loop2.py::BrowserRequestMatchesThePipeline` fails with `'1714' != '1715'`.
- **Effect today:** no active SNOTEL station sits on that edge (1 live NRCS call over 919 stations), so the numeric effect is nil now. The two copies are tested only against hand-written values, each with its own test. Mutant W26 (`Math.floor`) survives.
- **Spec:** C27.

### M-7 (Low): the pipeline's and the engine's triplet rules differ
- `pipeline/metrics.py:5`: `TRIPLET = re.compile(r"\d+:[A-Z]{2}:SNTL")`. This allows any length, and Python's `\d` matches non-ASCII digits.
- `engine/src/publish.rs:106`: `(1..=10).contains(&id.len()) && id.bytes().all(|b| b.is_ascii_digit())`.
- A triplet such as `12345678901:ID:SNTL` or `١٢:ID:SNTL` gets a series file and a map marker from the pipeline, but the engine lists it as failed.
- **Repro:** `test_maintainer_loop2.py::TripletRuleMatchesTheEngine` (2 failures). Mutants P3 (`[\w.]+`) and R7 (`1..=100`) also survive.
- **Spec:** T5. Real NRCS ids are at most 4 digits, so this is low impact.

### M-8 (Medium): the size-budget gates never run in CI
- `web/src/budgets.gates.node.test.ts:13`: `describe.skipIf(!existsSync(new URL("index.html", dist)))`.
- `deploy.yml:74` runs `npm test` before `:107` `npm run build`, and nothing runs the file again afterwards. In CI's fresh checkout P2, P3 and P8 are always skipped. Locally a stale `web/dist` makes them measure an old build.
- **Repro:** the baseline `npx vitest run` reports `budgets.gates.node.test.ts (3 tests | 3 skipped)`. After `npm run build` the 3 tests pass, so the budgets hold today but are not enforced.
- **Spec:** P2, P3 and P8.

### M-9 (Medium): untested thresholds that cap upstream load or user-visible behavior

From mutation testing, every suite passes with each of these mutations:

| ID | Change (file:line, quoted) | Spec |
|---|---|---|
| W7 | `ForecastPanel.tsx:34` `const AUTO_REFRESH_MS = 6 * 3600_000;` changed to 3 h, which doubles automatic browser Open-Meteo calls | P15 ("> 6 h old") |
| W14 | `live.ts:8` `const TIMEOUT_MS = 20_000;` changed to 200 s | P5 ("20 s timeout each") |
| W1 | `live.ts:14` `const MAX_LAG_HOURS = 6;` changed to 12 (the boundary isn't tested; the only test lags by 18 h) | F27 |
| P8 / P9 | `openmeteo.py:148` `if e.code in (400, 404):` (404 retried 4x) and `:152` `if wait > 120:` changed to 1200 | F9, P11 |
| P6 | `build_forecast.py:168` `timedelta(minutes=-10) <= age` changed to -10 days, so a future-dated last-good is republished | F39 |
| P22, P3 | `metrics.py:7` `LAT_RANGE = (30.0, 50.0)` widened; triplet regex widened | T5 |
| P26 | `build_drive_times.py:18` `MAX_HOURS = 8` changed to 6, while `data.ts:323` `HOURS = { min: 1, max: 8, ...}` still offers 8 | T14, C51 |
| R8, R18, R16 | `hourly.rs:126` `MAX_FORECAST_HOURS = 18 * 24` (x10), `publish.rs:65` `MAX_WINDOW_DAYS = 366` (x10), and `obs.rs:51` observed temperature bound (x10): bounds no test exercises | T9, T18, M7 |

### M-10 (Medium): ski-call thresholds are inline literals that no test pins

`engine/src/calls.rs` has these literals. Each mutant below survives both `cargo test` and the WASM parity tests:

| Line | Literal | Mutant |
|---|---|---|
| :81 | `if t > 34.0 => x` | R15 |
| :95 | `d.rain_share >= 0.4` | R13 |
| :103 | `&& snow < 3.0` (Crust risk) | R11 |
| :107 | `recent_snow >= 3.0` (Stayed cold) | R19 |
| :121 | `if px >= 34.0` (refreeze tag) | R14 |
| :123 | `if tn <= 22.0` (Solid refreeze) | R12 |

These calls and tags are user-visible (C17), unlike the named constants (`POWDER_IN`, `WIND_*`) that tests and docs do pin. Spec: C17 and C18.

### M-11 (Low): the same percentile is written in two places and only one is pinned by `cargo test`
- `blend.rs:334-335` (daily range) and `blend.rs:422-423` (72-hour range) both hard-code `0.2` / `0.8`.
- R6 (daily) is killed by `cargo test`. R5 (72-hour) survives `cargo test` and is caught only by the WASM parity test, which is skipped when the WASM isn't built locally.
- **Spec:** C14.

### M-12 (Low): the model count is copied into tests and UI copy instead of being read from `model.rs`
- `pipeline/tests/test_review_docs.py:30`: `MODELS = 8  # engine/src/model.rs`.
- `pipeline/tests/test_budget.py:29-30`: the list of 8 ids.
- UI text: `metrics.ts:47` "a blend of 8 weather models" and `ForecastPanel.tsx:422` "Eight weather models".
- **Repro:** `drift.py ninth_model` adds a model to `model.rs` and bumps `cli.rs`. Result: **unittest PASS, vitest PASS**. The documented call budget (5 variables x 9 models is about 12% more calls) and the UI copy are now wrong. Cargo still fails on `review_gates.rs:165`, a second Rust pin.
- **Spec:** C3, C48 and ruling Q2 (doc numbers must match the code).

## 3. Suspicions (not shown to be bugs)
- **S-1:** "Stale" uses two different notions of today. The pipeline uses the station's local date (`build_data.py:196`, `local_today`); the browser uses the viewer's local date (`App.tsx:143`, `const today = localDate(new Date(now));`, then `live.ts:110` `daysBetween(day, today) > 2`). A viewer several time zones east can see a station faded that the snapshot calls fresh. C37 doesn't say whose calendar counts.
- **S-2:** The front-end component tests run on a 177-line custom hook emulator (`web/src/test/hooks-harness.ts`), and no test renders with real React or react-dom. The emulator never runs unmount cleanups, renders no child components, and has no StrictMode or Suspense. A change that depends on React semantics it lacks (for example, cleanup on unmount, `useReducer`, `useLayoutEffect`) could pass these tests and behave differently in the browser. I found no concrete masked bug.
- **S-3:** The large components are hard to change safely: `ForecastPanel` is 396 lines with 8 state hooks, 6 effects and race-guard refs, `App` is 246 lines, `blend.rs::blend` is 179 lines and `publish.rs::build` is 119 lines. Their race behavior is covered only through the emulator in S-2.
- **S-4:** `ENGINE_SECONDS = (60, 600)` (`build_forecast.py:50`): the 600 upper bound never applies, because `budget.time_left()` is at most `STEP_SECONDS` (600). Mutant P21 is equivalent. The bound is a magic number that only matters if `STEP_SECONDS` grows.
- **S-5:** Nothing updates the pinned action SHAs (no `.github/dependabot.yml`), and the Rust toolchain is unpinned (`dtolnay/rust-toolchain` "stable", no `rust-toolchain.toml`). This is not a failure today.

## 4. Mutation testing summary

Run with `review/future-maintainer/mutate.py`. A mutant is "killed" if any test fails and "survived" if every test passes. Each mutant ran the same suite CI runs for that language, and the file was restored after each one.

| Suite | Mutants | Killed | Survived |
|---|---|---|---|
| Python (`unittest discover`) | 26 | 16 | 10: P3, P6, P8, P9, P12, P13, P14, P21 (equivalent), P22, P26 |
| TypeScript (`vitest run`) | 27 | 20 | 7: W1, W7, W11, W14, W20, W22, W26 |
| Rust (`cargo test --locked`) | 20 | 7 | 13: R2, R3, R5, R7, R8, R11-R16, R18, R19 |
| Rust survivors, plus WASM rebuild and web engine tests | 12 | 1 (R5) | 11 |

The full list, with each mutation and its file, is printed by `python3 review/future-maintainer/mutate.py list`.

## 5. What held up
- **`dist/snotel-data.skill` matches its source** byte for byte (checked by unzipping). `test_cli.py:83-91` enforces both the file set and the bytes.
- **wasm-bindgen CLI and crate stay in step.** `deploy.yml` reads the CLI version from `Cargo.lock` (0.2.130 here). A local mismatch fails loudly in `build-wasm.sh`.
- **Every pinned action SHA matches its commented tag** (10 checked with `git ls-remote`). `test_workflow.py` enforces 40-character pins, per-job permissions, cache ordering, and the forecast step's backstop.
- **The web fixtures currently equal real engine output:** `SNOW_WRITE_FIXTURES=1` gave no diff. M-2 is about this not being enforced.
- **Clock independence.**
  - The web suite passes with the wall clock shifted by -2, 0 and +365 days (`shift-clock.cjs` preload; the shift reaching workers was confirmed).
  - The Python and Rust tests pass time in explicitly (no `datetime.now` or `SystemTime::now` in the tests).
- **Network independence.**
  - With no network (`unshare -n`), Rust and web pass.
  - Python's 2 errors come from the test's local TrickleServer being unreachable (loopback is down in the new namespace), not from real upstreams.
- **Speed and flakiness:**
  - The slowest Python tests take about 1 s each, by design (deadline tests with a 1.5 s margin).
  - The whole suite runs in about 30 s across the three languages.
- **Duplicated rules that are well pinned.** Mutants on the following were killed:
  - the stale threshold in both copies (P1, W3);
  - the 72-hour "65 of 72" rule, Python/Rust and TypeScript (W5, `contract_maintainer.rs`);
  - the 72-hour window start (W21, W25);
  - reason clipping (W6, W24, P19);
  - NRCS batch size and concurrency, debounce, and cooldowns (W12, W13, W17-W19, W8, W9);
  - the Open-Meteo budget, ledger, weight and history retries (P15, P17, P18, P25);
  - the 0-station build (P7);
  - last-good age (P5);
  - the body-read deadline (P20, caught by all 3 deadline tests);
  - the coordinate tolerance (P4);
  - the hourly precipitation and wind bounds (R9, R10);
  - the day-coverage rule (R17);
  - the gauge-jump guard (R1);
  - JSON nesting depth (R20).
- **Daily caps vs the cron schedule:** `test_review_docs.py:124-128` checks `COLD_RUN_CALLS_CAP * RUNS_PER_DAY < 10_000`, and `test_workflow.py:24-27` pins the `*/3` cron.

## 6. Repro files (copied to `adversarial/loop2/repro/future-maintainer/`, repo-relative paths kept)
- `engine/tests/maintainer_loop2.rs`: M-1, fails.
- `pipeline/tests/test_maintainer_loop2.py`: M-6 and M-7, 3 failures.
- `web/src/maintainer.loop2.test.ts`: M-3, 2 failures. Passes `npx tsc -b`.
- `review/future-maintainer/mutate.py`: the mutation runner. Run `py|web|rs|wasm [IDs]`; it always restores the files and checks `git diff`.
- `review/future-maintainer/drift.py`: the multi-file maintainer scenarios `gust`, `powder`, `states`, `rename_h0`, `rename_pct`, `rename_obs`, `rename_history` and `ninth_model`. It restores everything afterwards.
- `review/future-maintainer/equivalence.sh`: shows that a surviving engine mutant changes the published JSON.
- `review/future-maintainer/shift-clock.cjs`: wall-clock shift preload.

The scripts set `REVIEW_MUTATION_RUN=1`, so the three known-failing repro tests skip themselves during mutation runs.

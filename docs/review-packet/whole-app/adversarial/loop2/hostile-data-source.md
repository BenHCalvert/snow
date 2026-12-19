# Loop-2 adversarial review: hostile data source

- Reviewer: `hostile-data-source`. Worktree: `/workspace/snow/.claude/worktrees/agent-afbd19ab57ec236b3`, detached at `0e1bc12840eb35e659e291c4350315318ba74b0e` (checked with `git rev-parse HEAD`).
- Scope: make the site or the scheduled job do harm through its untrusted inputs: NRCS AWDB responses (pipeline and browser), Open-Meteo responses (pipeline and browser Refresh), URL parameters, the Actions forecast cache (last-good, history, call ledger), committed data files, and the CI supply chain.
- Live calls used: 1 NRCS hourly request (40 stations, 7 days), 0 Open-Meteo. GitHub `git ls-remote` was used for action pins.
- `git diff` in the worktree is empty. The only changes are 4 new untracked repro files (listed at the end). No product code was changed.

## 1. Attacks tried, ranked by likely impact

1. A malformed forecast record (from the last-good cache or a schema change) taking down the whole page, not just the forecast.
2. Hostile Open-Meteo headers or bodies aborting the whole forecast build, not just one station or batch (Retry-After, per-location error objects, coordinates).
3. A poisoned verification history persisting in the cache for the rest of the day and blocking fallbacks.
4. Hostile or faulty NRCS values shown as truth: negative live readings, future-dated readings, overflow in % of median.
5. NRCS metadata that passes validation but still crashes the snapshot, failing the deploy.
6. Workflow-command injection through upstream text in the Actions log.
7. XSS through station names, error text, URL parameters, or MapLibre properties.
8. Huge, deep, or non-finite JSON from either upstream: allocation, panic, or strict-JSON breakage.
9. CI supply chain: action pins, permissions, cache scope, expression injection.

## 2. Confirmed findings (each has a failing test or script)

### H2-1 (Medium). One malformed site record in `forecast.json` blanks the entire app
- **Repro:** `web/hostile.loop2.e2e.cjs` (Playwright against `vite preview`). It routes `data/forecast.json` to `{"status":"stale",…,"sites":{"490:ID:SNTL":{"f3":3,"h0":1797000000}}}`. The whole page is replaced by "Something went wrong showing snow data. Try refreshing the page." The control case (`status: unavailable`) renders normally. Unit repro: `web/src/hostile.loop2.test.ts` › "a site record without an hourly array doesn't throw" fails with `TypeError: Cannot read properties of null (reading '499333')`.
- **Code:** `web/src/forecast.ts:110` `const v = i >= 0 ? site.s[i] : undefined;` is called for every station on every render from `web/src/App.tsx:150` `fcst3: site ? next72(site, fcHour * 3_600_000) : null`. Nothing checks the records in `forecast.sites`: `App.tsx:80` checks only that `status` is a string, and `usable()` checks only that `sites != null`. The only boundary is the top-level one in `main.tsx:9`.
- **How bad input gets in:** `build_forecast.py` `publish_last_good` (lines 159-176) republishes the cached `last-good/forecast.json` after checking only `built`. An older-schema last-good file, or a corrupted or poisoned cache entry, ships as-is and can take the site down for up to 24 h (the stale window).
- **Spec:** T12 ("SF4-SF6 fail: feature hidden with a message"), F31, T13. Commit 1ec2838 added record checks for stations and hubs, but not for forecast site records.

### H2-2 (Medium). Negative live NRCS depth or SWE is shown and ranked, undoing the pipeline's guard
- **Repro:** `web/src/hostile.loop2.test.ts`, 2 failing tests:
  - Hourly SNWD of -2 makes the station's depth -2 (the snapshot had 40). SWE of -1 gives a negative % of normal.
  - 24 h of -40" (sensor fault), then 40", publishes **dDepth24 = +80"**. That puts the station first in "New snow (24 hr)".
  - The e2e script also shows `-12"` in the rendered list when the live response carries `-12`.
- **Code:** `web/src/live.ts:65` `pts.filter((p) => typeof p.value === "number")` has no sign check. Then `live.ts:103` `depth: l.depth ?? s.depth` overrides the snapshot. The pipeline drops these values (`build_data.py` `NON_NEGATIVE`), but the browser overlay brings them back.
- **Spec:** loop-1 ruling M7, "Same idea for NRCS (negative depth/SWE treated as missing)". Also T6 and T8.
- **Likelihood:** my one live sample (40 stations, 13,111 hourly values, Dec 12-19) had no negatives, so this is fault-driven, not routine.

### H2-3 (Medium-Low). A hostile `Retry-After` aborts the whole forecast step
- **Repro:** `pipeline/tests/test_hostile_loop2.py` › `RetryAfter`.
  - A 429 with `Retry-After: -1` or `nan` raises `ValueError: sleep length must be non-negative` or `Invalid value NaN` out of `fetch_batched`. That is not an `OpenMeteoError`, so the batch is not just marked failed.
  - End to end: forecasts arrive fine, the history endpoint answers 429 with `Retry-After: -1`, and `main()` falls back to **`unavailable`** ("forecast step error: ValueError") instead of building `ok` with prior weights.
- **Code:**
  - `openmeteo.py:124` `return float(e.headers.get("Retry-After"))` accepts negative and NaN values.
  - `openmeteo.py:151` `wait = _retry_after(e) or 60`: -1 and NaN are truthy.
  - `openmeteo.py:158-159` then call `budget.pause`, and `openmeteo.py:60` `(sleep or self.sleep)(seconds)` raises.
- **Spec:** F9 (back off and retry), F11 (history down, so priors are used and the forecast is still built), F12 (malformed input fails that request cleanly). The deploy itself still succeeds because `main()` catches the error.

### H2-4 (Medium-Low). A per-location error object in a 200 history answer is cached as the station's history for the day
- **Repro:** `pipeline/tests/test_hostile_loop2.py` › `HistoryErrorObjects`. Yesterday's good history is in the cache. History returns `{"error": true, "reason": "temporary"}` for the station. Two runs on the same UTC day:
  - (a) The engine gets the error object, not yesterday's history.
  - (b) The station is fetched once, not `HISTORY_TRIES_PER_DAY` (2) times.
  - The second test shows that `fetch_batched` returns such objects in `out`, which is the dict `build()` caches.
- **Code:**
  - `openmeteo.py:191-192` puts `{"error": True, …}` into `out`.
  - `build_forecast.py:261` `history.update(scrub(got))` and `:263` `save_history_cache(cache, day, history)` save it.
  - `:253` (`missing`) and `:266` (`still`) then treat the station as having history. As a result the retry and the yesterday fallback are both skipped. The engine grades the station on priors only ("history unusable") for the rest of the day, and the next day can inherit the same entry as "yesterday".
- **Spec:** F11 (partial Previous Runs failure: use yesterday's cached history), T13.

### H2-5 (Low). NRCS metadata or values that pass validation still crash `build_data.py`, failing the deploy
- **Repro:** `pipeline/tests/test_hostile_loop2.py` › `NrcsMetadata`.
  - **Overlong triplet:** `"1"*300 + ":ID:SNTL"` passes `TRIPLET = re.compile(r"\d+:[A-Z]{2}:SNTL")` (`metrics.py:5`, no length bound; `\d` also matches non-ASCII digits). It then raises `OSError: File name too long` at `build_data.py:139` `(series_dir / f"{num}_{st}.json").write_text(...)`, so the whole snapshot is lost.
  - **Subnormal median:** a SWE median of `1e-307` passes `median <= 0`. `metrics.py:63` `return round(100 * value / median)` then raises `OverflowError: cannot convert float infinity to integer`, so the whole snapshot is lost. Smaller medians (for example 1e-5) publish values like 1,200,000 %.
- **Spec:** T5 ("Skip the station and log it"), T6 ("Treat bad values as missing"). The engine's own `valid_triplet` limits the id to 1-10 ASCII digits; the pipeline does not. Failing closed keeps the previous site live (F1/F4), but one record blocks every refresh.

### H2-6 (Low). A future-dated NRCS reading is published as current and blocks live readings for that station
- **Repro:**
  - `pipeline/tests/test_hostile_loop2.py` › `test_future_dated_reading_is_not_published_as_current`: SNWD `{"2026-12-18": 40, "2099-01-01": 500}` publishes `depth 500, asof 2099-01-01, stale false`.
  - `web/src/hostile.loop2.test.ts` › "a far-future asof…": `applyLive` keeps the 500" snapshot value over today's live 55".
- **Code:**
  - `build_data.py:116` `asof = max(filter(None, [swe_dt, dep_dt]), default=None)`. There is no check against the requested window or today.
  - `metrics.py:67` gives a negative age, so the reading is never stale.
  - `web/src/live.ts:92` `if (!l || !day || (s.asof != null && day < s.asof)) return s;` then rejects every live reading.
- **Spec:** T6 (bad values treated as missing), F28 (keep the snapshot only when the live reading is older), C37 (stale fading).

### H2-7 (Low). The browser Refresh path skips the L5 coordinate check
- **Repro:** `web/src/hostile.loop2.engine.node.test.ts` (built WASM). A response for Miami (25.77, -80.19) is accepted as Galena Summit's latest run.
- **Code:**
  - `web/src/components/ForecastPanel.tsx:126` `eng.fromOpenMeteo(raw, detail.ctx.offset)` passes no station coordinates.
  - `wasm.rs` `from_open_meteo` never reads `latitude`/`longitude`, and nothing in `web/src` compares them.
  - The pipeline does check them (`openmeteo.same_place`).
- **Spec:** ruling L5. T10 ("As T9").

## 3. Suspicions (not proven to cause harm)

- **S-1 Workflow-command injection through `\r`.**
  - `guards.no_workflow_commands` (`guards.py:55`) splits only on `"\n"`.
  - `build_data.py` has no handler around NRCS errors, so an `HTTPError` traceback prints the server's raw reason phrase.
  - Repro (`WorkflowLog` test, passes): a local server answering `500 Oops\r::warning title=NRCS::injected annotation` gets that `\r::warning…` verbatim into `str(e)`, and `no_workflow_commands` leaves it alone.
  - Not verified: that the GitHub runner treats a bare `\r` as a line break and runs the command. Available commands would be annotations, `add-mask`, and `stop-commands`. No secrets or outputs are used after this step.
  - Every other upstream text I traced is passed through `clean_text` or Debug-escaped by serde.
- **S-2 No size cap on upstream bodies.** `guards.read_body` limits time (120 s per try), not bytes. A fast hostile server could stream gigabytes into memory. NRCS station `name` also has no length bound, so it reaches `stations.json` (P2 budget) and the engine input as-is.
- **S-3 Stale-schema last-good** (the realistic path to H2-1). `publish_last_good` copies `last-good/forecast/*` without checking the schema. A deploy that changes the detail schema (as 262abaa did with per-day `w`), followed by an Open-Meteo outage within 24 h, publishes old-schema files to new front-end code. For per-day `w`, the panel would say "not used" for every model.
- **S-4** `same_place` accepts a non-error response that has no coordinates at all (`openmeteo.py` `same_place`, "can't be checked and passes").

## 4. What held up

- **XSS:** every upstream string (station names, Open-Meteo `reason`, `staleReason`, `failed`) is rendered as React text. There is no `innerHTML`/`dangerouslySetInnerHTML`. MapLibre gets only `t`/`color`/`stale`/`sel` properties, with no HTML popups. The NRCS link is `https://…?sitenum=` plus a pipeline-validated id.
- **URL parameters:** `from` is looked up with `find`, `metric` with `hasOwnProperty` (so `__proto__` and `constructor` are rejected), `hours` goes through `parseHours` (NaN, ±Infinity, hex, and huge values are clamped), and `site` is a lookup only. The URL is rewritten to the state actually shown.
- **Prototype keys in NRCS live responses:** `stationTriplet: "__proto__"` only sets the prototype of a local object, and the spread merge in `App.tsx` ignores it.
- **Malformed NRCS live bodies** (`[null]`, wrong types) count as failed batches. Stamps that don't parse or are far in the future are excluded from "newest".
- **Engine:**
  - Non-finite and too-deep JSON are neutralized (`input.rs`).
  - Time axes must be strictly increasing, on whole hours, and bounded (`MAX_FORECAST_HOURS`, `history_hours`), so there is no huge allocation.
  - Per-station `catch_unwind`. Physical-impossibility bounds on Open-Meteo values and NRCS temperatures. Daily precipitation over 6" is dropped. `total_cmp` in every sort.
  - Detail file names come only from ASCII letters and digits.
  - All 128 engine tests pass.
- **WASM:** a bad UTC offset or time axis returns an error string, not a trap, and the panel falls back to the published forecast.
- **Pipeline:**
  - Non-finite or over-2^53 numbers become `null`, and the JSON written is strict.
  - Upstream error text is cleaned and cut to 200 characters.
  - Per-try and step deadlines apply. Engine timeout, crash, or 0 stations falls back to last-good or unavailable. A last-good dated in the future is rejected.
  - An unreadable ledger triggers the cold-run cap. The daily cap is enforced.
  - The Open-Meteo location count must match the request. The `daily`/`hourly` limit stops the run.
- **Committed data:** `hubs.json` and drive times are validated on the client (`validHubs`), and `within` requires `typeof number`.
- **CI supply chain:**
  - All 9 third-party actions are pinned to SHAs, and `git ls-remote` confirms each is an official ref of the named repo, not a fork commit: checkout v4.4.0, setup-python v5.6.0, setup-node v4.4.0, rust-toolchain `stable`, rust-cache v2.9.3, install-action v2.91.4, cache v4.3.0, upload-pages-artifact v3.0.1, deploy-pages v4.0.5.
  - Workflow and build-job permissions are `contents: read`. `pages: write` and `id-token: write` are on `deploy` only. `persist-credentials: false`.
  - No `${{ github.event.* }}` appears in any `run:` step. There is no PR trigger, so cache entries come only from default-branch runs.
  - Lockfiles are enforced (`npm ci`, `--locked`).
  - Residual, accepted risks: the Rust toolchain is `stable` (unpinned), and `wasm-bindgen` is pinned through the `Cargo.lock` grep.
- **Full suites at this SHA** (with the WASM and release engine built): pipeline 118 tests, of which only my 8 fail; web 151 tests, of which only my 5 fail; cargo all pass.

## 5. Repro files (untracked, copied to `adversarial/loop2/repro/hostile-data-source/`)

- `pipeline/tests/test_hostile_loop2.py`: `python3 -m unittest pipeline.tests.test_hostile_loop2 -v` (H2-3, H2-4, H2-5, H2-6, S-1).
- `web/src/hostile.loop2.test.ts`: `cd web && npx vitest run src/hostile.loop2.test.ts` (H2-1, H2-2, H2-6).
- `web/src/hostile.loop2.engine.node.test.ts`: needs `sh engine/build-wasm.sh` first (H2-7).
- `web/hostile.loop2.e2e.cjs`: `cd web && npx vite build && (npx vite preview --port 4173 &) && NODE_PATH=/opt/node-tools/node_modules node hostile.loop2.e2e.cjs` (H2-1 and H2-2 in a real browser).
- `npx tsc -b` passes with these files present.

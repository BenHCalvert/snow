# Adversarial review: hostile data source

- Reviewer perspective: hostile data source. Untrusted inputs covered: NRCS AWDB responses (pipeline and browser), Open-Meteo responses (pipeline and browser), URL query parameters, the forecast cache, committed data files, and the CI supply chain.
- Code: commit `46ea64769de440d5acfa8d96f2eb5a0cffb4925b` (checked with `git rev-parse HEAD`). Worktree: `/workspace/snow/.claude/worktrees/agent-a13cbb63e49caa047`.
- Spec: `docs/review-packet/whole-app/specs.md`, including the interim rulings and the loop-1 orchestrator rulings.
- Live calls: **0** to NRCS or Open-Meteo. Every upstream was stubbed or served from 127.0.0.1. Three browser page loads against a local `vite preview` did fetch the third-party basemap style, tiles and terrain tiles (OpenFreeMap, AWS S3). They never reached the NRCS or Open-Meteo APIs.
- Repro files: `docs/review-packet/whole-app/adversarial/repro/hostile-data-source/`, at the same repo-relative paths. Every test asserts what the spec requires, so **a failing test is a confirmed finding**. All of them fail at this SHA. They are untracked in the worktree and not committed. Do not add them to CI until the bugs are fixed, or they will block the deploy.
  - `engine/tests/hostile_input.rs`: 8 tests, all fail (`cargo test --locked --test hostile_input`)
  - `pipeline/tests/test_hostile.py`: 13 tests, all fail (`python3 -m unittest pipeline.tests.test_hostile`; needs `cargo build --release` in `engine/`)
  - `web/src/hostile.test.ts`: 6 tests, all fail (`npx vitest run src/hostile.test.ts`)
  - `web/src/hostile.engine.node.test.ts`: 3 tests, all fail. They need the WASM built (`sh engine/build-wasm.sh` with wasm-bindgen-cli 0.2.130).
  - `probes/`: engine time-axis amplification probe (`engine_span_gen.py`, `engine_span_run.py`) and the site-data generator used for the browser checks (`make_site_data.py`).
- The existing suites still pass. `python3 -m unittest discover -s pipeline/tests` reports exactly my 13 failures, and `npx tsc -b` and `cargo fmt` are clean.

---

## 1. Attacks tried, ranked by likely impact

1. Hostile NRCS station metadata in the pipeline: a path-traversal triplet, out-of-range coordinates, non-finite numbers. Possible harm: every visitor gets a broken site after a deploy that "succeeded".
2. Out-of-range JSON numbers (`1e999`, NaN) from NRCS or Open-Meteo going through Python's `json` (accepts them) into strict JSON consumers (browser `JSON.parse`, `serde_json`).
3. A slow upstream that trickles bytes, against per-read socket timeouts. Possible harm: the job hits its 45-minute kill, the deploy fails and no cache is saved.
4. One hostile Open-Meteo location in a batch (bad time axis, deep nesting, non-finite number) taking down the whole engine build (T18/F40).
5. Poisoning the persisted cache (verification history, last-good) so a bad state outlives the run that caused it.
6. Allocation and size amplification from the time axis (`hourly.rs:135`), in the CLI and in the browser WASM.
7. Upstream error text (`reason`) flowing unbounded into published JSON, the UI and the Actions log (including workflow-command injection).
8. Malformed or adversarial NRCS hourly bodies in the browser (header stuck in loading; one bad timestamp disabling a metric everywhere).
9. Plausible-looking but wrong numbers published as truth (forecast magnitudes, negative depth, tiny medians, swapped Open-Meteo locations).
10. XSS and URL construction from data: MapLibre, React sinks, links, fetch paths.
11. URL parameters (`from`, `hours`, `metric`, `site`).
12. CI supply chain: action pinning, permissions, what a compromised action or dependency can reach.
13. The `snotel.py` CLI: CSV formula injection.

---

## 2. Confirmed findings (each has a reproduction)

### H1 (high): an NRCS triplet with `../` overwrites the committed drive-time table, so every hub publishes 0 stations

- **Repro:** `pipeline/tests/test_hostile.py::BuildDataHostile::test_triplet_cannot_write_outside_series` (fails). A stubbed `stations()` returns one extra record with `stationTriplet = "../../../../pipeline/data/drive:times:SNTL"`. `build_data.py` writes that station's series JSON over `pipeline/data/drive_times.json`, and only reads the drive-time table after the loop. The published `hubs.json` then has **18 hubs with 0 drive-time entries in total** (checked by running the test body). The deploy succeeds, and the page shows "0 SNOTEL sites within 4 hr of Boise" for every hub.
- **Code:**
  - `pipeline/build_data.py:74` `(out_dir / "series" / f"{t.split(':')[0]}_{t.split(':')[1]}.json").write_text(`
  - `pipeline/build_data.py:79` `drive = json.loads((ROOT / "data" / "drive_times.json").read_text())` (read after the writes)
  - Engine twin: `engine/src/publish.rs:337` `format!("{}_{}.json", parts.next().unwrap_or(""), parts.next().unwrap_or(""))`, used at `engine/src/main.rs:37` `fs::write(dir.join(detail_file(&d.t)), json)`. Repro: `engine/tests/hostile_input.rs::detail_file_names_stay_inside_the_forecast_dir` (fails: `../../../pipeline/data/drive:times:SNTL -> ../../../pipeline/data/drive_times.json`).
- **General primitive:** the attacker can write any `<a>_<b>.json` file in any existing directory the runner can write. The content is that station's series or detail JSON. Nothing validates the triplet.
- **Violates:** T5 ("Triplet matches `^\d+:[A-Z]{2}:SNTL$` ... triplet only used in file names after validation"), R7, W2 (triplet validation MISSING), F4 ("never publish garbage").

### H2 (high): one out-of-range number from NRCS makes `stations.json` invalid JSON, so the whole site shows "Couldn't load snow data"

- **Repro:**
  - `test_hostile.py::BuildDataHostile::test_one_out_of_range_number_keeps_every_output_valid_json` (fails: `stations.json is not valid JSON for the browser (not valid JSON: Infinity)`).
  - Browser check: data built with `probes/make_site_data.py dist/data inf`, served with `vite preview` and opened in Chromium. The page renders only `Couldn't load snow data. Try refreshing in a minute.`
- **Mechanism:** `1e999` is valid JSON. Python's `json.load` (`snotel_api.py:19` `return json.load(r)`) reads it as `inf`, as it also does a bare `NaN`. `json.dumps` writes these back as the bare tokens `Infinity`/`NaN`, which the browser's `JSON.parse` rejects. `App.tsx:36` then sets the error screen for the whole app.
- **Code:** `pipeline/build_data.py:77` `(out_dir / "stations.json").write_text(json.dumps(records, separators=(",", ":")))` (`allow_nan` defaults to True). There is no gate between the pipeline and the deploy (`deploy.yml:71-91`).
- **Violates:** T6 ("Treat bad values as missing"), F4 ("never publish garbage"), W1 (data sanity gate MISSING), T12/F30. The deploy itself succeeds, so the previous good site is replaced.

### H3 (high): one NRCS station with an out-of-range latitude blanks the whole page

- **Repro:**
  - `test_hostile.py::BuildDataHostile::test_station_metadata_and_values_are_validated` (fails: `lat 91.0 published`).
  - `web/src/hostile.test.ts` "an out-of-range latitude ... would throw" (fails: `Invalid LngLat latitude value: must be between -90 and 90`).
  - End-to-end: data from `probes/make_site_data.py web/public/data lat91` (one Boise-reachable station at lat 91), `npm run build`, `vite preview`, Chromium with WebGL. Opening `/?from=boise&hours=4&metric=depth` gives an empty `#root` (`innerHTML.length === 0`) and the console shows `Error: Invalid LngLat latitude value`.
- **Code:**
  - `pipeline/build_data.py:59` `"lat": round(s["latitude"], 5), "lon": round(s["longitude"], 5),` (no range check)
  - `web/src/components/SnowMap.tsx:129` `sites.forEach((s) => b.extend([s.lon, s.lat]));` throws inside a `useEffect`.
  - `web/src/main.tsx` renders `<App />` with no error boundary, so React unmounts the whole tree.
- **Violates:** T5 ("lat/lon finite and inside the western US ... Skip the station and log it"). The same chain applies to NaN coordinates (`Invalid LngLat object: (NaN, NaN)`).

### H4 (high): a slow upstream is never timed out, so the forecast step can run the job into its 45-minute kill and fail the deploy

- **Repro:** `test_hostile.py::SlowUpstream` (2 tests, both fail). A local server sends a 64-byte valid JSON body one byte every 0.25 s. With `timeout=1, tries=1`, `openmeteo.get` takes **15.5 s** and `snotel_api.get_json` takes **15.6 s**. The timeout applies per socket read, so a server that sends one byte every 119 s keeps a production request (`timeout=120`, `tries=4`) alive indefinitely.
- **Code:**
  - `pipeline/openmeteo.py:105-106` `with opener(urllib.request.Request(full, headers=UA), timeout=timeout) as r:` / `body = json.load(r)`
  - `pipeline/snotel_api.py:18-19` (same pattern)
  - Used by `build_forecast.py` (Open-Meteo batches, and `fetch_obs` for NRCS observations).
- **Impact:** the "Build forecast (never fails the deploy)" step hangs until `timeout-minutes: 45` (`deploy.yml:22`). The job fails, nothing is deployed, and the Actions cache is not saved, so the next run refetches about 1,850 history calls (F16).
- **Violates:**
  - F7 and C30 ("deploy continues").
  - Interim ruling Q6 ("no forecast failure may fail the deploy").
  - The loop-1 ruling ("needs the forecast step to finish inside the job timeout ... a forecast-step deadline that falls back to last-good is in scope").
  - F2 for `build_data.py` ("never hit the 45-min kill").

### M1 (medium): one hostile station in an Open-Meteo batch aborts the engine build for every station

- **Repro:** all of the following fail.
  - `engine/tests/hostile_input.rs`:
    - `one_hostile_station_does_not_abort_the_build`: `capacity overflow` panic from a 2-entry out-of-order time axis.
    - `cli_survives_one_hostile_station`: CLI exits 101.
    - `cli_survives_a_non_finite_number_in_one_station`: `expected value at line 1 column 497272`, from the `Infinity` token Python writes for an upstream `1e999`.
    - `cli_survives_deep_nesting_in_one_station`: `recursion limit exceeded`, from a 200-deep array that is valid JSON and that Python reads without error.
  - Through the pipeline: `test_hostile.py::BuildForecastHostile::test_one_stations_out_of_range_number_does_not_sink_every_station` returns `'unavailable' != 'ok'`. One `1e999` in Bogus Basin's forecast loses Galena's forecast too.
- **Code:**
  - `engine/src/hourly.rs:135` `let n = ((times.last().unwrap() - t0) / HOUR + 1) as usize;` (a negative span wraps to `usize::MAX`), then `hourly.rs:141` `let mut out = vec![None; n];`
  - `pipeline/build_forecast.py:213` `inp.write_text(json.dumps({...` (writes `Infinity`)
  - `engine/src/main.rs:31` `let parsed: BuildInput = serde_json::from_str(&raw)...` (one parse for all stations)
- **Effect:** every forecast falls back to last-good (`stale`). If the upstream keeps doing this for more than 24 h, the forecast becomes `unavailable`. The deploy itself continues.
- **Violates:** T18 ("nothing in one station's data can abort the whole build"), F40 ("Only that station fails"), F12 ("Station fails cleanly; no crash").

### M2 (medium): poisoned verification history persists for the rest of the UTC day

- **Repro:** `test_hostile.py::BuildForecastHostile::test_poisoned_history_does_not_persist_across_runs` fails with `('unavailable', 'unavailable') != ('unavailable', 'ok')` and "history fetched 1x". The first run gets one station's history with a non-finite value. A run 3 h later gets clean upstream data but never refetches, and fails the same way.
- **Code:** `pipeline/build_forecast.py:194` `save_history_cache(cache, day, history)` runs before the engine has accepted the data. After that, `load_history_cache` serves it as a hit for every station (`:184-185`).
- **Effect:** up to 8 consecutive runs (until UTC midnight) publish `stale` or `unavailable`. The same applies to any history payload that makes the engine exit non-zero, such as the M1 time-axis panic (`history_from_open_meteo` shares `parse_open_meteo`).
- **Violates:** T13/F17 (a bad cache entry must be ignored and refetched). DECISIONS #101 calls the cache "a rate-limit memo, not state", but this entry acts as state.

### M3 (medium): time-axis amplification, where 2 timestamps become millions of hourly slots (CLI and browser)

- **Repro:**
  - `engine/tests/hostile_input.rs::time_axis_allocation_is_bounded` fails: two stamps 100 years apart give `876601 hourly slots per variable`.
  - `web/src/hostile.engine.node.test.ts` "does not grow a hostile two-stamp response" fails: 200 years gives `len 1753177`, 260-380 ms in WASM for 2 variables. The same file's "rejects an out-of-order time axis" fails because the engine throws `RuntimeError: unreachable` (a WASM trap, not an error string).
  - Probe (`probes/engine_span_*.py`, release CLI, one station, 8 models x 5 variables, 2 timestamps, about 2 KB of input):

| span | engine time | max RSS | `forecast/1_ID.json` | `forecast.json` | status |
|---|---|---|---|---|---|
| 1 y | 0.1 s | 13 MB | 1.8 MB | 45 KB | ok |
| 10 y | 0.4 s | 110 MB | 18 MB | 439 KB | ok |
| 50 y | 2.1 s | 538 MB | 90 MB | 2.2 MB | ok |

- **Code:** `engine/src/hourly.rs:135` and `:141`, quoted in M1.
- **Effect:**
  - The output is published as `ok` and promoted to last-good.
  - A visitor who opens the station downloads and parses a 90 MB detail JSON, which is 132 KB gzipped (mostly nulls).
  - Memory grows linearly, and with several hostile stations the engine is OOM-killed. That kill path falls back to last-good, so the deploy survives.
- **Violates:** T9/T10 bound ("Time axis length <= forecast 9 days x 24 h ... plus slack"), F12 ("no huge allocation"), P7 (SF6 <= 60 KB gzip; this one is 132 KB gzip and 90 MB raw).

### M4 (medium): upstream error text is published unbounded into `forecast.json`, which every page view loads

- **Repro:** `test_hostile.py::BuildForecastHostile::test_upstream_error_text_is_bounded_in_the_published_index` fails: "forecast.json is 1,002,000 bytes (640,584 gzip) from one station's error text", with status `ok`.
- **Mechanism:** a 400 response is not retried (`openmeteo.py:111`). `_read_error` reads the whole body (`openmeteo.py:92` `return json.loads(e.read().decode()).get("reason", "")`). `openmeteo.py:136` `failed[s["t"]] = str(e)` copies the reason to **every station in the 20-location batch**. `build_forecast.py:208` passes it to the engine, which copies it verbatim into `index.failed` (`hourly.rs:123` `format!("Open-Meteo error: {}", ...)`). So a 1 MB reason becomes about 20 MB of `forecast.json`, which `App.tsx:38` fetches on every page load.
- **Violates:** T11 ("<= 200 characters shown"), P4 (`forecast.json` <= 150 KB gzip). The browser path has the same gap: `hostile.test.ts` "bounds the reason shown to the user" fails with a 600,000-character message (`forecast.ts:146` `reason = (JSON.parse(text) as { reason?: string }).reason ?? reason;`, shown by `ForecastPanel.tsx:188`).

### M5 (medium): a malformed NRCS hourly body leaves the header stuck on "Getting live readings…" with Refresh disabled

- **Repro:** `web/src/hostile.test.ts` "never rejects on a malformed body" fails for 3 cases: `[null]`, an element without `stationElement`, and a value without `date`. In each case `fetchLive` rejects with a TypeError.
- **Code:**
  - `web/src/live.ts:135` `const el = (st: ApiStation, code: string) => st.data?.find((d) => d.stationElement.elementCode === code)?.values ?? [];`
  - `live.ts:136-138` run outside the `try` that starts at `:121`.
  - `App.tsx:63` `const { data, failed: bad } = await fetchLive(triplets);` has no try/finally, so `setPending((n) => n - 1)` never runs.
- **Violates:** F26 ("Treated as failed batch; never stuck loading"), T8, and the contract at `live.ts:110` ("Never rejects"). This confirms inventory N2.

### M6 (medium): physically impossible NRCS values are published as truth

- **Repro:** `test_hostile.py::BuildDataHostile::test_station_metadata_and_values_are_validated` fails with `['lat 91.0 published', 'depth -40.0 published', 'pctMed 1000000 published']`. A 0.001" median turns 10" of SWE into 1,000,000% of normal, which ranks first under "% of normal".
- **Code:** `pipeline/metrics.py:36` `if value is None or median is None or median <= 0:` (rejects only medians <= 0); `pipeline/build_data.py:60-62` copy depth and SWE without bounds.
- **Violates:** T6 ("Physically plausible (e.g. depth and SWE >= 0 ...) ... Treat bad values as missing").

### M7 (medium, spec gap): an implausible but finite forecast is published as `ok` and becomes the 24-hour last-good

- **Repro:** `engine/tests/hostile_input.rs::implausible_precipitation_is_published_as_truth` fails: `published 72-hour snow forecast 7517.9 inches with status ok`. Every model reports 40" of water per hour at one station.
- **Code:** `engine/src/hourly.rs:145` `*slot = x.as_f64().filter(|x| x.is_finite());` accepts any finite number. `build_forecast.py:223` `save_last_good(cache, out_dir)` then promotes the result.
- **Spec:** T9 asks only for "finite numbers", so this is not a violation of the letter. It is the "wrong numbers shown as truth" and "poisoned last-good that persists" harm, and T6 already sets the plausibility principle for NRCS. **Question for the user:** should T9/T10 gain magnitude bounds, for example hourly precipitation <= 6" (the same limit as `obs.rs:10` `MAX_DAILY_PRECIP`)?

### M8 (medium): CI supply chain does not meet T17 / the Q16 ruling

- **Repro:** the workflow file itself.
  - `.github/workflows/deploy.yml:10-13` `permissions:` / `contents: read` / `pages: write` / `id-token: write` sit at workflow level, so they also apply to `build`.
  - The `build` job runs `npm ci` lifecycle scripts, cargo build scripts of every crate, 6 third-party actions, and the pipeline code that parses hostile upstream data.
  - Actions are pinned by tag (`deploy.yml:24,26,30,40,49,76,89,101`). `dtolnay/rust-toolchain@stable` (`:36`) is a **mutable branch**.
- **Reach of a compromised build-job step:** it already controls `web/dist` and so the deployed site. In addition it holds:
  - the `pages: write` GITHUB_TOKEN, which `actions/checkout` persists into `.git/config` by default;
  - the ability to request an OIDC token (`id-token: write`);
  - write access to the `actions/cache` entries (forecast last-good) and the `Swatinem/rust-cache` entries (compiled dependencies) that later runs restore, so a one-time compromise can persist across runs (see S1 and S2).
- **Violates:** T17 ("third-party actions pinned to a full commit SHA"; "`pages: write` and `id-token: write` only on the `deploy` job"), adopted by interim ruling Q16.

### L1 (low): one station's far-future or unparseable timestamp blanks "New snow (24 hr)" for every station in the fetch

- **Repro:** `web/src/hostile.test.ts` "one bad timestamp does not blank ..." fails. A good station's 24-hour change is 9.6 when fetched alone and `null` when fetched with a station stamped `2099-01-01 00:00`. The same happens with `2026-13-45 99:00`: `Date.parse` returns NaN, and `Math.max(..., NaN)` poisons `newest`.
- **Code:** `web/src/live.ts:136` `const newest = raw.reduce((m, st) => Math.max(m, lastStamp(el(st, "SNWD"))), -Infinity);` and `live.ts:62` `const current = lastD != null && lastD >= newest - MAX_LAG_HOURS * HOUR;`.
- **Violates:** F27's intent (the lag guard should drop *the lagging* station's change, not everyone's) and T8 ("values have `date` + numeric `value`"; nothing checks that the date is valid or not in the future). Note: V8 parses the garbage string `"not a date"` as the year 2000, so only invalid calendar values or far-future stamps trigger this.

### L2 (low; needs a poisoned cache): last-good age check

- **Repro:**
  - `test_hostile.py::LastGoodCache::test_future_dated_last_good_is_not_republished_forever` fails: a last-good with `built: 2099-01-01T00:00Z` passes the 24-hour check on every run, and the UI says "Updated just now".
  - `test_unreadable_last_good_time_falls_back_instead_of_crashing` fails with `TypeError: can't subtract offset-naive and offset-aware datetimes`. A zoneless `built` raises outside the `try`, which fails the step and the deploy.
- **Code:** `pipeline/build_forecast.py:126` `built = datetime.fromisoformat(index["built"].replace("Z", "+00:00"))` sits inside the `try`; `:129` `if now - built > timedelta(hours=MAX_STALE_HOURS):` sits outside it, with no check for a future time.
- **Violates:** T13 ("last-good `built` <= 24 h old"; "Unreadable -> ... unavailable"), F39, Q6.

### L3 (low): WASM traps accumulate, and the in-browser engine eventually breaks for the session

- **Repro:** `web/src/hostile.engine.node.test.ts` "keeps re-blending after the engine has rejected hostile responses" fails: `after 1636 rejected responses: RuntimeError: memory access out of bounds`.
- **Mechanism:** each hostile response traps (`unreachable`) instead of returning an error, and every trap leaks the module's shadow stack. `engine.ts:35` `loading ??= (async () => {` reuses one instance for the whole page session. This needs many Refreshes against a hostile Open-Meteo, so it is low.
- **Violates:** F22 (re-blend failure must leave the published forecast and toggles working) and T10.

### L4 (low): upstream text can inject GitHub Actions workflow commands into the job log

- **Repro:** `test_hostile.py::ActionLogInjection::test_upstream_text_cannot_start_a_workflow_command` fails: an Open-Meteo 400 `reason` of `"bad\n::error title=Deploy blocked::Rotate your secrets"` produces the log line `::error title=Deploy blocked::Rotate your secrets`.
- **Code:** `pipeline/openmeteo.py:134` `log(f"open-meteo: batch {i // batch + 1} failed: {e}")`; the same text reaches the log again through engine stderr at `build_forecast.py:219` `log(res.stderr.strip())`.
- **Impact:** fake annotations in the run summary, and `::add-mask::` / `::stop-commands::` to hide later log output. No step `id` reads outputs, so `set-output` has no effect here.
- **Violates:** T11 ("Text only"); TB10/T17 (what an upstream can reach in CI).

### L5 (low, spec gap): Open-Meteo responses are mapped to stations by position only

- **Repro:** `test_hostile.py::OpenMeteoResponseOrder` fails: "Galena was given Bogus Basin's forecast" when the list comes back in a different order.
- **Code:** `pipeline/openmeteo.py:131-132` `for s, r in zip(chunk, res):` / `out[s["t"]] = r`. Each response echoes `latitude`/`longitude`, and that echo is never compared with the request.
- **Spec:** T9 asks only that the location count matches. This is wrong data shown as truth; whether to add the check is for the spec owner.

### L6 (low): URL `hours` and `from` are not validated

- **Repro (exact input, run in Chromium against `vite preview`):** `/?from=nowhere&hours=abc&metric=depth`. Result:
  - The URL is rewritten to `?from=nowhere&hours=NaN&metric=depth`.
  - The page shows "Max drive: NaN hr" and "0 SNOTEL sites within NaN hr of Boise, ID".
  - Refresh has `aria-disabled="true"`.
  - The `<select>` shows Boise while the URL keeps `nowhere`.
- **Code:** `web/src/App.tsx:22` `const [hours, setHours] = useState(Number(params.get("hours") ?? 4));` and `App.tsx:21` `useState(params.get("from") ?? "boise")`.
- **Violates:** T1 (URL rewritten to the hub actually shown), T2, and interim ruling Q11 (non-numeric values fall back to 4; numeric values clamp). This confirms inventory N11. Rendering is otherwise safe (text only).

### L7 (low): `snotel.py` writes NRCS text into CSV cells without a formula guard

- **Repro:** `test_hostile.py::SnotelCsv` fails: a `name` of `=HYPERLINK("http://example.invalid","x")` is written as is.
- **Code:** `.claude/skills/snotel-data/scripts/snotel.py:83` `w.writeheader(); w.writerows(rows)` (and `:86`).
- **Violates:** T19 ("CSV cells not starting with `=`, `+`, `-`, `@`").

---

## 3. Suspicions (no reproduction yet; not presented as bugs)

- **S1. Direct Pages deploy from the build job.** With the persisted `pages: write` token and `id-token: write`, a compromised `build` step could probably create a Pages deployment directly, without going through the `deploy` job or the `github-pages` environment. Not tested: I did not use GitHub.
- **S2. Cache persistence of a one-time compromise.**
  - `Swatinem/rust-cache` restores compiled dependency artifacts. A poisoned rlib could be linked into later CLI and WASM builds that ship to browsers.
  - `actions/cache` restores `last-good/`, which `publish_last_good` republishes verbatim.
  - `shutil.copytree` (`build_forecast.py:135`) follows symlinks, so a poisoned last-good containing a symlink would publish the target file from the runner.
  - None of this was exercised on GitHub.
- **S3. Mobile tab crash from a hostile Refresh.** A full 40-variable hostile response with a span of decades would allocate about 16 bytes x 40 x span-hours inside WASM (about 1.1 GB at 200 years) plus a JSON string of similar size. That would likely crash a mobile tab on Refresh. I measured only the 2-variable case (M3).
- **S4. Pages site-size limits.** Several hostile stations with long spans (M3) could make the Pages artifact exceed GitHub Pages size limits, which would fail the deploy. Not measured.
- **S5. Unbounded response size.** `json.load(r)` reads whole response bodies with no size cap (`openmeteo.py:106`, `snotel_api.py:19`), and so does `r.json()` in the browser. A huge body is an OOM risk. Not run.
- **S6. Quadratic CLI.** `snotel.py cmd_data` is O(dates x values) per element (`snotel.py:103-108`). A large hourly response, hostile or just a long range, could make the CLI effectively hang. Not timed.
- **S7. Q7 (UNDECIDED) interaction.** Per-location `{"error": true}` objects for all but one station yield an `ok` build with one station, and `save_last_good` promotes it over a good last-good. The loop-1 ruling covers only the 0-station case. This is inventory N6; I did not write a test because Q7 is undecided.

---

## 4. Tried and held

| Attack | Result |
|---|---|
| HTML/script in station `name` (`<img src=x onerror=...>`) | Held. Every sink is a React text node. `grep innerHTML\|dangerously\|setHTML\|Popup\|text-field\|eval(\|new Function` in `web/src` finds nothing. MapLibre gets only `t`, `color`, `stale`, `sel` as GeoJSON properties (`SnowMap.tsx:111`), with no popups or HTML markers. |
| Upstream text in the Open-Meteo error line | Held for XSS (React text, `ForecastPanel.tsx:188`); see M4 for length. |
| URLs built from data | Held. The NRCS station link has a fixed `https://wcc.sc.egov.usda.gov` host (`SiteDetail.tsx:98`), so a triplet cannot change scheme or host. Fetch paths are prefixed `./data/...` (same origin). Upstream queries use `URLSearchParams`/`urlencode`. |
| `metric=__proto__` / `constructor` | Held. `hasOwnProperty` allowlist (`App.tsx:11`). |
| `site=` hostile value | Held. Used only as a lookup key. |
| NRCS live `stationTriplet: "__proto__"` | Held. Spreading into state copies own properties only; no prototype pollution (checked in node). |
| NRCS live non-array body / 500k-element array | Held. `raw.push(...)` throws TypeError / RangeError inside the `try`, so the batch is marked failed. |
| Open-Meteo pipeline: wrong location count, per-location `error: true`, daily-limit message, non-JSON body, deep nesting at the Python level | Held at the client (batch or station fails; existing tests plus reading). See M1 for nesting at the engine. |
| Non-finite numbers inside the engine | Held. `is_finite` filter at parse (`hourly.rs:145`). Negative precipitation is clamped and negative wind dropped. serde_json writes non-finite floats as `null`, so the engine never emits invalid JSON. |
| Corrupt history gzip / unparseable last-good / last-good older than 24 h | Held: refetch / unavailable / unavailable (`build_forecast.py:80-82`, `:127-130`; existing tests). |
| Browser Open-Meteo non-OK with a non-JSON body | Held. Falls back to `HTTP <status>`. |
| NRCS failure in `build_data.py` (KeyError, bad date) | Held as fail-closed (F1/F4 allow it). The previous deploy stays. |
| Workflow script injection | Held. No `pull_request`/`pull_request_target` triggers. The only `${{ }}` expression feeds `with: tool:` from the committed `Cargo.lock`, never a shell. Lockfiles are enforced (`npm ci`, `--locked`). |
| Engine `models` subcommand / CLI arguments | Not attacker-reachable (constants and fixed arguments). |

Not covered: OSRM responses (manual, NM1; T15), third-party style attribution HTML (accepted by T16), and tests against real upstreams (none were needed).

---

## 5. Questions for the spec owner

1. **M7:** should T9/T10 add magnitude bounds for Open-Meteo values (for example hourly precipitation <= 6", |temperature| <= 150 °F), so that an implausible forecast fails that station instead of becoming the 24-hour last-good?
2. **L5:** should T9 require each response's echoed coordinates to match the requested station?

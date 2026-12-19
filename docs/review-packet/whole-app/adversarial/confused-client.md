# Adversarial review: confused client

- Reviewer perspective: a user or caller who gives wrong, partial, repeated, or out-of-order input, and who races actions.
- SHA: `46ea64769de440d5acfa8d96f2eb5a0cffb4925b` (worktree `/workspace/snow/.claude/worktrees/agent-a1e1ba805bfc11e0c`, `git rev-parse HEAD` confirmed).
- Spec: `docs/review-packet/whole-app/specs.md` (with the approved interim rulings) and `inventory.md`.
- Product code was not changed. Test and repro files were added (not committed). Copies are in `repro/confused-client/` under the same repo-relative paths.
- Live calls: 9 to NRCS (6 `snotel.py data`, 3 station lists). None to Open-Meteo. Every browser scenario ran against `vite preview` of a production build with every network route stubbed.

## Repro files

| File | What it is | How to run |
|---|---|---|
| `web/e2e/confused-client.cjs` | Playwright scenarios (17) against `vite preview`. Stubs NRCS, Open-Meteo, the same-origin data, and the engine. Uses a blank MapLibre style so markers render in headless Chromium (SwiftShader) and can be clicked by color. | `cd web && npx vite build && npx vite preview --port 4173 &`, then `FX=<fixtures> ENGINE=<wasm dir> NODE_PATH=/opt/node-tools/node_modules node web/e2e/confused-client.cjs [scenario...]` |
| `engine/tests/confused_client.rs` | CLI and WASM-function probes (14 tests). `dump_fixtures_for_browser_repro` writes the FX fixtures when `CC_DUMP=<dir>` is set. | `cd engine && cargo test --test confused_client` (2 FINDING tests fail) |
| `web/src/confused-client.test.ts` | Unit probes: `fetchLive`, `fetchOpenMeteo`, `next72`, `usable`, `wrap` (22 tests). | `cd web && npx vitest run src/confused-client.test.ts` (5 fail) |
| `web/src/confused-client.node.test.ts` | Probes of the real WASM build (5 tests). Skipped unless `web/public/engine/` is built. | `npm run build:engine && npx vitest run src/confused-client.node.test.ts` (1 fails) |
| `pipeline/tests/test_confused_client.py` | `snotel.py`, `build_data.py`, and `build_drive_times.py` argument probes, with no network (8 tests). | `python3 -m unittest pipeline.tests.test_confused_client` (4 fail) |

The existing suites still pass with these files added: web has 74 passing tests, and the only 6 failures are the new FINDING tests. `npx tsc -b` is clean. `cargo fmt` was run.

ENGINE was built with `wasm-bindgen-cli 0.2.130` (the version in `Cargo.lock`), installed into the scratchpad. With that build, the existing WASM parity test (`engine.node.test.ts`, C45) also passed.

## Scenarios tried, ranked by likely impact

1. Switch stations on the map while the first station's detail or season file is still loading.
2. Tap Refresh (or let the >6 h auto-refresh run) on station A, then open station B before Open-Meteo answers.
3. NRCS returns 200 with a malformed body.
4. Bad, partial, duplicate, and extreme URL params (`from`, `hours`, `metric`, `site`): 18 variants.
5. `forecast.json` missing, then open an Idaho station.
6. Open-Meteo hourly times out of order (CLI build and WASM `fromOpenMeteo`).
7. Refresh tapped while the forecast detail is still loading.
8. A `site` param that is out of range, then widen or shrink the slider.
9. Double-tap or quadruple-tap Refresh. Refresh followed by a hub change mid-flight.
10. Refresh three times while Open-Meteo is slow.
11. Turn models off until none are left, then "Use all models".
12. Engine (WASM) blocked. Detail file 404 followed by Refresh. NRCS down followed by Retry.
13. Failed Idaho station, uncovered Idaho station, and a Utah station.
14. Back/forward.
15. Engine CLI with empty, partial, out-of-order, and duplicate args. WASM exports with empty or partial JSON, every model disabled, and NaN or Infinity `now`.
16. `snotel.py` with bad arguments. `build_data.py --states` and `build_drive_times.py --only` with odd values.

---

## Confirmed findings

### CC-1 (High): Switching stations mid-load shows the first station's forecast and season chart under the second station's name

- **Repro:** `node web/e2e/confused-client.cjs switchSiteMidFetch`. The script opens `?from=boise&hours=8&site=490:ID:SNTL` with Galena's `forecast/490_ID.json` and `series/490_ID.json` delayed 4 s, then clicks Bogus Basin's marker on the map.
  - Before Galena's files arrive, the page is correct: header "Bogus Basin", Next 72 h `2.9"`, season y-axis `0"`–`16"`.
  - After Galena's files arrive, the header still says **"Bogus Basin"** and the URL still has `site=978:ID:SNTL`, but Next 72 h shows **`16"`** (Galena's value) and the season y-axis runs `0"`–`600"` (Galena's series). The wrong data stays until the panel is closed.
- **Cause:** neither fetch is cancelled or checked against the current site when it resolves. `SiteDetail` is not keyed by site (`App.tsx:166` "`<SiteDetail site={sel} forecast={forecast} refreshTick={refreshTick} onClose={() => setSelected(null)} />`"), so the same component instance keeps getting the late results.
  - `web/src/components/ForecastPanel.tsx:60-62` "`fetch(`./data/forecast/${fileFor(site.t)}`)`" … "`.then(setDetail)`"
  - `web/src/components/SiteDetail.tsx:29-31` "`fetch(`./data/series/${file}`)`" … "`.then(setSeries)`"
- **Path:** while a detail is open, the map markers stay clickable (`App.tsx:201` "`onSelect={setSelected}`"). On a slow phone network, tapping a second marker before the first loads is ordinary use.
- **Spec:** T4 ("paths come from the matched snapshot record"), S4, C38. Wrong data shown for the wrong station.

### CC-2 (High): A Refresh or auto-refresh for station A is re-blended into station B

- **Repro, manual Refresh:** `node web/e2e/confused-client.cjs switchSiteMidRefresh` (needs `ENGINE`). The script opens Galena, taps Refresh (Open-Meteo answers in 4 s with a distinctive run that has precipitation x10), then switches to Bogus Basin on the map.
  - Bogus Basin first shows `2.9"` with "Updated 30 min ago".
  - When Galena's run lands, Bogus Basin shows **`149"`** next 72 h and days `0" 42" 99" 8.6" 54"…`, labeled "Re-blended in your browser from the latest model run · just now".
- **Repro, auto-refresh:** `autoRefreshRace` produces the same result with no tap. The clock is set 6.5 h after the build, so both stations auto-refresh, and A's slower answer overwrites B's.
- **Cause:** the `refresh` closure captured site A and detail A. It sets `fresh` regardless of which site is now open, and `blend` then mixes A's hourly data with B's params and context.
  - `web/src/components/ForecastPanel.tsx:87` "`setFresh({ hourly: eng.fromOpenMeteo(raw, detail.ctx.offset), at: Date.now() });`"
  - `web/src/components/ForecastPanel.tsx:117` "`return engine.blend(fresh?.hourly ?? detail.hourly, detail.params, detail.ctx, fresh?.at ?? detail.built * 1000, off);`"
- **Spec:** C27 "Refresh pulls the latest model run **for the open station**", P15, S8.

### CC-3 (High, confirms inventory N2): A malformed NRCS body leaves the header on "Getting live readings…" with Refresh dead until reload

- **Repro, browser:** `node web/e2e/confused-client.cjs malformedNrcs`. For both `[null]` and elements without `stationElement`, the label stays "Getting live readings…" and Refresh stays `aria-disabled="true"`. A forced tap sends no new request (1 NRCS request in total). Page error: "TypeError: Cannot read properties of null (reading 'data')".
- **Repro, unit:** `web/src/confused-client.test.ts` › "fetchLive with malformed NRCS bodies". It fails for 4 of 5 bodies: null element, missing `stationElement`, `data` given as an object, and a value without `date`.
- **Wider effect:** one bad element in one batch rejects the whole call, so the good batches are discarded too.
- **Cause:** the parsing runs outside the `try`, and `loadLive` has no `finally`, so the pending count is never decremented.
  - `web/src/live.ts:135` "`const el = (st: ApiStation, code: string) => st.data?.find((d) => d.stationElement.elementCode === code)?.values ?? [];`"
  - `web/src/live.ts:110` "`Never rejects: failed stations are listed.`"
  - `web/src/App.tsx:63` "`const { data, failed: bad } = await fetchLive(triplets);`" (line 72, which decrements `pending`, is never reached)
- **Spec:** F26 ("Treated as failed batch; never stuck loading"), T8, S13.

### CC-4 (Medium): The `hours` URL param is not validated: "NaN hr", a dead Refresh, and the URL rewritten to `hours=NaN`

- **Repro:** `node web/e2e/confused-client.cjs urlParams`.

| Query | Shown | Slider | Refresh | URL after |
|---|---|---|---|---|
| `hours=abc` | "0 SNOTEL sites within NaN hr" | 4.5 | disabled | `hours=NaN` |
| `hours=` / `0` / `-3` / `0.3` | 0 sites, "0 hr" / "-3 hr" / "0.3 hr" | 1 | disabled | kept |
| `hours=Infinity` | all 5 sites, "Infinity hr" | 4.5 | enabled | kept |
| `hours=1e9` | "1000000000 hr" | 8 | enabled | `hours=1000000000` |
| `hours=0x10` | "16 hr" | 8 | enabled | `hours=16` |

  The slider and the label disagree (4.5 vs NaN or Infinity). With 0 sites, `busy` is true, so Refresh is disabled until the slider is moved.
- **Cause:** `web/src/App.tsx:22` "`const [hours, setHours] = useState(Number(params.get("hours") ?? 4));`" and `App.tsx:112` "`const busy = pending > 0 || inRange.length === 0;`".
- **Spec:** T2 (clamp to [1, 8] in 0.5 steps, default 4), **interim ruling Q11** ("Non-numeric or invalid `hours` falls back to the default 4; numeric values clamp to the range the UI offers"), S5, C51.

### CC-5 (Medium): With `forecast.json` missing or unparseable, an Idaho station's panel says "Loading the forecast…" forever

- **Repro:** `node web/e2e/confused-client.cjs forecastIndexMissing`. The forecast index returns 404, and the page opens Galena.
  - The metric help line correctly says "The forecast isn't available right now".
  - The panel shows "Loading the forecast…" indefinitely.
- **Cause:** a failed load sets `forecast` to `null`, which is the same value as "still loading".
  - `web/src/App.tsx:38` "`get("forecast.json").then(setForecast).catch(() => setForecast(null));`"
  - `ForecastPanel.tsx:142-144` "`: forecast?.status === "unavailable"`" … "`: "Loading the forecast…"}`"
- **Spec:** F31 ("forecast metric says it is unavailable"), K1. This is a stuck loading state.

### CC-6 (Medium, confirms inventory TB5): Hourly times out of order panic the engine. The CLI loses every station; WASM shows "unreachable"

- **Repro, Rust:** `engine/tests/confused_client.rs`.
  - `from_open_meteo_times_out_of_order_returns_err_not_panic` panics with "capacity overflow".
  - `cli_one_station_with_out_of_order_times_fails_only_that_station`: the CLI exits **101** and writes no index and no detail for any station. Galena and Bogus are lost too.
- **Repro, WASM:** `web/src/confused-client.node.test.ts`. `fromOpenMeteo` throws `RuntimeError: unreachable`, so the panel would read "Couldn't get the latest run (RuntimeError: unreachable)".
- **Cause:** `engine/src/hourly.rs:135` "`let n = ((times.last().unwrap() - t0) / HOUR + 1) as usize;`". A negative value wraps to a huge `usize`.
- **Spec:** F12 ("Station fails cleanly; no crash"), F40, T18.
- **Mitigation already in place:** in the pipeline, exit 101 takes the fallback path (last-good or unavailable), so the deploy is not lost. But every station loses its fresh forecast because of one bad station. In the browser, the module keeps working after a trap (tested 50 traps, then an exact parity blend).

### CC-7 (Low): Refresh tapped while the forecast detail is still loading is dropped without a trace

- **Repro:** `node web/e2e/confused-client.cjs refreshBeforeDetail`. Refresh is enabled; the tap sends live NRCS but makes **0** Open-Meteo calls, and the status stays "Updated 30 min ago".
- **Cause:** the tick is consumed before `refresh` returns early.
  - `ForecastPanel.tsx:77` "`if (!detail || !models) return;`"
  - `ForecastPanel.tsx:100-101` "`lastTick.current = refreshTick;`" / "`refresh();`"
- **Spec:** C27, P6.

### CC-8 (Low): A hidden `site` stays in the URL and reopens on its own

- **Repro:** `node web/e2e/confused-client.cjs siteOutOfRange`.
  - `?from=boise&hours=2&site=490:ID:SNTL` shows no detail, but the URL keeps `site=490:ID:SNTL`.
  - Dragging the slider to 4 pops Galena's detail open without a tap.
  - Dragging back to 2 closes it, and the URL still has the site.
  - A link shared at that point opens nothing, but carries a hidden selection.
- **Cause:** `App.tsx:43` "`if (selected) p.set("site", selected);`" with `App.tsx:102` "`const sel = reachable.find((s) => s.t === selected) ?? null;`".
- **Spec:** T4 (fallback "No detail shown" holds, but the URL state is inconsistent), W14.

### CC-9 (Low, confirms inventory N5): Failed and uncovered Idaho stations are told "ID is next on the list"

- **Repro:** `node web/e2e/confused-client.cjs uncoveredSites`. Two stations both get "The multi-model forecast covers Idaho stations for now. ID is next on the list.":
  - `999:ID:SNTL`, which is listed in `forecast.failed`
  - `312:ID:SNTL`, which is not in the index
- **Cause:** `ForecastPanel.tsx:141`.
- **Spec:** F10, C43, S17.

### CC-10 (Low): Open-Meteo error text has no length bound

- **Repro:** unit test "passes a huge reason through unbounded". A 5,000-character reason reaches the status line.
- **Cause:** `web/src/forecast.ts:146` "`reason = (JSON.parse(text) as { reason?: string }).reason ?? reason;`"
- **Spec:** T11 (<= 200 characters).

### CC-11 (Medium for CLI users): `snotel.py data` drops columns without warning on ordinary typos

- **Repro (live, 1 call each):**
  - `snotel.py data 637:ID:SNTL --start 2026-12-10 --end 2026-12-12 --elements "WTEQ, SNWD"`: the header reads `WTEQ, SNWD` and every SNWD cell is empty, though NRCS returned SNWD. Exit 0.
  - `--elements wteq,snwd`: both columns are empty. NRCS accepts lowercase and returns `WTEQ`/`SNWD` codes, which the script then fails to match. Exit 0.
- **Offline:** `pipeline/tests/test_confused_client.py` › `test_finding_elements_with_a_space…` and `test_finding_lowercase_elements…`.
- **Cause:** `.claude/skills/snotel-data/scripts/snotel.py:99` "`els = a.elements.split(",")`" and `:107` "`hit = next((x for x in d.get(e, []) if x[0] == dt), None)`" (keyed by the raw, untrimmed, case-sensitive name).
- **Spec:** T19, NM2, S29 ("CSV with the documented columns").

### CC-12 (Low): `snotel.py` prints raw tracebacks or silent blanks on other bad input

- **Raw traceback:** `--start 2026-12-12 --end 2026-12-10` (reversed) and `--elements ""` exit 1 with a Python traceback ending in `urllib.error.HTTPError: HTTP Error 400: Bad Request`. Cause: `snotel.py:27-29` re-raises.
- **Silent blanks:** `--duration HOURLY --median` exits 0 with `WTEQ_median` and `SNWD_median` all empty. The help text says the median is daily only (`snotel.py:165`).
- **Silently ignored flag:** `near --radius-mi 0` is treated as unset ("within 130 mi" for `--hours 2`). Cause: `snotel.py:125` "`radius = a.radius_mi or a.hours * 65`".
- **Spec:** T19.

### CC-13 (Low): `build_data.py --states` with a repeated state or a trailing comma publishes duplicate stations

- **Repro, offline:** `test_finding_repeated_state_publishes_duplicate_stations`. `--states ID,ID` writes every ID station twice to `stations.json`.
- **Repro, live:** NRCS treats `""` as every network state. It returned 919 stations including AK and SD (and treats `" UT"` and `"ut"` as UT). So `--states ID,UT,` re-fetches everything and duplicates ID and UT.
- **Effect:** the page lists each duplicate twice under one React key.
- **Cause:** `pipeline/build_data.py:94` "`build(pathlib.Path(a.out), a.states.split(","))`"; `:31` "`sts = [s for st in states for s in stations(st)]`".
- **Spec:** T5 and T7 (manual or CLI misuse only; CI uses the default).

### CC-14 (Low): `build_drive_times.py --only ""` re-routes every hub

- **Repro:** `test_finding_empty_only_rebuilds_every_hub`. An empty `--only` (for example, an unset shell variable) is falsy, so every hub is sent to the OSRM demo server and the file is rewritten.
- **Cause:** `pipeline/build_drive_times.py:35` "`out = json.loads(path.read_text()) if a.only and path.exists() else {}`".
- **Spec:** W11, NM1.

### CC-15 (Low): Engine CLI argument edge cases

- **Flag missing its value:** `build --input --out x` reads a file named `--out` and fails with "--out: No such file or directory" (exit 1). Cause: `engine/src/main.rs:18` takes the next argument blindly.
- **Repeated flag:** with two `--input` flags, the first wins silently.
- **One bad station fails the whole build:** a station without `offset_h` makes serde reject the whole input (exit 1), not just that station (T18 "Per-station failures isolated"). The pipeline always sends `offset_h`, so this is low.
- **Empty input publishes "ok":** a build with zero stations writes `status: "ok"` and empty `sites` (`publish.rs:312`). The pipeline guards this case ("no stations" → unavailable), so it is reachable only by calling the CLI directly.

## Suspicions (not confirmed)

- **S-1: Three Refresh taps with a site open send 3 Open-Meteo calls that can resolve in any order.** `tripleRefreshSlowOpenMeteo` showed 3 calls, and the status read "Re-blended … just now" while older calls were still in flight. The oldest response lands last and wins. Same station, so the data shown is at worst one model run older. One call per tap meets P15.
- **S-2: A real user may not be able to fix a bad `from` through the dropdown.** With `?from=nowhere`, the dropdown shows Boise and the URL keeps `from=nowhere` (T1 partial, confirmed). A real user who picks "Boise" may fire no `change` event because Boise is already the displayed option, so the bad value would stay. Playwright's `selectOption` always fires `change`, so this could not be confirmed.
- **S-3: A late series or detail can show both a chart and an error.** When B's own file 404s while A's late file arrives, B could show both "Couldn't load…" and A's chart. This has the same root cause as CC-1 and was not run separately.

## What held up

- **`metric`:** allowlisted, including `__proto__` and `constructor`. Duplicate params take the first value. `site=` (empty) is dropped. A duplicate `site` takes the first. The URL is normalized for `metric` (T3).
- **Refresh debouncing:** double-tap and quadruple-tap, including two `click()` calls in one task, produced exactly one NRCS request set (A7 busy guard). A hub change during a Refresh sends no duplicate requests. A slow, late live answer cannot overwrite newer live data, because overlapping triplets are never in flight twice (the `requested` set).
- **NRCS down:** "Couldn't reach NRCS. Showing snapshot from 1 hr ago." with Retry, which recovers after unblocking (F24).
- **Model toggles:** turning every chip off leaves the last one on (7 off, 1 on). "Use all models" restores all 8. No NaN or undefined is rendered, and no network call is made (C28, P9).
- **Engine blocked:** chips are disabled with an explanation, and Refresh says "the in-browser engine didn't load" (F21).
- **Detail 404:** "Couldn't load the forecast for this site." and Refresh does not crash (F32).
- **WASM exports:** empty or partial JSON to `blend` and `fromOpenMeteo` throws readable strings, not traps (apart from CC-6). Every model disabled, NaN or ±Infinity `now`, and junk disabled ids return a well-formed blend with no NaN. The module stays correct after repeated traps. WASM parity with the native engine output held (C45).
- **Engine CLI:** no args, an unknown subcommand, missing values, truncated or `{}` input, and a bad `built` all exit 1 with a message and write nothing. Flags work in any order. A duplicate station keeps the index and detail consistent.
- **`fetchLive`:** a non-array top-level body is caught as a failed batch. An empty triplet list makes no request. A value with a garbage `date` renders no NaN.
- **Back/forward:** the app only uses `replaceState`, so it adds no history entries. Back leaves the app, which is consistent with the spec (no history requirement).
- **`snotel.py`:** argparse rejects missing or invalid required args with exit 2. `near` with negative, NaN, or 0 hours makes no routing calls. Duplicate triplets give one row per date.

## Questions for the user

None blocking. CC-4 follows interim ruling Q11 as written.

# Confused client, loop 2 (`confused-client`)

- Commit: `0e1bc12840eb35e659e291c4350315318ba74b0e` (`git rev-parse HEAD` confirmed after `git checkout --detach`).
- Worktree: `/workspace/snow/.claude/worktrees/agent-a6967530575452dfb`
- Method: `npm ci`, `sh engine/build-wasm.sh`, `npx vite build`, `npx vite preview --port 4173`. Real Chromium (Playwright). Every network route is stubbed from fixtures in `web/e2e-cc/fixtures.mjs`: snapshot JSON from `pipeline/hubs.json` and `pipeline/data/drive_times.json`, forecast from `web/src/test/fixtures/`, NRCS hourly and Open-Meteo bodies generated, and the OpenFreeMap style and AWS terrain tiles stubbed. The page clock is set with `page.clock.install` so the published forecast is either fresh (2.5 h old) or stale (25.5 h old).
- Live calls: 6 NRCS calls (snotel.py probes). No Open-Meteo calls.
- No product code changed: `git status` shows only untracked `web/e2e-cc/` and `web/src/confused-client.loop2.node.test.ts`, and `git diff` is empty (0 lines).

## 1. Attacks, ranked by likely impact

1. The lazy detail chunk (new in 6f8c04f): it fails once, it hangs, or the site is opened before it arrives.
2. Refresh and site switches racing each other: Refresh on station A and then opening B, Refresh while the open site is still loading, and the automatic refresh on open racing a manual Refresh.
3. The model chips: toggled while the engine is still loading, toggled until only one model is left, and toggled when the engine then fails.
4. Panels closed or switched while the engine or a fetch is still pending (cancellation).
5. URL params that are bad, partial, duplicated, wrong case, `__proto__`, odd numbers, or encoded; back and forward navigation.
6. The NRCS live fetch: double-tapping Refresh inside the 400 ms debounce, taps during the cooldown, changing hub mid-fetch, a hung NRCS, then Retry.
7. Loading states: forecast.json slow, a station with no forecast (Utah, or a failed Idaho station).
8. WASM exports and the engine CLI called with missing, swapped, or wrongly typed arguments.
9. `snotel.py` called with bad, partial, or out-of-order arguments.

## 2. Confirmed findings

Reproduction for all browser findings: `node web/e2e-cc/cc-repro.mjs`, run with the preview server up. It prints REPRODUCED or held for each check. Two consecutive runs gave identical verdicts.

### CC2-1 (medium): one failed load of the detail chunk breaks every site's details until the page is reloaded
- Repro: in `cc-repro.mjs` "CC2-1", only the first request for `assets/SiteDetail-*.js` is aborted. The user opens Galena before the 2 s prefetch: "Couldn't show this site's details." They tap "Back to the list", the prefetch then succeeds (2 chunk requests in total), and they open a different site (Bogus): still "Couldn't show this site's details." Every later open fails the same way.
- Cause: `React.lazy` keeps the rejected import for the life of the page. The 2 s prefetch fetches the chunk again, but `LazySiteDetail` never uses that result. The per-site `ErrorBoundary` remounts, but the lazy component throws the cached error again.
  - `web/src/App.tsx:29` `const LazySiteDetail = lazy(loadSiteDetail);`
  - `web/src/App.tsx:88` `const id = setTimeout(() => void loadSiteDetail().catch(() => {}), 2000);` (this result is never handed to `lazy`)
- Window: every deep link with `?site=` requests the chunk at load, and so does any tap in the first 2 s. A blip during that window disables details for the whole session. The fallback text doesn't tell the user to reload.
- Spec: the Q13 ruling ("Moving heavy code off the critical path is allowed if the UI is unchanged"). Before the split, the details could not fail this way. Also F32: a message in the panel and "rest works".

### CC2-2 (low-medium): Refresh tapped while the open site's chunk or forecast.json is loading is silently dropped for the forecast
- Repro: `cc-repro.mjs` "CC2-2", with a fresh build and a deep link to Galena. While the chunk is delayed 4 s, a Refresh tap sends 0 Open-Meteo requests, and the status stays "Updated 2 hr ago". The same happens while forecast.json is delayed. Control: a tap while `forecast/490_ID.json` loads does send 1 request ("Re-blended…"). So the CC-7 fix covers only that stage.
- Cause: when ForecastPanel mounts (after the chunk) or reruns its effect when `covered` flips (after forecast.json), it adopts the current tick, which discards a tap made before:
  - `web/src/components/ForecastPanel.tsx:76` `lastTick.current = refreshTick; // a Refresh tapped for the previous station isn't carried over`
  - Its dependencies are `[site.t, covered]` (`:94`). The chunk window is new with the lazy split.
- Spec: C27 and P6 (Refresh re-blends the open site). The panel's own comment at `ForecastPanel.tsx:143-144` says "A tap while this station's forecast is still loading waits for it instead of being dropped (CC-7)".

### CC2-3 (low-medium): models turned off while the engine loads, and the engine then fails: chips say "off", but the numbers include those models
- Repro: `cc-repro.mjs` "CC2-3". Both `engine/*` requests take 3 s and then abort. During the load the user turns off ECMWF, AIFS, GFS and ICON. Result: all 8 chips are disabled, and 4 of them read "off". The header still says "Blend of 8 models", the next-72 total is unchanged at 16", and the scatter dots for the "off" models are hidden.
- Cause: toggles are enabled while `engine === undefined`, and nothing clears `off` when loading resolves to `null`:
  - `ForecastPanel.tsx:359` `disabled={engine === null}`
  - `ForecastPanel.tsx:164` `if (engine && (run || off.length)) {` (falls back to `detail.blend`)
  - `ForecastPanel.tsx:364` `{off.includes(m.id) ? "off" : ...}`
- This also shows on a healthy engine during the load window (seconds on 4G): chips read "off" while the numbers don't move.
- Spec: F21 (published forecast shown, toggles disabled with an explanation; here the chips contradict what is shown) and C28.

### CC2-4 (low): "the last model can't be turned off" counts models, not days, so leaving only HRRR empties the forecast
- Repro: `cc-repro.mjs` "CC2-4" turns off every model except HRRR. HRRR's chip already says "not used tomorrow". Tomorrow through Wed show "– – –" (5 of 7 days), and the "Next 72 hours" block disappears. Nothing explains why.
- Cause: `ForecastPanel.tsx:210` `... : enabled.length > 1 ? [...o, id] : o));`
- Spec: C28 (the impl note says the last model cannot be turned off, which is meant to stop an empty blend), and F20.

### CC2-5 (low): a panel closed while the engine loads still sends its Open-Meteo request
- Repro: `cc-repro.mjs` "CC2-5" uses a stale build and a 3 s engine load. The user opens Galena, Bogus, then Galena, and closes the last one. After the engine loads, 3 Open-Meteo requests go out, though no panel is open. Unit repro: `web/src/confused-client.loop2.node.test.ts` fails at this commit. `fetchOpenMeteo` with an already-aborted signal still sends the request and resolves, and so does `getJson`, where the bug is latent because no current caller passes an aborted signal.
- Cause: `refresh` awaits `loadEngine()` (`ForecastPanel.tsx:123`) before it calls `fetchOpenMeteo(..., ctl.signal)` (`:125`). By then the unmount has already aborted `ctl`, and an abort listener added to an already-aborted signal never fires:
  - `web/src/forecast.ts:147` `signal?.addEventListener("abort", abort);`
  - The same pattern is at `web/src/data.ts:13`.
- Spec: P15 (ASSUMED; Open-Meteo calls from browsers). The runs are cached in `runs`, so reopening within the hour reuses them, which softens the harm.

### CC2-6 (low-medium): if the detail chunk hangs, "Loading…" has no close or back control
- Repro: `cc-repro.mjs` "CC2-6" holds the chunk request. After 16 s the panel still shows "Loading…", with no close (×) and no "Back to the list" button. The list is hidden, and Escape does nothing. The only ways out are the hub menu, which clears the site, or a map marker. The dynamic import has no timeout, unlike the 30 s `DATA_TIMEOUT_MS` for data.
- Cause: `App.tsx:40` `<Suspense fallback={<p className="muted">Loading…</p>}>`
- Spec: F33 (ASSUMED: "Loading state; no infinite wait", stated for static JSON; the chunk is the same kind of same-origin asset).

### CC2-7 (low): while forecast.json is still loading, the forecast ranking says the forecast "isn't available right now"
- Repro: `cc-repro.mjs` "CC2-7" delays forecast.json 5 s and opens `?metric=fcst3`. The help reads "...The forecast isn't available right now; check back after the next update." and every value shows "–". Once the file arrives, the first value is 16". With a slow connection this lasts up to the 30 s timeout.
- Cause: `App.tsx:246` `{metric === "fcst3" && !usable(forecast) && " The forecast isn't available right now; ..."}` treats `forecast === null` (loading) as unavailable. The panel distinguishes the two ("Loading the forecast…").
- Spec: F31 (says unavailable when it *is* unavailable) and F33 (loading state).

### SN-1 (low): snotel.py with reversed dates retries a 400 three times, then dies with a raw traceback
- Repro (live, 3 calls): `python3 -I web/e2e-cc/snotel_probe.py data 637:ID:SNTL --start 2026-12-10 --end 2026-12-01` gives `exit: "HTTPError: HTTP Error 400: Bad Request"` and `calls: 3`, after 6 s of sleeps. It never says that start is after end.
- Cause: `.claude/skills/snotel-data/scripts/snotel.py:27-30` retries every exception, including 4xx (`except Exception: ... time.sleep(2 * (i + 1))`). Nothing validates `--start`/`--end`.
- Spec: T19 (ASSUMED, argparse types).

### SN-2 (low): `--elements` with the same element in different case gives duplicate CSV columns
- Repro (live, 1 call): `... data 637:ID:SNTL 637:ID:SNTL --start 2026-12-01 --end 2026-12-01 --elements "snwd, ,SNWD"` gives the header `triplet,date,SNWD,SNWD`.
- Cause: `snotel.py:105` upper-cases but doesn't de-duplicate. Duplicate triplets are de-duplicated (through the dict). Spec: NM2 output columns.

## 3. Suspicions and observations (not presented as bugs)

- WASM raw exports called with non-strings trap: `blend(objects...)` and `fromOpenMeteo(number, string)` throw `RuntimeError: memory access out of bounds` in the wasm-bindgen glue, though `wasm.rs:22-23` says "never a trap". The module still blended correctly afterwards (`web/e2e-cc/wasm-probe.mjs`). This can't be reached through `wrap()`, which always stringifies. Missing args give a JS TypeError, and `nowMs` given in seconds is accepted silently. Informational.
- `snotel.py near --radius-mi 0` is ignored (`a.radius_mi or a.hours * 65`, `snotel.py:131`). Found by reading the code; not run.
- Back button: the app only uses `replaceState`, so Back while a site is open leaves the app rather than closing the detail. No spec item covers this. The URL state itself stays consistent (see held).
- Refresh during the 60 s cooldown gives no visible feedback. This is by design (U5).
- `engine --help` prints usage to stderr and exits 1. Trivial.

## 4. What held up (coverage)

- URL params (`web/e2e-cc/s_url.mjs`, 25 cases): an unknown, empty, upper-case or `__proto__` `from` falls back to Boise and the URL is rewritten. `hours` values `abc`, empty, `%20`, `Infinity` → 4; `0` and `-3` → 1; `99` and `1e1` → 8; `0x3` → 3; `2.25` → 2.5. A `metric` of `__proto__`, `hasOwnProperty` or `FCST3` → depth. For duplicate params the first wins. A `site` that is lower-case, out of range, or `x` is dropped from the URL. An encoded `%3A` site opens. Extra params and `#hash` are dropped. No "NaN", "undefined" or "Infinity" was rendered and no console errors appeared. Back/forward restores the same URL and detail.
- NRCS: a double tap of Refresh inside the 400 ms debounce gives exactly 2 requests (40 + 6 stations), and 3 taps inside the cooldown give 0 more (CC2 "held"). Changing hub during a hung NRCS fetch: the header shows "Getting live readings…", then after the 20 s timeout "Couldn't reach NRCS. Showing snapshot…", and Retry recovers ("Live hourly readings"). With NRCS returning 503, the snapshot is shown, then Retry works.
- Station isolation: an automatic refresh on Galena, then a Refresh tap during it, then a switch to Bogus before it returns: Bogus shows only its own run (231" with the high-latitude stub) and Galena only its own (7.7"). One request is in flight per station, and the automatic refresh fires once per open (P15). A Refresh on A followed by opening B before it returns: A's request is aborted, and B is untouched.
- Prefetch failure alone (no tap before 2 s): Chromium re-fetches the chunk on the first open, and the details load.
- A failed Idaho station (999) says "The forecast isn't available for this station right now…" (F10). A Utah site gets the "covers Idaho stations" text.
- Engine CLI (13 argument shapes: none, `--help`, missing values, `--flag=value`, input that is a directory or missing, out that is a file, `-`, wrong case): each fails with a usage or file message and exit 1, never a panic. The existing `engine/tests/confused_client.rs` and `web/src/confused-client.node.test.ts` pass.
- The full web suite passes (146 tests) apart from the two repro tests added here.

## 5. Files

- `web/e2e-cc/harness.mjs`, `web/e2e-cc/fixtures.mjs`: Playwright harness with every route stubbed.
- `web/e2e-cc/cc-repro.mjs`: CC2-1 to CC2-7 plus the held checks.
- `web/e2e-cc/s_url.mjs`, `web/e2e-cc/s_race.mjs`: URL and race coverage.
- `web/e2e-cc/wasm-probe.mjs`: WASM export probes. `web/e2e-cc/snotel_probe.py`: snotel.py runner that counts live calls.
- `web/src/confused-client.loop2.node.test.ts`: vitest repro for CC2-5 (fails at this commit; `npx tsc -b` is clean).

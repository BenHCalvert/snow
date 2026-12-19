# Live performance measurement: Snow Within Reach (whole app), final

- Phase 5, verify-performance-impact Steps 4-5 (measurement, breaking point). Pinned SHA
  `30beae6ff8945a1ff0f9bae59d611144bcd26432` (detached HEAD confirmed). This session did not write the product code.
- Ran alone: no other agents, load average 0.04-0.7 during every timed step.
- **No product code changed.** `git status`: only untracked bench files (copied from `perf/files-loop2/`), a
  `web/node_modules` symlink, and this report. Raw logs, the request-logging shim and the browser script are in
  `perf/files-live/`.
- **Live upstream use (approved once):** one full pipeline run. NRCS: 50 requests from `build_data.py` (48 + 2 retried
  500s) and 12 from the three forecast runs. Open-Meteo: 33 requests, **2,893.4 calls** (348 + 2,197.4 + 348), each
  confirmed by Open-Meteo's own `X-RateLimit-Cost` header. No 429 of any kind. Browser runs: 43 NRCS and 5 Open-Meteo
  requests in total (fewer than 60), plus 1 `curl` to NRCS to check compression. Nothing touched the live site or GitHub.

## Labels and environment

- **MEASURED**: run here. Linux container, 4 vCPU, 16 GB; Python 3.13 (CI uses 3.12), Node 22, Rust stable,
  Chromium 1243 headless (Playwright 1.63). Outbound HTTPS goes through an egress proxy. Measured cost of the proxy
  without throttling: TLS setup 84-94 ms, TTFB 120-165 ms to tiles.openfreemap.org (h2) and s3 (http/1.1). Under
  throttling that cost is added on top of the 150 ms emulated latency, so lab browser times are slightly pessimistic
  on network and **optimistic on GPU**, because headless Chromium draws WebGL with SwiftShader on a desktop CPU.
- **ESTIMATED**: arithmetic from measured inputs plus code, with the reasoning.
- **NEEDS PROD**: needs a CI run of this SHA or real-device data (RUM).
- Browser profile: Slow 4G through CDP (`latency 150 ms, down 204,800 B/s (1.6 Mbps), up 96,000 B/s (750 kbps)`),
  `Emulation.setCPUThrottlingRate 4`, 412x823 viewport at DPR 1.75, mobile UA, a new context per run (cold cache),
  5 runs per scenario, against `vite preview` (gzip on) of `npm run build` with the real data produced below.

---

## 1. Budget table

| Budget | Target | Measured | Label | Status |
|---|---|---|---|---|
| P1 first map with markers, Slow 4G + 4x CPU | <= 3 s p75 (5 runs, cold) | **p50 5.80 s, p75 6.00 s** (first WebGL draw of the circle layer); range 5.74-6.14 s. DOMContentLoaded 2.13 s, map canvas 2.41 s, MapLibre `load` (terrain request) 5.73 s p50 | MEASURED (lab) | **FAIL** |
| P2 critical path | <= 500 KB gz | HTML 613 + JS 274,438 + CSS 10,785 + SF1-3 51,062 = **336,898 B** | MEASURED (build + real data, gzip -6) | PASS |
| P2 JS | <= 350 KB gz | **274,438 B** (975,150 raw; Vite reports 275.42 kB) | MEASURED | PASS (75 KB headroom) |
| P2 SF1+SF2+SF3 | <= 120 KB gz | stations 34,451 + hubs 16,507 + meta 104 = **51,062 B** (stations.json 190,122 raw, 45% above the offline estimate) | MEASURED (real data) | PASS |
| P2 preload reuse | 1 request each | stations/hubs/meta fetched **1/1/1** in all 10 page loads; no "preload" console warning | MEASURED | PASS |
| P3 Recharts lazy | off the critical path | `SiteDetail-*.js` 439,030 raw / 119,028 gz, separate chunk; on `/` it is requested at map idle, **p50 8.09 s**, after markers (5.80 s) | MEASURED | PASS |
| P4 forecast.json | <= 150 KB gz, not blocking | **84,432 raw / 10,828 gz**; fetched alongside the snapshot, not waited on | MEASURED | PASS |
| P5 live NRCS, Boise 4 h | 2 requests; <= 4 concurrent; label <= 5 s p75 | **2 requests** (359 KB, NRCS sends no compression); label **p75 12.57 s from navigation**, **p75 6.07 s from the first NRCS request** (range 4.28-6.53 s) | MEASURED | Counts PASS; **latency FAIL** |
| P6 Refresh (no site open) | <= 5 s p75; ceil(in-range/40) NRCS | **p50 5.82 s, p75 6.61 s** (range 4.14-6.89 s); 2 NRCS requests; second Refresh within 60 s: **0** requests | MEASURED | Counts PASS; **latency FAIL** |
| P6/P15 Refresh with a site open | <= 5 s; <= 1 Open-Meteo | **p50 0.51 s, p75 0.54 s** to "Re-blended in your browser..."; exactly **1** api.open-meteo.com request (10.6 KB) and 0 NRCS (cooldown); second Refresh within 60 s: **0** requests | MEASURED | PASS |
| P7 open a site (click from list after prefetch) | <= 1.5 s | **p50 0.70 s, p75 0.72 s** (range 0.42-0.81 s); 4 same-origin requests (series, forecast detail, engine JS, WASM) | MEASURED | PASS |
| P7 cold deep link `?site=490:ID:SNTL` | (P7 applied to a cold load) | series chart and published forecast **p50 3.71 s, p75 3.76 s** from navigation; chunk requested at 2.15 s (O15 fix works); SF5 965 B gz, SF6 11,428 B gz | MEASURED | AT RISK (the 2.1 s of entry JS alone uses most of 1.5 s; see §5) |
| P7 sizes | SF5 <= 10 KB gz; SF6 <= 60 KB gz | series max **1,642 B gz** (avg 749); forecast detail max **11,680 B gz** (avg 11,098, raw max 54,987) | MEASURED | PASS |
| P8 WASM | <= 400 KB raw, <= 150 KB gz; lazy; once | **234,527 raw / 88,645 gz** (+ glue 10,509 / 2,978); 0 WASM requests on `/`; 1 per session on a deep link, 0 on close and reopen | MEASURED | PASS |
| P9 model toggle | <= 100 ms on a mid-range phone; no network | click to chip "off" painted: GFS (first toggle) **p50 143 ms, p75 147 ms**; ICON **p50 99 ms, p75 100 ms**; **0 requests** | MEASURED (4x-throttled desktop CPU) | **FAIL (first toggle)**; network PASS |
| P10 build job | p95 <= 30 min; data <= 10; forecast <= 10; engine <= 2 | build_data **220 s**; forecast **17 s** (cache lost), **270 s** (first run of the UTC day), **16 s** (cache hit); engine build 32 s clean; projected job 8-16 min (§3) | MEASURED (steps, local) + ESTIMATED (job) | PASS; NEEDS PROD for p95 |
| P11 worst case fits | inside the 45-min job | Forecast bounded: self-stop at 14 min, `timeout` at 15 min + 30 s. build_data still has no overall deadline (Q14 accepted) | MEASURED (code + runs) | PASS for forecast; build_data unbounded (accepted) |
| P12 Open-Meteo per day | < 10,000 | Per-run costs MEASURED: 348 (forecast), 2,197.4 (first run of the day, with history). Normal 8-run day = 2,197 + 7 x 348 = **4,633** | MEASURED weights, ESTIMATED day | PASS |
| P12 per minute | <= 500 (client); server 600 | Client pacing held every 60 s window <= 500; server reported `X-RateLimit-Limit: 600`, lowest `Remaining` 386 | MEASURED | PASS |
| P13 steady state | ~2,800-3,000 (doc) | 4,633 at 8 runs; docstring says ~4,600 | MEASURED | Docs match code |
| P14 history once per UTC day | ~21 calls/station | **21.26 calls/station** (1,849.4 / 87); run #3 on the same day fetched no history | MEASURED | PASS |
| P15 Open-Meteo from browsers | 0 on page load; <= 1 per Refresh; 0 auto when fresh | 0 on `/` and on a deep link (build 14-25 min old); 1 per Refresh; 0 on reopen | MEASURED | PASS |
| P16 NRCS per run | <= 60 | **52 requests** (13 station lists, 35 data batches, 4 obs batches; 2 of them retried 500s); 50 without retries | MEASURED | PASS (bytes heavy: ~56 MB) |
| P17 NRCS per visitor | <= ceil(in-range/40) | Boise 4 h: 2; hub to SLC 4 h: 3; slider to 8 h: 6 (ceil(240/40)); Refresh within 60 s: 0 | MEASURED (n=5; hub and slider n=1) | PASS |
| P18 Actions cache | <= 50 MB per entry | **7,820,423 B** raw (history 3,051,687 gz + last-good 87 files + ledger); 3,654,023 B as tar.gz | MEASURED | PASS |

---

## 2. Pipeline, live (MEASURED)

Commands, from the worktree, exactly as `deploy.yml` runs them except for a scratch `--cache` and a request-logging
`sitecustomize` (wraps `urllib.request.urlopen`, runs the image's own sitecustomize first):

```sh
python run.py build_data ... python pipeline/build_data.py
python run.py "forecast #N" ... timeout --kill-after=30s 15m python pipeline/build_forecast.py --cache $S/fc-cache
python run.py ensure ... python pipeline/build_forecast.py --ensure --cache $S/fc-cache
```

`run.py` reports wall, user, sys and peak RSS over the child tree (python and the engine).

### 2a. build_data.py

```
build_data rc 0 wall 220.43 s user 3.15 s sys 0.38 s maxrss(tree) 308 MB
841 stations; fetching 2025-10-01..2026-12-19
wrote 841 stations to .../web/public/data
/stations n 13 status [200, 500] bytes 371,126   dur p50 0.5 s max 1.1 s       span 0.0-10.2 s
/data     n 35 status [200, 500] bytes 55,099,192 dur min/p50/max 0.2/23.4/29.4 s (TTFB p50 23.2 s) span 10.2-218.5 s
errors: 2 x HTTP 500 (one station list, one data batch), each retried once by get_json and then answered 200
```

- Wall time is NRCS server time: 35 data requests, 4 in parallel, ~23 s each (TTFB is almost all of it). 9 rounds x
  ~23 s = ~208 s. CPU is 3.5 s.
- Outputs (gzip -6): stations.json 190,122 / 34,451; hubs.json 66,938 / 16,507; meta.json 82 / 104; series/ 841
  files, 3,823,057 B raw, avg 749 B gz, max 1,642 B gz. `meta.json`: 841 stations, 837 reporting.
- No request came near its 120 s per-try timeout (max 29.4 s).

### 2b. build_forecast.py, three runs

Run #1 used a new, empty cache, as requested. Run #1 leaves a ledger that, by design, forbids history for the rest of
the UTC day (`history_tries: 2`). A warm run straight after it would therefore never exercise the history fetch, which
is the expensive path every scheduled day takes once. So before run #2 the ledger was replaced with what the first
run of a UTC day restores: the previous day's ledger, saved 3 h earlier (`{"day": "2026-12-18", "calls": 4285,
"history_tries": 1, "saved": now - 3 h}`). The code then trusts it and resets today's count to 0. Run #3 used the
cache as run #2 left it. This kept the total at the approved ~2,900 calls.

| Run | What it is | Wall | Peak RSS (python / tree) | Open-Meteo requests | Calls (ledger = server `X-RateLimit-Cost` sum) | Stations forecast / failed | History | Status | Any request at its deadline |
|---|---|---|---|---|---|---|---|---|---|
| #1 | cache lost (no ledger): cold cap 1,200 | **17.0 s** | 71 / 71 MB | 5 forecast | **348** | 87 / 0 | none (by design); "not enough history" | ok | no (max 1.2 s of 120 s) |
| #2 | first run of a UTC day | **269.7 s** | 400 / 400 MB | 5 forecast + 18 previous-runs | **2,197.4** (348 + 1,849.4) | 87 / 0 | fetched, 87 of 87 | ok | no (max 4.6 s) |
| #3 | cache hit, same day | **16.3 s** | 349 / 380 MB | 5 forecast | **348** | 87 / 0 | from cache, 87 of 87 | ok | no (max 0.4 s) |
| `--ensure` | after the step | 0.08 s | 22 MB | 0 | 0 | n/a | n/a | left the `ok` file in place | n/a |

Ledgers after each run (pasted):

```
#1 {"day": "2026-12-19", "calls": 6608.0, "history_tries": 2, "saved": "2026-12-19T09:22:53+00:00"}
#2 {"day": "2026-12-19", "calls": 2197.371428571428, "history_tries": 1, "saved": "2026-12-19T09:23:43+00:00"}
#3 {"day": "2026-12-19", "calls": 2545.371428571428, "history_tries": 1, "saved": "2026-12-19T09:28:25+00:00"}
```

Run #1's 6,608 is the designed "assume spent" value: 8,000 - 5 runs left today x 348 = 6,260, plus the 348 sent.

Run #2 log (pasted, abridged):

```
open-meteo: forecasts for 87 of 87 stations
open-meteo: verification history for 87 of 87 stations (~2197 calls this run, ~2197 today)
forecast: 87 stations, 0 failed; blend vs best model: MAE 0.245" vs Some("ecmwf_aifs025_single") Some(0.235) over 3375 station-days
```

Where run #2's 270 s goes (MEASURED from the request log): the 23 Open-Meteo requests took **45 s** in total, the
4 NRCS observation batches 11 s, and the engine about 2 s. The other **~210 s is the client's own per-minute pacing**:
history batches weigh 106.3 calls each, so with 500 per 60 s window the client sends 4 a minute. Request start times
were 2.0 s, then 60.0 / 63.7 / 66.6 / 68.7, then 120.0 ... and 251.4. Open-Meteo answered every request in 0.3-4.6 s.

Compared with the limits: run #2 used 4.5 of the 10 minutes in `STEP_SECONDS`, 32% of the 14-minute self-stop and
10% of the 45-minute job. No run came near any request deadline.

### 2c. Other CI steps, same machine (MEASURED, local; CI runners differ)

| Step | Local |
|---|---|
| Build engine (native release + WASM, clean `target/`) | 31.6 s |
| Engine tests (`cargo test --locked`, warm) | 12.6 s |
| Pipeline tests (196 tests) | 24.5 s (static loop 2 recorded 8.4 s at 0e1bc12; the new deadline tests add ~16 s) |
| Front-end tests (`npm test`) | 5.2 s |
| `npm run build` | 8.7 s |
| Front-end size budgets | 0.8 s (4 tests pass) |

---

## 3. Projected scheduled-job duration vs P10 (ESTIMATED from MEASURED steps)

Fixed overhead per run: checkout, setup-python, setup-node with the npm cache, the Rust toolchain, rust-cache, the
wasm-bindgen install, `npm ci`, artifact upload, and the separate deploy job. About **3-4 min**, ESTIMATED from the
workflow and loop-1 Actions history. Tests and builds: ~1.5 min (measured above).

| Run type | build_data | forecast | Job total (ESTIMATED) |
|---|---|---|---|
| Normal (cache hit, 7 of 8 runs a day) | 3.7 min here; 6.9 min in loop-1 CI (416 s) | 0.3 min | **~8.5-12 min** |
| First run of the UTC day (history) | 3.7-6.9 min | 4.5 min | **~13-16 min** |
| Cache lost | 3.7-6.9 min | 0.3 min | ~8.5-12 min |
| Worst bounded forecast (killed at 15.5 min) with NRCS as slow as loop-1 CI | 6.9 min | 15.5 min | **~27.5 min** |

P10 (p95 <= 30 min): **PASS by projection**. Loop-1 Actions history (62 runs, older code) had p50 3.6, p95 11.5,
max 23.6 min. NEEDS PROD: one CI run of this SHA (dispatch or main) for the real step times and the cache save size.
The remaining unbounded step is `build_data.py` (no overall deadline; Q14 accepts this). If NRCS slows to about 3x
today's per-request time, that step alone passes 10 minutes (§5).

---

## 4. Browser, live data, Slow 4G + 4x CPU (MEASURED, lab)

Instrumentation, in an init script (no app change): a MutationObserver timestamps the freshness label, list, detail
chart and forecast table; a wrapper on WebGL `drawElements` timestamps the first draw by MapLibre's circle shader
(matched by `circle_center` in the shader source), which is the first frame with markers. Resource Timing supplies
request start times; CDP Network events supply counts and bytes per origin.

### 4a. `/` (Boise, 4 h), 5 cold runs, times in ms from navigation start

```
run dcl  stationsJsonEnd list canvas terrainReq circleDraw firstNrcs nrcsEnd liveLabel siteDetailReq refresh1ms
1   2116 815  2263 2383 5700 5771 6154 12636 12686 8054 5815
2   2129 831  2282 2429 5728 5796 6180 11312 11360 8089 6609
3   2128 826  2282 2414 6025 6139 6499 12500 12571 8513 6888
4   2142 838  2326 2482 5901 6004 6376 10645 10699 8286 4141
5   2115 834  2248 2351 5674 5739 6125 10355 10406 8056 4185
circleDraw (markers) p50 5796 p75 6004 | liveLabel p50 11360 p75 12571 | refresh1 p50 5815 p75 6609
live label minus first NRCS request: 6532, 5180, 6072, 4323, 4281 ms
```

- The snapshot JSON is in at **0.83 s** (the preload works) and the list renders at 2.28 s, right after the JS. The
  map's `load` (terrain request) comes **3.3 s after the canvas**: style, sprite, glyphs and 6 vector tiles (224 KB)
  on a 150 ms link, decoded in workers at 4x CPU. Markers draw ~70 ms after `load`.
- The detail-chunk prefetch now waits for map idle (8.1 s), after the markers (the O13 fix is confirmed). The live
  NRCS fetch starts 0.4 s after `load` (the O14 hold is confirmed).
- Bytes per origin, per page load (all 5 runs alike): localhost 8 requests / 470,058 B (includes the 119 KB detail
  prefetch); tiles.openfreemap.org 6 / 223,9xx B; s3.amazonaws.com (terrain PNG) 4 / 369,4xx B;
  wcc.sc.egov.usda.gov 2 / 359,4xx B; 1 blob worker. **Terrain tiles (369 KB) and NRCS (359 KB) together are 2.2x
  the app's JS**, and both download after `load` in the same window as the live readings.
- NRCS sends hourly JSON without compression: a 1-station `curl` with `Accept-Encoding: gzip, br` came back with no
  `content-encoding`, 986 B that gzip to 311 B (3.2x).
- Refresh (n=5, 62 s after the live fetch, so the cooldown doesn't skip it): 2 NRCS requests / ~359 KB each time.
  A second Refresh within 60 s sent **0** requests and the label stayed "updated just now".
- Hub Boise to SLC (n=1): 105 sites, **3** NRCS requests. Then slider 4 to 8 h (n=1): 345 sites, **6** more
  requests. The two fetches overlapped (G11: up to 8 requests open to NRCS). The label settled **19.9 s** after the
  slider change, with 1.73 MB of NRCS JSON on the link. Terrain tiles canceled on re-frame show as `failed` in CDP
  (8 of 16).

### 4b. Cold deep link `?site=490:ID:SNTL` (Galena Summit), 5 runs

```
siteDetailReq p50 2146 | series/forecast detail req p50 3211/3206 | seriesChart p50 3671 p75 3705 | fcDays p50 3712 p75 3762
wasmReq p50 3694 | terrainReq p50 6842 | firstNrcs p50 7233 | liveLabel p50 11118 p75 11175
counts per run: SiteDetail 1, series 1, forecast/490_ID 1, engine JS 1, WASM 1, open-meteo 0 (build 14-25 min old)
toggles: GFS offMs 121-136, painted 137-157 ms; ICON offMs 71-102, painted 92-121 ms; 0 requests each
Refresh with the site open: 448-561 ms to "Re-blended in your browser from the latest model run · just now",
  1 api.open-meteo.com request (10,586-10,592 B), 0 NRCS; Refresh again: 0 requests
close and reopen: 0 upstream requests; 2 same-origin revalidations (forecast/490_ID.json, series/490_ID.json, 290 B,
  because vite preview sends Cache-Control: no-cache; GitHub Pages' max-age would serve them from cache)
```

### 4c. Click a site from the list after the prefetch (P7), 5 runs, NRCS blocked in this scenario only

`p7 = 703, 722, 805, 419, 524 ms` (p50 703, p75 722). Requests: forecast/490_ID.json, engine JS, series/490_ID.json,
WASM. Blocking NRCS saved 10 upstream calls and doesn't change this timing: the click happens after the network is
quiet.

### 4d. Request counts per action (summary)

| Action | Same-origin | NRCS | Open-Meteo | Third party |
|---|---|---|---|---|
| Load `/` | 8 (incl. detail prefetch) | 2 | 0 | 6 OpenFreeMap, 4 terrain |
| Refresh (> 60 s later) | 0 | 2 | 0 | 0 |
| Refresh within 60 s | 0 | 0 | 0 | 0 |
| Hub to SLC (4 h) | 0 | 3 | 0 | terrain on re-frame |
| Slider 4 to 8 h (SLC) | 0 | 6 | 0 | 5 OpenFreeMap, 7 terrain |
| Cold deep link | 12 | 2 | 0 | 6 OpenFreeMap, 4 terrain |
| Model toggle | 0 | 0 | 0 | 0 |
| Refresh, site open | 0 | 0 (cooldown) | 1 | 0 |
| Close and reopen site | 2 revalidations | 0 | 0 | 0 |

---

## 5. Breaking point: what fails first

No load test was run against public services (as instructed). These points are derived from the measurements.

1. **P1 already fails on Slow 4G: markers at 6.0 s p75 against 3 s.** The order of events: entry JS 274 KB gz takes
   ~1.35 s of transfer, so DOMContentLoaded is at 2.1 s, and then MapLibre needs 3.3 s more to `load`. Even if the
   basemap were instant, 3 s leaves only 0.9 s after DOMContentLoaded. What would get it close: O6 (add markers on
   `style.load` instead of `load`, which needs a user OK under Q13). That removes the wait for the vector tiles (~1.1 s
   of bytes plus round trips). Then shrinking the entry chunk (MapLibre is 217 KB gz of 274). On Slow 3G
   (400 Kbps, 400 ms) the JS alone would take ~5.5 s. Caveat: SwiftShader is slower than a phone GPU, and the proxy
   adds ~100 ms per new connection, so a real mid-range phone may come in a little faster. NEEDS PROD (RUM or a
   WebPageTest run on a device) to settle by how much; it won't reach 3 s while markers wait for `load`.
2. **P5/P6 live label fails at Boise 4 h (6.1 s p75 from request, 12.6 s from navigation; Refresh 6.6 s p75).** About
   4-5 s of it is NRCS server time per 40-station request (unthrottled smoke run: 4.7 s), and the rest is 359 KB of
   uncompressed JSON (1.75 s at 1.6 Mbps) sharing the link with 369 KB of terrain tiles. It gets worse with every
   extra 40 stations in range. SLC 8 h (345 sites, 9 requests, 4 at a time, 1.7 MB) settled in 19.9 s. A slower NRCS
   moves it 1:1. The app can't compress NRCS responses. Options: shorter hourly window (4 days is asked for; the label
   needs the latest hour), or fewer elements. The terrain tiles could wait for the live fetch. These are product
   choices.
3. **P9 first toggle 147 ms p75 against 100 ms at 4x CPU.** The blend itself costs ~1 ms (static loop 2), so this is
   the React and Recharts re-render of the panel (two charts plus tables). A slower phone (6x) would be ~220 ms.
   The second toggle is ~100 ms, which suggests one-time work on the first re-render. NEEDS PROD (real device) before
   treating it as a product issue.
4. **P10 / scheduled job: wide headroom today, two cliffs.**
   - build_data has no overall deadline and is 100% NRCS server time (~23 s per batch, 9 rounds). The 10-minute
     step budget breaks at ~65 s per batch (2.8x today; loop-1 CI already saw ~45 s per batch, 416 s). The 45-minute job
     breaks at ~4.5 min per batch, or sooner with retries (120 s x 4 tries per batch).
   - The forecast's first-of-day run is bounded by client pacing, not the network: (348 + 1,849) calls / 500 per min,
     so ~4.4 min per 87 stations. Adding states scales it linearly. At ~1.7x the Idaho station count (~150 stations) a
     normal day reaches `DAILY_CALLS_CAP` 8,000 (4,633 x 1.73). Later runs that day then republish the last good
     forecast as stale. At ~2.2x the history fetch hits `STEP_SECONDS` (10 min) and is cut short.
5. **P12 (Open-Meteo per day): passes at 4,633/day measured.** The first budget to fail as stations grow is the
   daily cap (above). The cap fails safe: stale forecast, never a 429.
6. **P2 has ~75 KB gz of JS headroom** and SF1-3 has 69 KB. Real stations.json is 45% larger than the offline estimate.
   At 841 stations, adding states costs ~41 B gz per station, so SF1-3 is not the limit.

Most at risk, in order: P1 and P5/P6 (already failing in the lab, Slow 4G), then P9 (first toggle), then P10 if NRCS
slows down (build_data unbounded).

## 6. Observations for the owners (no code changed)

- The cold-cache run published a forecast with "blend vs best model: not enough history" (prior weights) and, by
  design, fetches no history for the rest of that UTC day. That costs forecast quality, not performance, after every
  lost cache. It follows the UGC2 ruling; noted so the trade is visible.
- The first-of-day forecast run spends ~210 of 270 s sleeping for the client's 500 per minute pacing. Open-Meteo
  reports a 600 per minute limit. Starting the 4 NRCS observation batches (11 s) during those sleeps, or a pacing of
  ~580/min, would cut ~1-1.5 min. Optional, since the step is well inside its budget.
- Pipeline tests now take 24.5 s locally (8.4 s at loop 2). Not a budget issue.
- 2 of 50 NRCS requests in build_data returned 500 and succeeded on retry. A transient error rate like that is
  normal, and the retry path worked.

## 7. Needs production confirmation

1. One CI run of this SHA: step times (Fetch SNOTEL, Build forecast on the first run of a UTC day), cache save step
   and entry size, total job time vs P10.
2. P1, P5, P6 and P9 on a real mid-range Android over a real 4G link (RUM or WebPageTest), since lab GPU and proxy
   effects push in opposite directions.
3. GitHub Pages headers in production (`Cache-Control: max-age=600`, gzip, `application/wasm`), which decide whether
   reopening a site revalidates (it did here under `vite preview`'s `no-cache`).

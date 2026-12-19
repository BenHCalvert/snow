# Static / offline performance review: Snow Within Reach (whole app), loop 1

- Agent C (performance, static). Skill: verify-performance-impact, Steps 2 and 3 only (cost inventory, offline
  measurement, guardrail audit). Steps 4-5 (live measurement, CI guards) are left for the later live step; recipe in section 6.
- Pinned SHA `46ea64769de440d5acfa8d96f2eb5a0cffb4925b`, worktree `/workspace/snow/.claude/worktrees/agent-a8a1ebfc457b55936`.
  This session did not write the product code.
- Budgets: specs.md P1-P18 plus the approved interim rulings (Q2: Open-Meteo < 10,000/day **including** the cache-miss
  case; Q13: budgets ASSUMED, moving heavy code off the critical path allowed if the UI is unchanged; Q14: build job
  p95 <= 30 min, no overall deadline required).
- No product code changed (`git status`: only the untracked bench files listed in section 6). Bench files are copied
  to `docs/review-packet/whole-app/perf/files/` with repo-relative paths.

## Labels and environment

- **MEASURED**: run in this container (Linux, 4 vCPU shared with ~8 other agents running at the same time, so CPU
  timings are noisy upper bounds; 16 GB RAM; Node 22.23, Python 3.13 locally vs 3.12 in CI, Rust 1.97 stable,
  wasm-bindgen 0.2.130 = Cargo.lock), or read from a live upstream response / GitHub Actions history (stated).
- **ESTIMATED**: arithmetic from code plus measured inputs; the reasoning is given.
- **NEEDS LIVE RUN**: only a live/browser measurement can settle it; see section 5 and the recipe in section 6.

Live calls used: 12 of 20 (NRCS 6, Open-Meteo 2, GitHub API 4). The live site (github.io) was not touched.

| # | Call | Result (MEASURED, single sample unless noted) |
|---|---|---|
| 1 | NRCS `/stations?stationTriplets=*:*:SNTL&activeOnly=true` | 919 stations (841 in the 12 western states, 87 in ID); 407,574 B; 4.9 s |
| 2 | NRCS `/data` DAILY WTEQ,SNWD,TMAX,TMIN + MEDIAN, 25 ID stations, 2025-10-01..2026-12-19 (= one `build_data.py` batch) | 1,646,595 B **uncompressed** (no Content-Encoding even with Accept-Encoding); 21.7 s |
| 3 | NRCS `/data` HOURLY SNWD,WTEQ, 40 ID stations, 6-day window (= one browser `live.ts` batch) | 307,591 B uncompressed (gzip would be 21,829 B); 5.9 s; `access-control-allow-origin: *`, `cache-control: max-age=0, private` |
| 4 | Open-Meteo forecast, 1 location, 5 vars x 8 models, 9 days | 48,661 B JSON (9,679 B on the wire, deflate); 0.33 s; headers `X-RateLimit-Cost: 4.0`, `X-RateLimit-Limit: 600.0`, `X-RateLimit-Window: 60` |
| 5 | Open-Meteo Previous Runs, 1 location, 6 vars x 8 models, 62 days | 438,751 B JSON (34,762 B on the wire); 1.45 s; `X-RateLimit-Cost: 21.257143` |
| 6 | NRCS DAILY + MEDIAN, 25 stations, **14 days** | 72,743 B; 6.9 s |
| 7 | NRCS DAILY, 25 stations, 445 days, **no median** | 1,469,981 B; 12.2 s |
| 8 | NRCS DAILY PREC,TMAX,TMIN, 25 stations, 63 days (= one `fetch_obs` batch) | 177,754 B; 3.7 s |
| 9-12 | GitHub API: `gh run list` (x2) and `gh run view --json jobs` (x2) for `deploy.yml` | 69 runs, 2026-11-22..2026-12-19; see P10, P13 |

Calls 4 and 5 confirm the code's weight formula exactly: `openmeteo.py:28` "`return locations * max(1.0, variables / 10) * max(1.0, days / 14)`" gives 4.0 and 21.257 (MEASURED match).

---

## 1. Budget table

| Budget | Target | Result | Label | Verdict |
|---|---|---|---|---|
| P1 first map with markers, mobile 4G | <= 3 s p75 | Critical chain is 4 sequential phases (HTML -> 391 KB gz JS -> data JSON -> third-party style/tiles -> `load` -> markers), with 346 KB of live NRCS competing for the link. Model at 150 ms RTT / 1.6 Mbps / 4x CPU: ~5-6.5 s | ESTIMATED; NEEDS LIVE RUN | **At risk (likely fail)** |
| P2 critical-path transfer | <= 500 KB gz total | HTML 0.45 + JS 391.48 + CSS 10.83 + SF1-3 40.29 = **443 KB** (+9.4 KB `forecast.json` in parallel = 452 KB). Third-party map bytes not included | MEASURED (build); SF sizes ESTIMATED from realistic synthetic data | Pass (first-party) |
| P2 JS | <= 350 KB gz | **391.48 KB** gz (1,406.93 KB raw), single chunk | MEASURED (`npm run build`) | **Fail** (+41.5 KB) |
| P2 SF1+SF2+SF3 | <= 120 KB gz | stations.json 23,698 + hubs.json 16,497 + meta.json 94 = **40.3 KB** gz (189,292 / 66,938 / 82 B raw) | ESTIMATED (real station list from call 1, real values from call 2, committed `drive_times.json`; gzip -6) | Pass |
| P3 Recharts off the critical path | lazy, or fits in P2 | Recharts + deps are in the initial chunk; lazy `SiteDetail` takes initial JS to **272.45 KB** gz (-119 KB) | MEASURED (scratch build, see O2) | **Fail now**; fix measured |
| P4 `forecast.json` | <= 150 KB gz; after first paint or when needed | 74,449 B raw, **9,406 B** gz; fetched in parallel with SF1-3 at load (`App.tsx:38`), does not block the map | ESTIMATED (engine output for 87 synthetic stations) | Pass |
| P5 live NRCS, Boise 4 h | ceil(45/40) = 2 requests, <= 4 concurrent, 20 s timeout; label <= 5 s p75 | 2 requests (code + `drive_times.json`); server time for one 40-station batch **5.9 s** (n=1); NRCS does not compress (7.7 KB/station) | Counts ESTIMATED from code; latency MEASURED n=1; NEEDS LIVE RUN | Counts pass; **latency at risk** |
| P6 Refresh | <= 5 s p75; ceil(in-range/40) NRCS + <= 1 Open-Meteo | Calls match the code; NRCS server time alone ~5.9 s per batch | as P5 | Counts pass; latency at risk |
| P7 open a site | <= 1.5 s; SF5 <= 10 KB gz; SF6 <= 60 KB gz | SF5 largest **1,285 B** gz (4,882 B raw); SF6 avg **6,163 B** gz, largest 54,122 B raw | Sizes ESTIMATED (synthetic); time NEEDS LIVE RUN | Sizes pass |
| P8 WASM | <= 400 KB raw, <= 150 KB gz; lazy; once per session | **416,729 B raw**, 101,414 B gz (+ JS glue 9,762 raw / 2,639 gz). Lazy and memoized (`ForecastPanel.tsx:67-69`, `engine.ts:35`) | MEASURED (`sh engine/build-wasm.sh`) | **Raw fails** (+16.7 KB); gz and laziness pass. DECISIONS.md:90 "about 335 KB" is stale |
| P9 model toggle re-blend | <= 100 ms on a mid-range phone; no network | WASM in Node (V8): p50 1.43 ms, p95 5.60 ms, p99 7.19 ms (n=200, warm-up 20); first call after init 16 ms. Refresh path (fromOpenMeteo + blend) p50 3.32 ms, p95 7.38 ms. Phone at 4-6x slower: ~6-45 ms | MEASURED (desktop V8) + ESTIMATED (phone) | Pass |
| P10 build job | p95 <= 30 min; `build_data.py` <= 10 min; `build_forecast.py` <= 10 min; engine build <= 2 min | Actions history, 62 successful runs: p50 3.6, **p95 11.5**, max 23.6 min (created->updated, incl. deploy job). Run 50446750685 (2026-12-19 05:04, history cache miss): Fetch SNOTEL **416 s**, Build forecast **324 s**, Engine tests 13 s, Build engine 15 s. Local clean compile: `cargo test` 16 s, native release 20 s, WASM release 17 s | MEASURED (GitHub API; local) | Pass; `build_data.py` uses 69% of its budget |
| P11 worst-case retry fits P10 | n/a (Q14: no overall deadline required) | Run 50396453480 failed in Fetch SNOTEL after **979 s**. Worst case per NRCS call 4 x 120 + 18 = 498 s; the 12 sequential station-list calls alone could take 99.6 min | MEASURED (one failure) + ESTIMATED | Not a budget per Q14; reported as risk G2 |
| P12 Open-Meteo per day | < 10,000 incl. cache miss | Steady (8 runs, history cached): **4,633**. Each run that refetches history adds **1,849**: 3 extra misses on an 8-run day = 10,180; on an 11-run day like 2026-12-18, 3 misses = 11,224 | ESTIMATED from code x MEASURED weights | **Fail in the cache-miss case** (Q2) |
| P12 per minute | <= 500 weighted | `build_forecast.py:172` "`budget = openmeteo.Budget(per_minute=500)`"; server limit 600 (call 4). A cache-miss run is 23 requests, weight 2,197, with **>= 240 s** of budget waits alone | MEASURED (fake-clock run of `openmeteo.Budget` with the real weights) | Pass |
| P12 per hour | < 5,000 | Max per run 2,197; nothing enforces the hour. 3 cache-miss runs in one hour = 6,591 (2026-12-18 had 5 push runs in 50 min) | ESTIMATED | Pass normally; at risk on failure bursts |
| P13 planned steady state | ~2,800-3,000/day | Code at 8 runs/day: 4,633. Observed cadence: **57 scheduled runs in 27 days**, median gap 10.3 h (GitHub delays and drops `17 */3`), max 4/day, so real quiet days are ~2-4 runs = 2,545-3,241 | MEASURED cadence; ESTIMATED calls | The doc number matches reality only because cron runs are dropped; the code arithmetic does not match it |
| P14 history once per UTC day, ~21/station | | 21.257 per station MEASURED; once per day only when the previous run saved the cache | MEASURED weight | Pass when the cache is saved |
| P15 Open-Meteo from browsers | <= 1 per Refresh with a covered site, <= 1 auto per open when > 6 h old, 0 on load | Matches code (`ForecastPanel.tsx:96-111`); weight 4, on the visitor's IP | ESTIMATED (code) | Pass |
| P16 NRCS per run | <= 60 requests | **50** (12 station lists + 34 data + 4 obs); ~57 MB downloaded per run | Count MEASURED (offline bench with a mocked client); bytes ESTIMATED from calls 2 and 8 | Pass (bytes heavy, see O7) |
| P17 NRCS per visitor | <= ceil(in-range/40) per load and per Refresh | 1-3 requests at 4 h, up to 9 (SLC 8 h, 345 stations); 7.7 KB/station uncompressed = 346 KB (Boise 4 h) to 2.65 MB (SLC 8 h) | ESTIMATED (code + `drive_times.json` + call 3) | Count pass; bytes heavy on mobile |
| P18 Actions cache | one entry per run, <= 50 MB | History 3,671,086 B (gz) + last-good 88 files 4,757,115 B raw (before actions/cache compression) ~= 5-8.5 MB per entry; a new entry every run (`deploy.yml:79` "`key: forecast-${{ github.run_id }}`") | ESTIMATED (offline bench) | Pass |

---

## 2. Cost inventory (Step 2)

There is no database; "query cost" here is upstream calls, bytes, CPU and memory per entry point.

### 2a. Front end: the critical path to the first map with markers

Each step waits for the previous one:

1. `index.html` -> one module script (`web/index.html:12`).
2. JS **391.48 KB gz** + CSS 10.83 KB gz (MEASURED). Per-package split (`web/bench/split.vite.config.ts`, MEASURED, each chunk gzipped on its own):

   | Package | raw KB | gz KB | Needed for the first map? |
   |---|---|---|---|
   | maplibre-gl | 801.65 | 217.61 | yes |
   | react-dom + react + scheduler | 141.74 | 46.39 | yes |
   | recharts | 264.88 | 60.47 | **no** (only `SiteDetail.tsx:2`, `ForecastPanel.tsx:2`) |
   | Recharts' dependencies (lodash 11.44, decimal.js-light 5.48, react-smooth 5.30, d3-* ~24.9, fast-equals 2.55, recharts-scale 2.20, eventemitter3 1.11, others ~2) | ~170 | ~55 | **no** |
   | app code | 35.14 | 12.99 | mostly (SiteDetail and ForecastPanel are not) |

   `App.tsx:3` "`import SiteDetail from "./components/SiteDetail";`" pulls Recharts into the initial chunk; the only dynamic import is the engine (`engine.ts:38`).
3. App mounts and fetches SF1-SF3 (+SF4 in parallel): `App.tsx:33-38`. Nothing else renders until they arrive: `App.tsx:115` "`if (!hub) return <div className="empty">Loading snow data…</div>;`", so the map, and its third-party style request, cannot start before the data JSON lands.
4. `SnowMap` creates the map (`SnowMap.tsx:32`) -> style JSON from a new origin, `SnowMap.tsx:8` "`const STYLE = "https://tiles.openfreemap.org/styles/positron";`" -> sprite, glyphs, vector tiles.
5. Markers are added only in `SnowMap.tsx:41` "`m.on("load", () => {`", which MapLibre fires after the style **and the first full set of tiles** have rendered.
6. Meanwhile, 400 ms after the data arrives, the live NRCS fetch starts (`App.tsx:78-81`): ~346 KB uncompressed for Boise 4 h, competing with the map tiles on a 4G link.

Correctly off the critical path: the WASM engine (only when a covered site opens), series and forecast detail files, Open-Meteo.

### 2b. Network calls per user action

| Action | Same-origin | NRCS (browser) | Open-Meteo (visitor's IP) | Notes |
|---|---|---|---|---|
| A1 load `/` | HTML, JS, CSS, SF1-SF4 (4 JSON, ~50 KB gz) | ceil(in-range/40): Boise 4 h = 2 (~346 KB) | 0 | + OpenFreeMap style/sprite/glyphs/tiles and AWS terrain tiles: NEEDS LIVE RUN |
| A1 with a covered `?site=` | + SF5, SF6, engine JS + WASM (~104 KB gz) | as above | +1 (weight 4) if `built` > 6 h old | |
| A2/A3 hub or slider | 0 | ceil(newly in-range/40); Boise 4 -> 8 h adds 213 stations = 6 requests (~1.6 MB) | 0 | Debounced 400 ms (`App.tsx:79`) |
| A4 metric | 0 | 0 | 0 | |
| A5 open a site | SF5 (~1.3 KB gz), SF6 (~6.2 KB gz avg), WASM once per session | 0 | +1 if > 6 h old | |
| A7 Refresh | 0 | ceil(all in-range/40) (Boise 8 h = 7 requests, ~2 MB) | +1 with a covered site open | Ignored while busy (`App.tsx:129`) |
| A8/A9 model toggles | 0 | 0 | 0 | WASM re-blend 1.4 ms p50 (desktop) |

In-range counts per hub (from `pipeline/data/drive_times.json`, 18 hubs, 833 stations): at 4 h, 15 (McCall, Flagstaff) to 105 (SLC) stations = 1-3 requests; at 8 h, 67 (Sacramento) to 345 (SLC) = 2-9 requests.

### 2c. Scheduled run (per run of `deploy.yml`)

| Step | Calls | Bytes | Time | Grows with |
|---|---|---|---|---|
| NP1 station lists, `build_data.py:31` "`sts = [s for st in states for s in stations(st)]`" | 12, sequential | ~0.4 MB | a few s | states |
| NP2 daily + medians, `build_data.py:30` "`start = wy_start(wy - 1).isoformat()  # last season + this season in one request`"; `build_data.py:36` "`with ThreadPoolExecutor(4) as ex:`" | 34 (841 / 25) | ~56 MB (34 x 1.65 MB) | Fetch SNOTEL step 416 s in CI (run 50446750685) | stations x days since Oct 1 of **last** water year (445 days now, ~730 by September) |
| `build_data.py` CPU | | writes 841 series (3.9 MB) + 3 JSON | **4.5 s**, peak RSS 331 MB (offline bench) | stations |
| NP3 forecast, `build_forecast.py:175-177` | 5 requests x 20 locations, weight **348** | ~4.2 MB JSON (48.7 KB/location) | ~0.3 s server per location | stations |
| NP4 history, `build_forecast.py:183-194` (cache miss only) | 18 requests x 5 locations, weight **1,849** | ~38 MB JSON (439 KB/location) | >= 240 s of budget waits + server time | stations; **the full 62-day window is refetched every UTC day** |
| NP5 obs, `build_forecast.py:98-111` | 4, sequential | ~0.7 MB | ~3.7 s each | stations |
| Python side of `build_forecast.build` | | engine input **38.8 MB** JSON; history cache 3.67 MB gz | 11.8 s (miss) / 3.8 s (hit), peak RSS 593 MB (offline bench with the real engine) | stations |
| NP6 engine `build` | 1 subprocess | out: forecast.json 74 KB, 87 details 4.68 MB | CLI wall 3.0-3.7 s, user 1.5-1.65 s, **peak RSS 379 MB** (3 runs) | ~4.4 MB RSS per station: 260 stations -> 1,131 MB MEASURED; 841 -> ~3.7 GB ESTIMATED |

Engine stages for 87 stations (MEASURED, `engine/tests/perf_bench.rs`, release): parse `BuildInput` 544 ms, `build()` 1,635 ms, serialize 48 ms. At 260 stations: 1,916 / 9,285 / 237 ms (noisy; the CLI's user time scaled only 3.2x, 5.2 s). Cost drivers: the whole raw Open-Meteo history is held as `serde_json::Value` (`publish.rs:39` "`pub history: Option<Value>,`"), and `walk_forward_all` recomputes `day_stats` for each of the 10 configs (`publish.rs:264-266`; `eval.rs:58` "`let contrib: Vec<BTreeMap<i64, Skill>> = stations.iter().map(day_stats).collect();`"). Neither matters at 87 stations.

Browser hot paths (MEASURED, `web/bench/client.bench.ts`, desktop V8): `fetchLive` with a mocked fetch returning the real 40-station body re-keyed: 45 stations mean 11.1 ms, 345 stations mean 103 ms (includes the mock's own `JSON.stringify`; `JSON.parse` of the 2.7 MB body alone is 8.2 ms p50); 40.6 ms of it is 193,974 `parseStamp` calls. App's `merged` + `reachable` recompute for 841 stations: mean 2.3 ms, p99 6.1 ms.

### 2d. Open-Meteo per day (Action IP)

| Scenario | Runs | Forecast | History | Total | Label |
|---|---|---|---|---|---|
| Code as designed | 8 scheduled | 2,784 | 1,849 | **4,633** | ESTIMATED (code x MEASURED weights) |
| Observed scheduled cadence, no pushes | 2-4 | 696-1,392 | 1,849 | 2,545-3,241 | MEASURED cadence (27 days) |
| Push-heavy day like 2026-12-18 | 11 (2 failed) | 3,828 | 1,849 | 5,677 | MEASURED run count |
| + each run after a job that failed after the history fetch (no cache saved) | | | +1,849 each | 8-run day + 3 misses = 10,180; 11-run day + 3 misses = 11,224 | ESTIMATED; **over the Q2 budget** |
| Retries | | | | Each retry re-weighs into `Budget` (`openmeteo.py:103` "`budget.wait_for(weight)`") and probably counts at Open-Meteo | NEEDS LIVE RUN |

Flags: **work done every run that could be done once a day** (NP4 full-window refetch on every cache miss, NP2 last season + medians every 3 h, NP1 12 lists that could be 1); **unbounded response assembly** (every response read whole, no size cap); fan-out over lists is batched everywhere (good).

---

## 3. Guardrail audit (Step 3)

| Guardrail | Where | Status | Proposed change (not implemented) |
|---|---|---|---|
| G1 Timeout, NRCS (pipeline) | `snotel_api.py:14` "`def get_json(url, timeout=120, tries=4):`" | Present, but urllib's timeout is per blocking socket operation, so a server that trickles bytes is not bounded in total | Per-call wall deadline, or accept (Q14) |
| G2 Overall job deadline | `deploy.yml:22` "`timeout-minutes: 45`" only | Worst case per NRCS call 498 s; CI run 50396453480 died in Fetch SNOTEL after 979 s. Q14: not required | Optional `--deadline` that skips optional work (history) after N minutes |
| G3 Timeout, Open-Meteo (pipeline) | `openmeteo.py:97` "`def get(url, query, budget, tries=4, backoff=5.0, timeout=120, ...`" | Present (same per-operation caveat); worst case ~725 s per batch x 23 batches | as G2 |
| G4 Timeout, engine | `build_forecast.py:64` `timeout=60`; `build_forecast.py:217-218` `timeout=600` | Present, but `TimeoutExpired` from `:217-218` is not caught, so the step fails (against Q6) | Catch it and call `fallback()` (fixer item; correctness) |
| G5 Timeout, browser NRCS and Open-Meteo | `live.ts:122` "`signal: AbortSignal.timeout(TIMEOUT_MS)`"; `forecast.ts:141` | Present (also covers the body read) | none |
| G6 Timeout, browser static JSON and WASM | `App.tsx:33`, `SiteDetail.tsx:29`, `ForecastPanel.tsx:60`, `engine.ts:243-244` | **MISSING** (browser defaults, minutes) | `AbortSignal.timeout(15_000)` on the JSON fetches; low priority on Pages |
| G7 Retry with backoff + jitter, NRCS | `snotel_api.py:23` "`time.sleep(3 * (i + 1))`" | Linear 3/6/9 s, **no jitter**, and 4xx is retried too | Exponential backoff with jitter; do not retry 400/404 |
| G8 Retry, Open-Meteo | `openmeteo.py:111-118` | Exponential 5/15/45 s, 429 waits +60 s, stops on "daily"; **no jitter** | Add jitter (one client, low value) |
| G9 Circuit breaker | Open-Meteo: `openmeteo.py:137-140` stops after a "daily" error. NRCS: `Executor.map` cancels queued batches after the first failure | Partial. MEASURED offline: with NRCS refusing every request, `build_data` made 36 requests for 34 batches before failing (sleeps mocked) | none needed |
| G10 Concurrency, pipeline | `build_data.py:36` 4 threads; Open-Meteo sequential | Present | none |
| G11 Concurrency, browser | `live.ts:7` "`const PARALLEL = 4;`"; Refresh guarded by `busy` (`App.tsx:129`) | Present per call; a range change while a fetch is pending starts a second `loadLive` with its own 4 workers (8 concurrent to NRCS) | Share one queue across calls (low priority) |
| G12 Rate budget per minute | `build_forecast.py:172` | Present (500 vs server 600) | none |
| G13 Daily and hourly cap, Open-Meteo | none | **MISSING**; Q2 requires < 10,000/day in the cache-miss case | O1 (always save the cache) and O3 (incremental history) remove the multiplier; optionally persist a per-UTC-day counter in the cache and skip history when the day would pass ~8,000 |
| G14 Usage telemetry | Budget total logged (`build_forecast.py:199-200`) | Partial: Open-Meteo returns `X-RateLimit-Cost` / `X-RateLimit-Remaining` (calls 4-5), unread | Log them per request (behavior-neutral) |
| G15 Payload size bounds | `snotel_api.py:19` `json.load(r)`; `openmeteo.py:106`; `live.ts:124` `r.json()`; engine `hourly.rs:135` "`let n = ((times.last().unwrap() - t0) / HOUR + 1) as usize;`" then `hourly.rs:141` "`let mut out = vec![None; n];`" | **MISSING** everywhere; the engine sizes allocations from the response's time span (huge, or wrapped negative), in the Action and in the browser | Cap `n` (e.g. 70 days x 24 for history, 10 days x 24 for forecast) and reject non-increasing times; cap pipeline reads (e.g. 64 MB) |
| G16 Memory growth with scope | `publish.rs:39` raw `Value` per station | 379 MB at 87 stations; ~3.7 GB ESTIMATED at 841 | Only if `FORECAST_STATES` grows: typed parsing or per-station processing |
| G17 Caching, Action | `deploy.yml:76-80` | Restores the newest `forecast-*`; **saved only if the job succeeds**, so any failure in or after "Build forecast" forces a full history refetch on the next run | O1 |
| G18 Caching, browser | No cache-busting on `data/*`, `engine/*`; `engine.ts:35` memoizes a failed load for the session | Freshness depends on Pages headers: NEEDS LIVE RUN (ASSUMED `max-age=600`) | Version `engine/*` URLs (correctness, not perf) |
| G19 Slow upstream, browser | NRCS: up to 3 rounds x 20 s = 60 s of "Getting live readings…" at SLC 8 h. A failed style leaves no markers (`SnowMap.tsx:41` only) | ESTIMATED | `m.on("error")` handler (inventory NB4) |

Cache safety: tenant isolation does not apply (no users, no auth). The Actions cache is trusted and single-writer; the browser's `requested` set and `live` map are per tab. Both safe.

---

## 4. Ranked optimization opportunities

| # | Opportunity | Expected gain | Risk | Where | User-visible |
|---|---|---|---|---|---|
| O1 | Save the forecast cache even when the job fails: `actions/cache/restore` before "Build forecast", `actions/cache/save` with `if: always()` right after it | Removes the +1,849-calls-per-failed-run multiplier; worst day ~4,633 + 348 per extra push run, inside Q2 (ESTIMATED) | Low (a cancelled run may save a partial cache, which the code already tolerates) | `.github/workflows/deploy.yml:76-80` "`key: forecast-${{ github.run_id }}`" | No |
| O2 | Lazy-load `SiteDetail` (with Recharts and `ForecastPanel`) via `React.lazy` + `Suspense`, and prefetch the chunk after the map's `load` | Initial JS **391.48 -> 272.45 KB gz** (-119 KB, -30%; raw 1,407 -> 966 KB), MEASURED in a scratch build; ~0.6 s less at 1.6 Mbps (ESTIMATED). Brings P2 JS and P3 into budget | Low. Without prefetch, the first site open (and `?site=` deep links) waits for a 118 KB gz chunk | `web/src/App.tsx:3` "`import SiteDetail from "./components/SiteDetail";`"; render at `App.tsx:166` | Only a brief "Loading…" if not prefetched; none with prefetch |
| O3 | Incremental verification history: keep per-day history in the cache, fetch only the missing days (any span up to 14 days costs the same as 1) and trim to the window; full fetch only when the cache is absent | History **1,849 -> ~418 calls/day** (87 x 4.8); daily total 4,633 -> ~3,200 at 8 runs (ESTIMATED from MEASURED weights) | Medium: the cache becomes merge state; assumes Previous Runs values for past days never change (NEEDS LIVE check); DECISIONS calls the cache "a rate-limit memo, not state" (still true if a cold cache rebuilds the same result) | `pipeline/build_forecast.py:183-198`, `:68-71` (`history_window`) | No |
| O4 | Strip the WASM name section: add `--remove-name-section --remove-producers-section` to wasm-bindgen | **416,729 -> 231,426 B raw** (-44%), gz 101,414 -> 87,315 (-14%); Node compile 16.8 -> 6.6 ms. MEASURED. `opt-level = "z"` + `panic = "abort"` adds nothing (231,713 raw / 85,707 gz) | Low: WASM panics lose function names in console traces | `engine/build-wasm.sh:8` "`wasm-bindgen --target web --no-typescript --out-dir ../web/public/engine \`" | No |
| O5 | `<link rel="preconnect" href="https://tiles.openfreemap.org" crossorigin>` and `<link rel="preload" as="fetch" crossorigin href="./data/stations.json">` (+ hubs, meta) in `index.html` | Moves a connection setup (~3 RTT) off the style request and lets the data JSON download alongside the JS: ~0.3-0.9 s on 4G (ESTIMATED) | Low | `web/index.html:4-12` | No |
| O6 | Add the `sites` and `hub` layers on `style.load` instead of `load` (hillshade can stay on `load`) | Markers appear without waiting for every basemap tile: ~0.5-2 s on 4G (ESTIMATED; NEEDS LIVE RUN) | Low-medium | `web/src/components/SnowMap.tsx:41` "`m.on("load", () => {`" | Transient only: markers may draw before the basemap finishes. Needs user OK under Q13 |
| O7 | NRCS daily fetch: cache last season + medians once per UTC day; each run fetch only recent days (e.g. the last 30) and merge | Per run ~56 MB -> a few MB. One 25-station batch: 1.65 MB / 21.7 s at 445 days with medians vs 73 KB / 6.9 s at 14 days (MEASURED, n=1). Fetch SNOTEL 416 s -> ~1-2 min (ESTIMATED) | Medium: NRCS revisions to older days are picked up only by the daily full refresh; more pipeline state | `pipeline/build_data.py:30`, `:36-39` | No (with a daily full refresh) |
| O8 | One station-list request (`*:*:SNTL`, filtered to `WESTERN_STATES`) instead of 12 | -11 NRCS requests per run (-88/day at 8 runs); call 1 returned all 919 stations in 4.9 s | Low (Alaska filtered out) | `pipeline/build_data.py:31`; `pipeline/snotel_api.py:26-31` | No |
| O9 | Read and log `X-RateLimit-Cost` / `X-RateLimit-Remaining`; persist a per-UTC-day weight counter in the cache and skip history when the day would pass a cap | Turns Q2 from arithmetic into a measured, enforced guard | Low | `pipeline/openmeteo.py:105-107` | No |
| O10 | Trim the browser live window from "4 days ago, 00:00" (4-5 days) to ~84 h | ~30-45% fewer NRCS bytes per visitor (7.7 KB/station uncompressed, MEASURED), probably less server time | Medium: a station whose last reading is 3.5-5 days old no longer gets a live value (keeps the snapshot) | `web/src/live.ts:112` "``const begin = `${ymd(new Date(now.getTime() - 4 * 24 * HOUR))} 00:00`;``" | Edge cases only; needs user OK |
| O11 | Parse each NRCS timestamp once in `summarize` / `lastStamp` | ~40 ms of ~100 ms main-thread work at 345 stations on desktop (MEASURED); ~150 ms on a phone (ESTIMATED) | Low | `web/src/live.ts:47`, `:55` | No |
| O12 | Engine: typed history parsing or per-station processing; compute `day_stats` once for all 10 configs | 379 MB / 1.6 s at 87 stations are fine; matters only if the forecast expands west (~3.7 GB ESTIMATED at 841) | Medium | `engine/src/publish.rs:39`, `:264-266`; `engine/src/eval.rs:58` | No |

Not recommended without the user (behavior changes): fewer forecast runs per day; dropping the 3 wind variables (60% of NP3 weight); a shorter grading window (62 -> 56 days would cut history weight ~10%).

---

## 5. Needs live run

1. P1 first map with markers, and P5/P6 live-label timing, on throttled mobile (5 cold runs, p75).
2. Third-party map bytes and requests at first render (OpenFreeMap style, sprite, glyphs, tiles; AWS terrain).
3. NRCS hourly latency distribution for 40-station batches (n >= 5), and whether 20-station batches finish sooner end to end.
4. GitHub Pages headers: `Cache-Control`, `Content-Encoding` (gzip vs br), `Content-Type: application/wasm` for `/snow/`, `assets/*.js`, `data/*.json`, `engine/*`.
5. Full pipeline run (Phase 5): real sizes of SF1-SF6, the real "~N calls this run" for cache miss and cache hit, wall time per step, peak RSS.
6. Whether Open-Meteo counts failed or timed-out requests against the daily limit, and whether Previous Runs values for past days are stable (precondition for O3).

## 6. Bench files and recipe for the live step (Steps 4-5)

Bench files (untracked in the worktree; copies under `perf/files/`):

- `engine/tests/perf_bench.rs`: `#[ignore]` integration bench; N-station engine input from the Galena fixtures, stage timings, browser-path timings; writes `engine-input.json` and the output for the CLI and pipeline benches. `cargo fmt` clean; `cargo test --locked` unaffected (2 ignored).
- `pipeline/bench/bench_pipeline.py`: offline `build_data.build` (mocked NRCS answering with a real recorded body) and `build_forecast.build` (cache miss then hit, real engine), plus a fake-clock `Budget` simulation.
- `web/bench/split.vite.config.ts`: production config with one chunk per npm package.
- `web/bench/engine.bench.mjs`: real WASM in Node: compile, init, blend and Refresh path p50/p95/p99.
- `web/bench/client.bench.ts`: `vitest bench` for `fetchLive` and App's merge/rank on realistic sizes. Not picked up by `npm test` (53 passed with the WASM built). Type-checks except the Node APIs (`node:fs`, `process`), like `src/engine.node.test.ts`, which `tsconfig.json` excludes for the same reason; `npx tsc -b` clean.

```sh
# 0. Tools (already installed in this container): rustup target add wasm32-unknown-unknown;
#    cargo install wasm-bindgen-cli --version 0.2.130 --locked
cd /workspace/snow/.claude/worktrees/agent-a8a1ebfc457b55936
cargo build --release --locked --manifest-path engine/Cargo.toml && sh engine/build-wasm.sh
# 1. Pipeline, live, timed (the approved single full run). Record wall time and peak RSS of each step.
python3 - <<'EOF'
import resource, subprocess, time
for cmd in (["python3", "pipeline/build_data.py"],
            ["python3", "pipeline/build_forecast.py", "--cache", "/tmp/fc-cache"],   # cache miss
            ["python3", "pipeline/build_forecast.py", "--cache", "/tmp/fc-cache"]):  # cache hit
    t = time.perf_counter(); r = subprocess.run(cmd)
    print(cmd[1], r.returncode, f"{time.perf_counter() - t:.0f} s",
          f"maxrss {resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024:.0f} MB")
EOF
#    Read "~N calls this run" from build_forecast's stderr (expect ~2,197 on the miss, ~348 on the hit).
# 2. Real payload sizes vs P2/P4/P7:
(cd web/public/data && for f in stations hubs meta forecast; do echo $f $(wc -c <$f.json) $(gzip -6c $f.json | wc -c); done)
#    plus gzip -6c of the largest file in web/public/data/series and web/public/data/forecast
# 3. Build and serve: (cd web && npm run build && npx vite preview --port 4173 --strictPort)
# 4. Browser timing (Playwright, Chromium, cold cache, 5 runs per scenario; report p50/p75):
#    CDP Network.emulateNetworkConditions {latency: 150, downloadThroughput: 204800, uploadThroughput: 96000}
#    and Emulation.setCPUThrottlingRate {rate: 4}.
#    a) P1: t_markers ~= time of the first request to s3.amazonaws.com/elevation-tiles-prod (issued in the same
#       `load` handler that adds the markers, SnowMap.tsx:41-50). Also record bytes per origin (third-party part of P2).
#    b) P5: time until the text "Live hourly readings" appears; count and bytes of wcc.sc.egov.usda.gov responses
#       (expect 2 for Boise 4 h).
#    c) Per action: hub Boise -> SLC; slider 4 -> 8 h; Refresh; open ?site=490:ID:SNTL (expect the series file,
#       forecast/490_ID.json, engine JS + WASM once; Open-Meteo only if the build is > 6 h old); turn GFS and ICON
#       off (expect 0 requests; time click -> chip shows "off", P9); Refresh with the site open (expect exactly 1
#       api.open-meteo.com request, P6/P15).
#    Upstream cost per pass: ~2 NRCS per page load (Boise 4 h) and ~3 Open-Meteo (weight 4 each).
# 5. Offline benches (rerun after fixes; no network):
SNOW_BENCH_STATIONS=87 SNOW_BENCH_OUT=/tmp/bench cargo test --release --locked --manifest-path engine/Cargo.toml --test perf_bench -- --ignored --nocapture
(cd web && node bench/engine.bench.mjs)                       # optional arg: another engine dir, e.g. a stripped build
(cd web && npx vite build --config bench/split.vite.config.ts --outDir /tmp/split --emptyOutDir)
python3 pipeline/bench/bench_pipeline.py --stations <stations_all.json> --daily <daily25.json> \
  --engine-input /tmp/bench/engine-input.json --engine engine/target/release/snow-engine --work /tmp/pipe
(cd web && BENCH_HOURLY=<hourly40.json> BENCH_STATIONS=/tmp/pipe/data/stations.json \
  BENCH_FORECAST=/tmp/pipe/data/forecast.json npx vitest bench --run bench/client.bench.ts)
#    stations_all.json, daily25.json and hourly40.json are single live NRCS responses (calls 1-3); copies are in
#    /tmp/claude-0/s/175441356484/scratchpad/live/ (may be cleared; re-record with 3 calls if so).
```

CI guards to propose in Step 5 (deterministic, main CI path): initial JS gz <= 350 KB and WASM raw <= 400 KB, read
from `dist/` and `public/engine/`; Open-Meteo weight per run (`sum(query_weight)` for 87 stations: forecast <= 350,
history <= 1,850) and NRCS requests per run <= 60 through a mocked client (as in `bench_pipeline.py`). Fail-first:
add a forecast variable or drop `--remove-name-section`, show the failure, revert, show the pass. Latency checks go in
a separate benchmark job.

## 7. Top risks to fix first (each a single checkable claim)

1. A job that fails in or after "Build forecast" saves no cache, so the next run refetches 1,849 calls of history; three such runs in a UTC day push Open-Meteo use over 10,000 (`deploy.yml:76-80`). Fix: O1, then O3.
2. Initial JS is 391.48 KB gz, over the 350 KB budget, because Recharts ships in the first chunk (`App.tsx:3`); with `SiteDetail` lazy it measures 272.45 KB. Fix: O2.
3. First map with markers on 4G is likely over 3 s: four sequential network phases, and markers wait for MapLibre's `load` (`App.tsx:115`, `SnowMap.tsx:41`). Fix: O2 + O5 (+ O6 with the user's OK); confirm live.
4. The WASM is 416,729 B raw, over the 400 KB budget; 185,185 B of it is the debug `name` section. Fix: O4.
5. No response is size-bounded; the engine allocates `vec![None; n]` from the response's time span (`hourly.rs:135-141`), in the Action and in the browser. Fix: G15.
6. `build_data.py` downloads ~56 MB from NRCS per run (last season + medians every 3 h) and took 416 s in CI; one failing run took 979 s. Fix: O7, O8 (optional G2 deadline).

Recommended reviewers before shipping fixes: the repo owner for O3/O7 (cache semantics) and O6/O10 (visible edge cases).

# Static / offline performance review: Snow Within Reach (whole app), loop 2

- Agent C (performance, static). Skill: verify-performance-impact, Steps 2 and 3 only. Steps 4-5 (live measurement,
  CI guards) come later and run on their own; the recipe is in section 6.
- Pinned SHA `0e1bc12840eb35e659e291c4350315318ba74b0e`. This re-measures the loop-1 fixes (`git diff 46ea647..0e1bc12`)
  against the loop-1 baseline in `perf/static.md`. This session did not write the product code or the fixes.
- **A/B on the same machine, same hour.** A second worktree at `46ea647` (loop 1) was built and benchmarked next
  to `0e1bc12` with the same inputs, so "before" and "after" below are not loop-1 numbers taken on a busier machine.
- No product code changed. `git status`: only untracked bench files (section 6) and a `web/node_modules` symlink.
  Bench files are copied to `perf/files-loop2/` with their repo-relative paths.
- **Live calls used: 0 of 20.** Every upstream body used below is one of the loop-1 recordings (NRCS calls 1-3 and
  8, Open-Meteo calls 4-5 in `static.md`), replayed offline.

## Labels and environment

- **MEASURED**: run in this container (Linux, 4 vCPU shared with other agents, load average 1.3-3.8 during the
  runs; Node 22.23, Python 3.13 locally vs 3.12 in CI, Rust 1.97, wasm-bindgen 0.2.130 = Cargo.lock; gzip -6 unless
  stated). Desktop CPU, not a phone.
- **ESTIMATED**: arithmetic from code plus measured inputs, with the reasoning.
- **NEEDS LIVE RUN**: only a live browser or Actions run can settle it (section 5).

---

## 1. Budget table, before (loop 1, `46ea647`) and after (`0e1bc12`)

| Budget | Target | Before | After | Label (after) | Verdict |
|---|---|---|---|---|---|
| P1 first map with markers, 4G | <= 3 s p75 | ~5-6.5 s | **~4.4-5.4 s.** JS -118 KB gz (~-0.6 s at 1.6 Mbps); data JSON now preloaded alongside the JS and the tile host preconnected (`web/index.html:10-14`), so the data phase no longer waits for the JS. Markers still wait for MapLibre `load` (`SnowMap.tsx:41` "`m.on("load", () => {`"); NRCS live (~346 KB) starts 400 ms after the data and the detail chunk (118.6 KB gz) 2 s after it, both during tile loading | ESTIMATED; NEEDS LIVE RUN | **Still at risk** |
| P2 critical-path transfer | <= 500 KB gz | 443 KB | HTML 613 + JS 272,967 + CSS 10,785 + SF1-3 40,289 = **324,654 B** (Vite's report: 0.60 + 273.95 + 10.83 kB + data) | MEASURED (build); SF sizes from the offline pipeline bench (real station list, re-keyed real values) | Pass |
| P2 JS | <= 350 KB gz | 391.48 KB **fail** | **272,967 B gz** (970,807 raw), one entry chunk; split build: maplibre-gl 216,636 + react-dom 41,627 + react 2,949 + scheduler 1,809 + app 10,025 | MEASURED (`npm run build`; `bench/split.vite.config.ts`) | **Pass** (77.5 KB headroom) |
| P2 SF1+SF2+SF3 | <= 120 KB gz | 40.3 KB | stations 23,698 + hubs 16,497 + meta 94 = **40,289 B** | ESTIMATED (offline bench, unchanged output) | Pass |
| P3 Recharts off the critical path | lazy | in initial chunk **fail** | `SiteDetail-*.js` 437,713 raw / **118,576 gz** holds Recharts and deps (`recharts-wrapper`, lodash: 0 hits in the entry chunk, 1-2 in SiteDetail); entry statically imports only react, react-dom, scheduler, maplibre-gl | MEASURED (build + split build imports) | **Pass** |
| P4 `forecast.json` | <= 150 KB gz | 9.4 KB | 73,992 raw / **9,266 gz**; fetched in parallel at mount, not preloaded, not blocking the map | ESTIMATED (engine output, synthetic history) | Pass |
| P5 live NRCS, Boise 4 h | ceil(45/40) = 2; <= 4 concurrent; 20 s; label <= 5 s p75 | counts pass, latency at risk | Counts unchanged. New: stations that failed wait 60 s before a range change re-asks (`App.tsx:20` "`const FAILED_BACKOFF_MS = 60_000;`"). Server time per 40-station batch 5.9 s (loop-1 call 3, n=1) | Counts ESTIMATED (code); latency NEEDS LIVE RUN | Counts pass; **latency at risk** |
| P6 Refresh | <= 5 s p75; ceil(in-range/40) NRCS + <= 1 Open-Meteo | as P5 | Fewer calls: Refresh skips stations fetched in the last 60 s (`App.tsx:18` "`const REFRESH_COOLDOWN_MS = 60_000;`"); Open-Meteo reuses a run fetched within 60 s and keeps one request in flight (`ForecastPanel.tsx:38`, `:118` "`if (inFlight.current?.t === t) return;`") | ESTIMATED (code); NEEDS LIVE RUN | Counts pass; latency at risk |
| P7 open a site | <= 1.5 s; SF5 <= 10 KB; SF6 <= 60 KB gz | sizes pass | SF5 largest 4,882 / **1,285 gz**; SF6 avg **6,085 gz**, largest 54,118 raw. New on this path: the detail chunk (118,576 gz). Prefetched 2 s after the data (`App.tsx:88`), so a click after that is free; a `?site=` deep link or a click in the first 2 s waits for it (~0.6 s at 1.6 Mbps) | Sizes ESTIMATED; chunk MEASURED; time NEEDS LIVE RUN | Sizes pass; **deep-link time at risk** |
| P8 WASM | <= 400 KB raw, <= 150 KB gz; lazy; once | 416,729 raw **fail** | **233,395 raw / 88,146 gz** (+ glue 9,965 / 2,752); `--remove-name-section --remove-producers-section` (`engine/build-wasm.sh:10`). Still lazy and memoized (`engine.ts` `loading ??=`) | MEASURED (`sh engine/build-wasm.sh`) | **Pass** |
| P9 model toggle re-blend | <= 100 ms phone | p50 1.43 ms | Same machine A/B, n=200, warm-up 20: toggle p50 **0.79** / p95 1.18 / p99 1.76 ms (before 0.79 / 1.12 / 1.98); Refresh path (fromOpenMeteo + blend) 2.06 / 2.29 / 2.41 ms (before 1.95 / 2.31 / 2.73); first blend after init 7.6 ms (before 8.0). Phone at 4-6x: ~3-15 ms | MEASURED (Node V8) + ESTIMATED (phone) | Pass; the new axis checks cost nothing measurable |
| P10 build job | p95 <= 30 min; data <= 10; forecast <= 10; engine <= 2 | p95 11.5 min | Forecast step now held to `STEP_SECONDS = 10 * 60` (`build_forecast.py:49`) + engine time `max(60, min(600, time_left))` (`:289`), backstop `timeout-minutes: 20` (`deploy.yml:94`); loop-1 cache-miss CI run took 324 s. Fetch SNOTEL unchanged (416 s in CI). New CI test steps: pipeline tests 8.4 s, `npm test` 6.7 s, `cargo test` 17.6 s (warm deps) | MEASURED (local) + ESTIMATED; NEEDS LIVE RUN for a CI run of this SHA | Pass |
| P11 worst-case retry fits P10 | n/a (Q14) | 979 s failed run | Forecast step bounded (~11 min worst, below). Fetch SNOTEL still has no overall deadline: 12 sequential station lists x 498 s worst = 99.6 min > 45-min job limit (Q14 accepts) | ESTIMATED | Unchanged for build_data; forecast fixed |
| P12 Open-Meteo per day | < 10,000 incl. cache miss | 8-run day + 3 misses = 10,180 **fail** | Normal 8 runs **4,633**; 11 runs 5,677; cold first run 4,633; cache lost twice 8,332; 8 cold runs 9,586; 40 push runs 7,925 (ledger cap). **Fails only in two cache-failure cases:** 11 runs all cold **13,181**; every cache save failing while restores work **17,579** (8 runs) / **24,171** (11 runs) | MEASURED (offline simulation through the real `build_forecast.build()`, counting fake, virtual clock; `pipeline/bench/bench_calls_day.py`) | **Pass in the designed cases; fail in two rare ones (R1)** |
| P12 per minute | <= 500 | pass | `Budget(per_minute=500, ...)` (`build_forecast.py:219`); worst minute <= 500 (`test_rolling_minute_and_hour`) | MEASURED (offline) | Pass |
| P12 per hour | < 5,000 | at risk on bursts | With the ledger working, history runs at most twice a day (`HISTORY_TRIES_PER_DAY = 2`, `:53`), so <= ~4,400/h. In the save-failure case 3 history runs in an hour = 6,591; Open-Meteo's "hourly" reply now stops the run at once (`openmeteo.py` `stop=True`) | ESTIMATED from MEASURED per-run weights | Pass normally |
| P13 planned steady state | ~2,800-3,000/day | code 4,633 | Docstring now says ~4,600 (`build_forecast.py:21-24`); code 4,633 at 8 runs | MEASURED (simulation) | Docs match code |
| P14 history once per UTC day | | pass when cache saved | Pass while saves work: 18 history requests a day in scenario A. Each lost save makes the next run refetch (scenario F: +1,850) | MEASURED (simulation) | Pass |
| P15 Open-Meteo from browsers | <= 1 per Refresh, <= 1 auto per open | pass | Improved: auto refresh reuses a run fetched in the last hour (`ForecastPanel.tsx:36` "`const REUSE_ON_OPEN_MS = 3600_000;`"), per-session `runs` map (`:47`), one in flight | ESTIMATED (code) | Pass |
| P16 NRCS per run | <= 60 | 50 | **50** (12 station lists + 34 data + 4 obs); unchanged bytes ~56 MB/run | MEASURED (offline bench, mocked client) | Pass (bytes heavy, O7) |
| P17 NRCS per visitor | <= ceil(in-range/40) | pass | Unchanged per load; repeats on Refresh and range changes now cut by the 60 s cooldown and failure backoff | ESTIMATED (code) | Pass |
| P18 Actions cache | <= 50 MB per entry | 5-8.5 MB | **8,386,821 B** measured offline (history 3,671,086 gz + last-good 88 files + ledger 55 B); the previous day's history is now kept too, so up to ~12.1 MB raw. One entry per run **attempt**, saved even when the job fails (`deploy.yml:99`, `:103`) | MEASURED (bench cache dir) + ESTIMATED | Pass |

---

## 2. Cost inventory (Step 2): what changed, and what the new validation costs

There is no database. "Query cost" is upstream calls, bytes, CPU and memory per entry point.

### 2a. Front end critical path, now

1. `index.html` starts four things at once: the entry module (273 KB gz), the CSS, the three snapshot files
   (`<link rel="preload" href="./data/stations.json" as="fetch" crossorigin />`, `index.html:12-14`) and
   connections to `tiles.openfreemap.org` and `wcc.sc.egov.usda.gov` (`:10-11`). `getJson` fetches the same URLs
   with default `fetch` options (CORS, same-origin credentials), which should match the `crossorigin` preloads, so
   no second download is expected. NEEDS LIVE RUN: confirm one request per file and no "preloaded but not used"
   warning.
2. App mounts; the data is usually already in, so `SnowMap` starts at once; style, sprite, glyphs and tiles follow
   on a warm connection.
3. Markers still appear only on `load` (`SnowMap.tsx:41`). O6 (add them on `style.load`) is still open and needs the
   user's OK under Q13.
4. Two transfers now overlap the tile download on a slow link: live NRCS 400 ms after the data (~346 KB at Boise 4 h,
   unchanged) and the **detail-chunk prefetch 2 s after the data** (`App.tsx:88`
   "`const id = setTimeout(() => void loadSiteDetail().catch(() => {}), 2000);`"), 118.6 KB gz on every visit. On a
   desktop link that is invisible. On 4G, where the first map takes ~4-5 s, the prefetch lands inside the first-map
   window (see O13).

Off the critical path: WASM and glue (90.9 KB gz on the first covered site), series and forecast details,
Open-Meteo, Recharts.

### 2b. Network calls per user action (after)

| Action | Same-origin | NRCS (browser) | Open-Meteo (visitor's IP) | Change vs loop 1 |
|---|---|---|---|---|
| A1 load `/` | HTML, JS, CSS, SF1-3 (preloaded), SF4; **+ detail chunk at +2 s (118.6 KB gz)** | ceil(in-range/40): Boise 4 h = 2 | 0 | +1 request, +118.6 KB gz per visit |
| A1 with a covered `?site=` | + detail chunk at once, SF5, SF6, engine JS + WASM (90.9 KB gz) | as above | +1 (weight 4) if `built` > 6 h old and no run fetched this session in the last hour | Detail chunk now on this path |
| A2/A3 hub or slider | 0 | ceil(newly in-range/40), skipping stations that failed < 60 s ago | 0 | Fewer re-asks during an outage |
| A5 open a site | SF5, SF6, WASM once per session; chunk if not yet prefetched | 0 | +1 if > 6 h old and not reused | Reuse within 1 h |
| A7 Refresh | 0 | ceil(stations older than 60 s or failed / 40) | +1 with a covered site open, unless a run was fetched < 60 s ago or one is in flight | Fewer repeats |
| A8/A9 toggles | 0 | 0 | 0 | none |

Concurrency (G11) is unchanged: each `loadLive` call runs its own 4 workers (`live.ts:7` "`const PARALLEL = 4;`"),
so a range change while an earlier fetch is pending can still have 8 requests open to NRCS.

### 2c. Browser hot paths, same-machine A/B (MEASURED, `web/bench/client.bench.ts`, vitest bench, desktop V8)

| Path | Before (mean) | After (mean) | Note |
|---|---|---|---|
| `fetchLive`, 45 stations (mocked fetch, real 40-station body re-keyed) | 6.05 ms | 5.33 ms | New shape check `isStations` (`live.ts:158`) walks every point; the `parseStamp` cache (`live.ts:36`) more than pays for it |
| `fetchLive`, 345 stations (SLC 8 h) | 62.0 ms (p99 82.5) | 55.5 ms (p99 77.9) | 10 samples each; noisy |
| App `merged` + `reachable`, 841 stations | 1.26 ms | 1.31 ms | unchanged within noise |

### 2d. Scheduled run (per run of `deploy.yml`), what the new validation costs

Same-machine A/B, MEASURED, offline bench (`pipeline/bench/bench_pipeline.py`; NRCS mocked with the real recorded
25-station body re-keyed to every batch and parsed the way each version parses it; real engine; Open-Meteo payloads
from the engine bench input; 841 stations, 87 forecast):

| Step | Before | After | Delta |
|---|---|---|---|
| `build_data.build` (validation, `clean_values`, `guards.loads`) | 2.9 s, RSS 328 MB | 3.4 s, RSS 332 MB | +0.5 s |
| `build_forecast.build`, cache miss (`scrub`, ledger, real engine) | 9.8 s, RSS 366 MB | 11.0 s, RSS 431 MB | +1.2 s, +65 MB (scrub keeps a second copy of the parsed responses until `_build` returns) |
| `build_forecast.build`, cache hit | 2.4 s, RSS 601 MB | 3.0 s, RSS 625 MB | +0.6 s |
| Engine CLI, 87 stations, same 38,753,152 B input (3 runs) | wall 1.28-1.36 s, user 1.02-1.07 s, RSS 379-380 MB | wall 1.52-1.64 s, user 1.27-1.32 s, RSS 379-380 MB | +0.3 s (+24%) |
| Engine CLI, 260 stations, 115,815,221 B input (2 runs) | wall 3.92-3.98 s, RSS 1,131 MB | wall 4.78-4.92 s, RSS 1,131 MB | +0.9 s, linear |
| Engine stages, 87 stations (perf_bench, 2 runs) | parse `BuildInput` 289-292 ms; `build()` 864-900 ms | `parse_input` 609-611 ms (of which `sanitize_json` 193-204 ms); `build()` 747-772 ms | parse +320 ms; build unchanged |

The bench feeds Open-Meteo bodies as already-parsed objects, so the new `guards.loads` cost on them is measured
separately (MEASURED, `pipeline/bench/bench_parse.py`, median of 7 on the loop-1 recordings):

| Body | Bytes | `json.loads` | `guards.loads` | `read_body` | `scrub` |
|---|---|---|---|---|---|
| NRCS daily, 25 stations, 445 days + medians | 1,646,595 | 14.2 ms | 15.8 ms (1.11x) | 0.36 ms | 25.0 ms |
| Open-Meteo Previous Runs, 1 location, 62 days | 438,751 | 3.0 ms | 5.9 ms (1.96x) | 0.02 ms | 11.9 ms |
| Open-Meteo forecast, 1 location | 48,661 | 0.4 ms | 0.7 ms (2.04x) | 0.00 ms | 1.4 ms |
| NRCS obs, 25 stations, 63 days | 177,754 | 1.1 ms | 1.5 ms (1.37x) | 0.01 ms | 2.6 ms |

Per cache-miss run that is ~0.25 s more parsing (87 history locations x 2.9 ms) and ~1 s of `scrub` (ESTIMATED).
**Verdict: the new validation adds about 2-3 s of CPU per run in the worst case, against a 10-minute step budget.
Not meaningful.** The engine's +0.3 s comes from `parse_input` building a full `serde_json::Value` tree after a
byte-by-byte sanitize pass (`publish.rs:76` "`let mut v: Value = serde_json::from_str(&sanitize_json(raw)).map_err(|e| e.to_string())?;`",
then `:89` "`match serde_json::from_value::<StationInput>(s) {`"); see O16.

### 2e. Open-Meteo per day (Action IP), MEASURED by simulation

`pipeline/bench/bench_calls_day.py` runs the real `build_forecast.build()` per run with the counting fake, virtual
clock and stand-in engine from `pipeline/tests/test_budget.py`. Weights are Open-Meteo's own formula, which loop 1
matched to live `X-RateLimit-Cost` headers. Failed attempts are counted as billed.

| Scenario | Runs | Requests | Forecast | History | **Total/day** | vs 10,000 |
|---|---|---|---|---|---|---|
| A. cache kept | 8 cron | 58 | 2,784 | 1,849 | **4,633** | pass |
| B. cache kept, push-heavy day (like 2026-12-18) | 11 | 73 | 3,828 | 1,849 | **5,677** | pass |
| C. day starts with no cache (one cold run, then kept) | 8 | 58 | 2,784 | 1,849 | **4,633** | pass |
| Cache lost twice (`test_budget`) | 8 | | | | **8,332** | pass |
| Cache lost before every run (`test_budget`) | 8 | | | | **9,586** | pass (414 headroom) |
| D. cache lost before every run | **11** | 143 | 3,828 | 9,353 | **13,181** | **fail** |
| E. every cache **save** fails, restores work (each run sees yesterday's ledger, resets to 0) | 8 | 184 | 2,784 | 14,795 | **17,579** | **fail** |
| E2. same | 11 | 253 | 3,828 | 20,343 | **24,171** | **fail** |
| F. only the day's first run's save is lost | 8 | 76 | 2,784 | 3,699 | **6,483** | pass |
| G. every request fails 3x (502) then succeeds | 8 | 86 (30 answered) | 2,248 | 5,739 | **7,987** | pass (ledger cap 8,000); 4 runs stale |
| H. forecast endpoint 503 all day | 11 | 88 (0 answered) | 7,040 | 0 | **7,040** | pass; all unavailable |
| 8 cron + 40 push runs (`test_budget`) | 48 | | | | **7,925** | pass (cap); 30 runs stale |
| I. first try of every request 429 with `Retry-After: 30` | 1 | 35 (17 answered) | 696 | 2,657 | 3,353 in that run | pass; waits 595 s, just under the 600 s deadline |
| J. every request hangs to its timeout | 1 | 5 | | | 0 answered | run ends at the deadline (5 x 120 s + 65 s backoff), falls back |

Why D and E fail: `COLD_RUN_CALLS_CAP = 1_200` (`build_forecast.py:52`, comment "8 such runs still stay under
10,000") assumes at most 8 runs a day, and the ledger is only as durable as the cache save: when a restore returns
an older entry, `load_ledger` (`:118` "`if d.get("day") != day:`") starts the day at 0 calls and 0 history tries,
so every run refetches the full history at the full cap (`:218` "`cap = max(0.0, DAILY_CALLS_CAP - ledger["calls"])`").
`actions/cache/save` failures are warnings, not step failures, so nothing flags them. Likelihood is low: it needs a
GitHub cache-service problem lasting most of a day. When it happens, Open-Meteo answers with a daily or hourly limit
and the code stops at once and republishes the last good forecast, so the user impact is a stale forecast, not an
outage. Context: GitHub-hosted runners do not have a fixed IP, so the per-IP limit is shared with other tenants of
the runner pool. That makes the real count both lower than these totals (runs spread over IPs) and impossible to
control fully. The ledger is a good-citizen cap, not a guarantee.

### 2f. Other per-run costs

- NRCS from the Action: 50 requests per run (12 + 34 + 4), ~56 MB. Unchanged. O7 and O8 are still open.
- Actions cache: one entry per run attempt, ~8.4 MB (MEASURED offline) to ~12.1 MB (ESTIMATED, with the previous
  day's history kept by `save_history_cache`). At 8-11 entries a day and GitHub's 7-day eviction, ~0.5-0.9 GB stays
  resident (ESTIMATED), well under the 10 GB repo limit.
- CI time added by the new test suites: ~33 s (MEASURED locally, above).

---

## 3. Guardrail audit (Step 3), after

| Guardrail | Where (quoted) | Status after | Remaining proposal (not implemented) |
|---|---|---|---|
| G1 NRCS timeout, pipeline | `snotel_api.py:15` "`def get_json(url, timeout=120, tries=4, seconds=None):`" -> `guards.fetch_json` -> `read_body` (`guards.py:65` "`if clock() > end:`") | **Fixed:** each try is bounded as a whole, so trickled bytes no longer bypass it. Optional `seconds` bounds all tries; `build_forecast.fetch_obs` passes it, `build_data` does not | none required (Q14) |
| G2 overall deadline | Forecast: `build_forecast.py:49` "`STEP_SECONDS = 10 * 60`" + `deploy.yml:94` "`timeout-minutes: 20`" + `:95` "`continue-on-error: true`". Data: none | **Fixed for the forecast step** (worst ~11 min, scenario J). `build_data` still none: 12 sequential station lists x 498 s = 99.6 min worst | Optional: pass `seconds=` from a `build_data` deadline, or do O8 (1 station-list request) so the worst case is 1 x 498 s |
| G3 Open-Meteo timeout | `openmeteo.py:141` "`body = fetch_json(opener, urllib.request.Request(full, headers=UA), min(timeout, budget.time_left()))`" | **Fixed:** per attempt as a whole, and never past the step deadline | none |
| G4 engine timeout | `build_forecast.py:289` "`limit = round(max(ENGINE_SECONDS[0], min(ENGINE_SECONDS[1], budget.time_left())))`"; `TimeoutExpired` and `OSError` now fall back | **Fixed** | none |
| G5 browser NRCS/Open-Meteo timeouts | `live.ts:8` "`const TIMEOUT_MS = 20_000;`"; `fetchOpenMeteo` timer + abort | Present | none |
| G6 browser static JSON timeout | `data.ts:7` "`export const DATA_TIMEOUT_MS = 30_000;`" (`getJson`, used for SF1-6) | **Fixed.** WASM fetch (`engine.ts`) still has none; a failed load is memoized for the session | low: version `engine/*` URLs |
| G7 NRCS retry | `snotel_api.py:26` "`pause = 3 * (i + 1)`"; `:25` "`except Exception:`" | Unchanged: linear, no jitter, retries 400/404 | Exponential with jitter; no retry on 4xx (low) |
| G8 Open-Meteo retry | `openmeteo.py:157` "`for pause in (wait, backoff * 3 ** i):`"; `:151` "`wait = _retry_after(e) or 60`", `:152` "`if wait > 120:`" -> stop | **Improved:** honors `Retry-After`, stops on daily/hourly; still no jitter (one client, low value) | none needed |
| G9 circuit breaker | `openmeteo.py:174` "`def fetch_batched(url, stations, make_query, budget, batch, log=print, give_up_after=2, **kw):`"; `:200` "`if e.stop or in_a_row >= give_up_after:`"; history at most `HISTORY_TRIES_PER_DAY = 2` runs a day | **Added**: endpoint down all day = 16 history requests/day (scenario in `test_budget`) | none |
| G10 pipeline concurrency | `build_data.py:97` "`with ThreadPoolExecutor(4) as ex:`"; Open-Meteo sequential | Present | none |
| G11 browser NRCS concurrency | `live.ts:7` "`const PARALLEL = 4;`" per `fetchLive` call | Unchanged: overlapping `loadLive` calls each get 4 workers | Share one queue across calls (low) |
| G12 rate budget per minute | `build_forecast.py:219` "`budget = openmeteo.Budget(per_minute=500, cap=cap, seconds=seconds)`" | Present | none |
| G13 daily/hourly cap | `build_forecast.py:51` "`DAILY_CALLS_CAP = 8_000`", `:52` "`COLD_RUN_CALLS_CAP = 1_200`", ledger `:108-123`, saved in `finally` (`:222-224`) | **Added; weak in two cases** (D, E above) | R1 |
| G14 usage telemetry | Per-run and per-day totals logged ("`~{budget.total:.0f} calls this run, ~{ledger['calls'] + budget.total:.0f} today`") | **Improved.** `X-RateLimit-*` headers still unread (no match for "ratelimit" in `pipeline/`) | O9 (log `X-RateLimit-Cost` to check the weight formula in production) |
| G15 payload size bounds | Engine: `hourly.rs:123` "`pub const MAX_HOURS: usize = 64 * 24;`", `:126` "`pub const MAX_FORECAST_HOURS: usize = 18 * 24;`", `:179` "`if span > max_hours as i64 {`"; input depth `input.rs` `MAX_DEPTH = 32` | **Fixed for the engine allocation** (the loop-1 `vec![None; n]` risk). Byte size still unbounded: `read_body` caps time, not bytes; browser `r.json()` / `r.text()` read whole bodies | Optional byte cap in `read_body` (e.g. 64 MB); low |
| G16 memory growth with scope | `publish.rs` raw `Value` per station; now also a whole-input `Value` in `parse_input` | Unchanged: 379 MB at 87, **1,131 MB at 260** (MEASURED, same as before); ~3.7 GB at 841 ESTIMATED | O12, only if the forecast expands |
| G17 Actions cache | `deploy.yml:99` "`if: always() && steps.forecast-cache.outcome == 'success'`" | **Fixed** (O1 done): saved even when later steps fail. Save failures are silent (warning only) | R1 |
| G18 browser caching | Unchanged; Pages headers NEEDS LIVE RUN | | version `engine/*` URLs |
| G19 slow upstream, browser | Live label bounded by 20 s per batch; map `error` handler still missing (`SnowMap.tsx` has only `m.on("load", ...)`); an `ErrorBoundary` now catches render errors around the map | Partial | `m.on("error")` to show markers or a message when the style fails (inventory NB4) |

Cache safety: no users or tenants. The Actions cache is single-writer per run; the ledger is advisory state in it.
The browser's `runs` map, `requested` set and `failedAt` map are per tab. All safe.

---

## 4. Remaining optimization opportunities, ranked

Done since loop 1 (verified above): O1 (cache saved always), O2 (lazy SiteDetail), O4 (strip WASM sections), O5
(preconnect + preload), O11 (parse stamps once), G4, G6, G13 (partly), G15 (engine part).

| # | Opportunity | Expected gain | Risk | Where | User-visible |
|---|---|---|---|---|---|
| R1 | Make the daily cap hold when the cache misbehaves: (a) treat a restored ledger from an earlier day as "today's spend unknown" (the cold cap), not as 0 calls spent; (b) lower `COLD_RUN_CALLS_CAP` to ~900 (10,000 / 11 runs); (c) skip the history fetch on `push` / `workflow_dispatch` runs (pass a flag from `github.event_name`); they use the latest history in the cache | Worst day (D, E, E2) ~8 x 880 + 3 x 348 = **~8,100** instead of 13,181-24,171 (ESTIMATED: a cold run is 348 forecast + 5 history batches x 106.3). Normal days keep the same total: the first run of the day is cold and the next run finishes the history (scenario C shows the total is unchanged) | Low. On days when GitHub drops most cron runs (2-4 runs observed), history completes later in the day, so some stations grade on yesterday's history for a few hours longer | `pipeline/build_forecast.py:52` "`COLD_RUN_CALLS_CAP = 1_200  # a run without the cache can't know today's spend: 8 such runs still stay under 10,000`"; `:118` "`if d.get("day") != day:`"; `:214-218` | No |
| O7 | NRCS daily: cache last season + medians once a day; fetch only recent days per run | ~56 MB -> a few MB per run; Fetch SNOTEL 416 s -> ~1-2 min (ESTIMATED from loop-1 calls 2/6) | Medium (more pipeline state) | `pipeline/build_data.py:90` "`start = wy_start(wy - 1).isoformat()  # last season + this season in one request`"; `:97` | No |
| O8 | One station-list request (`*:*:SNTL`, filtered) instead of 12 | -11 NRCS requests per run; worst-case station-list time 99.6 -> 8.3 min (G2) | Low | `pipeline/build_data.py:73` "`for st in states:`" | No |
| O6 | Add `sites`/`hub` layers on `style.load` instead of `load` | Markers without waiting for every tile: ~0.5-2 s on 4G (ESTIMATED; NEEDS LIVE RUN). Probably the biggest remaining P1 lever | Low-medium | `web/src/components/SnowMap.tsx:41` "`m.on("load", () => {`" | Transient; needs user OK (Q13) |
| O13 | Start the detail-chunk prefetch when the map is idle (MapLibre `idle`, or `requestIdleCallback` after `load`), not at a fixed 2 s | Takes 118.6 KB gz off the link during the first-map window on 4G (~0.6 s of a 1.6 Mbps link, ESTIMATED); same desktop behavior | Low. A click in the gap waits for the chunk (shows "Loading…") | `web/src/App.tsx:88` "`const id = setTimeout(() => void loadSiteDetail().catch(() => {}), 2000);`" | No |
| O14 | Delay the first live NRCS fetch until the map has loaded (or idle) instead of 400 ms after the data | Takes ~346 KB (Boise 4 h, uncompressed) off the link during the first map; the live label arrives ~1-2 s later on 4G (ESTIMATED) | Low-medium: P5 latency budget gets later; trades P5 for P1 | `web/src/App.tsx` live effect (`setTimeout(..., 400)`) | Live label later; needs user OK |
| O10 | Trim the browser live window from 4-5 days to ~84 h | ~30-45% fewer NRCS bytes per visitor | Medium: edge cases | `web/src/live.ts:145` "``const begin = `${ymd(new Date(now.getTime() - 4 * 24 * HOUR))} 00:00`;``" | Edge cases; needs user OK |
| O9 | Log `X-RateLimit-Cost` per Open-Meteo request | Turns the weight formula into production evidence for the ledger | Low | `pipeline/openmeteo.py:141` | No |
| O15 | Deep links: when the URL has `site=`, start `loadSiteDetail()` at mount, in parallel with the data | Removes ~0.6 s (118.6 KB gz at 1.6 Mbps) from P7 for shared links (ESTIMATED) | Low | `web/src/App.tsx:28`, `:85-90` | No |
| O16 | Engine input: parse strictly first and sanitize only if that fails; deserialize stations without the intermediate `Value` tree | -0.3 s per 87 stations, -0.9 s per 260 (MEASURED cost of the current path) | Low | `engine/src/publish.rs:76`, `:89`; `engine/src/input.rs:83` "`let token = ["NaN", "Infinity", "-Infinity"].into_iter().find(|t| rest.starts_with(t));`" | No |
| O12 | Typed history parsing / per-station processing | Only if the forecast expands west (1,131 MB at 260 MEASURED; ~3.7 GB at 841 ESTIMATED) | Medium | `engine/src/publish.rs` history `Value` | No |
| G7, G11, G15 bytes, G19 | Small guardrails (NRCS 4xx no-retry + jitter, shared browser NRCS queue, byte cap in `read_body`, map `error` handler) | Robustness more than speed | Low | as in section 3 | G19 only |

Not recommended without the user (behavior changes): fewer forecast runs a day; dropping the 3 wind variables
(60% of forecast weight); a shorter grading window.

---

## 5. Needs live run

1. P1 first map with markers and P5/P6 live-label timing on throttled mobile, cold cache, 5 runs (p75). Now also
   check that the three preloaded JSON files are fetched once each and used (no duplicate request, no
   "preload ... not used" console warning), and when the detail-chunk prefetch fires relative to map `load`.
2. P7 for a `?site=` deep link (detail chunk + series + forecast detail) and for a click after the prefetch.
3. Third-party map bytes and requests at first render; GitHub Pages headers (`Cache-Control`, `Content-Encoding`,
   `application/wasm`).
4. Full pipeline run on this SHA (approved single run): wall time and peak RSS per step, real SF1-SF6 sizes, and the
   log lines "`~N calls this run, ~M today`" for a cache miss (expect ~2,197) and a cache hit (expect ~348), plus
   `ledger.json` contents after each.
5. One CI run of this SHA on `main` (or a dispatch): forecast step duration with the deadline, cache save step result,
   cache entry size.
6. Whether Open-Meteo bills failed or timed-out requests (the simulation assumes it does).

---

## 6. Bench files and recipe for the live step (Steps 4-5)

Bench files (untracked in the worktree; copies under `perf/files-loop2/`, repo-relative):

- `engine/tests/perf_bench.rs`: loop-1 bench plus `sanitize_json` and `parse_input` timings. `#[ignore]`;
  `cargo test --locked` is unaffected; rustfmt clean.
- `pipeline/bench/bench_pipeline.py`: loop-1 bench; the NRCS mock now parses with `guards.loads` when it exists (the
  real client path) and accepts the new `seconds=` argument. Runs unchanged against `46ea647` for A/B.
- `pipeline/bench/bench_calls_day.py` (new): Open-Meteo calls per day, scenarios A-J (section 2e). Reuses
  `pipeline/tests/test_budget.py`. Run from `pipeline/`: `python3 -m unittest bench.bench_calls_day -v`.
- `pipeline/bench/bench_parse.py` (new): `json.loads` vs `guards.loads`, `read_body`, `scrub` per recorded body.
- `pipeline/bench/rtime.py` (new): wall, user, sys and peak RSS of a child process (the container has no
  `/usr/bin/time`).
- `web/bench/split.vite.config.ts`, `web/bench/engine.bench.mjs`, `web/bench/client.bench.ts`: unchanged from loop 1.

Recipe (exact; `W` = a worktree at `0e1bc12`, `S` = a scratch dir, `L` = the loop-1 live recordings
`/tmp/claude-0/s/175441356484/scratchpad/live/`, which may be cleared: re-record `stations_all.json`, `daily25.json`,
`hourly40.json` with 3 NRCS calls as in `static.md` section 6 if so):

```sh
# 0. Build (tools installed: wasm32 target, wasm-bindgen-cli 0.2.130). Copy the bench files from perf/files-loop2/.
cd $W && ln -sfn /workspace/snow/web/node_modules web/node_modules   # or: (cd web && npm ci)
cargo build --release --locked --manifest-path engine/Cargo.toml && sh engine/build-wasm.sh
# expect web/public/engine/snow_engine_bg.wasm = 233,395 B

# 1. Live pipeline, timed (the approved single full run). Fresh cache = cold run (cap 1,200), then warm runs.
rm -rf $S/fc-cache
python3 pipeline/bench/rtime.py "build_data"   python3 pipeline/build_data.py
python3 pipeline/bench/rtime.py "forecast #1 (no cache: cold cap)" python3 pipeline/build_forecast.py --cache $S/fc-cache
cat $S/fc-cache/ledger.json      # expect calls ~1,198, history_tries 1 (cold cap cuts history to ~40 stations)
python3 pipeline/bench/rtime.py "forecast #2 (ledger present)"    python3 pipeline/build_forecast.py --cache $S/fc-cache
cat $S/fc-cache/ledger.json      # expect calls ~1,198 + 348 + ~999 = ~2,545, history_tries 2
python3 pipeline/bench/rtime.py "forecast #3 (cache hit)"         python3 pipeline/build_forecast.py --cache $S/fc-cache
cat $S/fc-cache/ledger.json      # expect +348
#   Read "~N calls this run, ~M today" from each run's stderr. Live Open-Meteo cost of step 1: ~2,900 calls
#   (weight; run #3 is optional and saves 348), ~40 requests; NRCS: 50 + 2 x 4 = 58 requests, ~57 MB. Record per-step wall time and peak RSS.
#   To also log X-RateLimit-Cost without changing product code, wrap urllib.request.urlopen in a sitecustomize
#   shim that prints the header (optional).

# 2. Real payload sizes vs P2/P4/P7 (gzip -6):
(cd web/public/data && for f in stations hubs meta forecast; do echo $f $(wc -c <$f.json) $(gzip -6c $f.json | wc -c); done)
#   plus the largest file in web/public/data/series and web/public/data/forecast, raw and gzip -6.

# 3. Build and serve:
(cd web && npm run build && npx vite preview --port 4173 --strictPort)
#   expect dist/assets/index-*.js ~970,807 raw / ~272,967 gz; SiteDetail-*.js ~437,713 / ~118,576 gz.

# 4. Browser timing (Playwright, Chromium, cold cache, 5 runs per scenario, p50/p75):
#    CDP Network.emulateNetworkConditions {latency: 150, downloadThroughput: 204800, uploadThroughput: 96000},
#    Emulation.setCPUThrottlingRate {rate: 4}.
#    a) P1: t_markers ~= first request to s3.amazonaws.com/elevation-tiles-prod (issued in the same `load` handler
#       that adds the markers, SnowMap.tsx:41-50). Record bytes per origin. NEW checks: exactly one request each for
#       data/stations.json, hubs.json, meta.json (preload reused); console has no "preload" warning; timestamps of
#       the SiteDetail-*.js request and the first wcc.sc.egov.usda.gov request relative to t_markers (O13/O14).
#    b) P5: time until "Live hourly readings" appears; NRCS response count and bytes (expect 2 for Boise 4 h).
#    c) Per action: hub Boise -> SLC; slider 4 -> 8 h; Refresh twice within 60 s (expect NRCS requests only on the
#       first, except failed stations: cooldown); open ?site=490:ID:SNTL as a cold deep link (P7: time to the series
#       chart and published forecast; expect SiteDetail chunk, series file, forecast/490_ID.json, engine JS + WASM
#       once; Open-Meteo only if the build is > 6 h old); turn GFS and ICON off (0 requests; click -> chip "off",
#       P9); Refresh with the site open (exactly 1 api.open-meteo.com request), then Refresh again within 60 s
#       (expect 0: reuse), close and reopen the site within 1 h (expect 0 automatic requests).
#    Upstream cost per pass: ~2-4 NRCS per page load (Boise 4 h) and <= 2 Open-Meteo (weight 4 each).

# 5. Offline benches (no network), A/B against a worktree at 46ea647 ($B) built the same way:
python3 pipeline/bench/rtime.py "engine 87" engine/target/release/snow-engine build --input $S/bench/engine-input.json --out $S/o
SNOW_BENCH_STATIONS=87 SNOW_BENCH_OUT=$S/bench cargo test --release --locked --manifest-path engine/Cargo.toml --test perf_bench -- --ignored --nocapture --test-threads 1
(cd web && node bench/engine.bench.mjs && node bench/engine.bench.mjs $B/web/public/engine/)
(cd web && npx vite build --config bench/split.vite.config.ts --outDir $S/split --emptyOutDir)
python3 pipeline/bench/bench_pipeline.py --stations $L/stations_all.json --daily $L/daily25.json \
  --engine-input $S/bench/engine-input.json --engine engine/target/release/snow-engine --work $S/pipe
python3 pipeline/bench/bench_parse.py $L/daily25.json $L/om_hist.json $L/om_fc.json $L/obs25.json
(cd pipeline && python3 -m unittest bench.bench_calls_day -v)
(cd web && BENCH_HOURLY=$L/hourly40.json BENCH_STATIONS=$S/pipe/data/stations.json \
  BENCH_FORECAST=$S/pipe/data/forecast.json npx vitest bench --run bench/client.bench.ts)
```

CI guards to propose in Step 5 (deterministic, main CI path): initial JS gz <= 350 KB, detail chunk present and not
statically imported by the entry, WASM raw <= 400 KB (read from `dist/` and `public/engine/`;
`web/src/budgets.gates.node.test.ts` already covers part of this, check before adding); Open-Meteo calls per day in
scenarios D and E2 (section 2e) < 10,000, which fails today and should pass with R1. Fail-first: drop
`--remove-name-section` or make `SiteDetail` a static import, show the failure, revert, show the pass. Latency
checks go in a separate benchmark job.

## 7. Top risks to fix first (each a single checkable claim)

1. If the Actions cache save fails all day while restores still work, each run resets the ledger and refetches the
   full history: 17,579 Open-Meteo calls on an 8-run day, 24,171 on an 11-run day (simulation E/E2;
   `build_forecast.py:118`, `:218`). Fix: R1(a).
2. With the cache lost before every run, 11 runs a day send 13,181 calls; the cold-run cap of 1,200 assumes at most
   8 runs (`build_forecast.py:52`). Fix: R1(b) and (c).
3. First map with markers on 4G is still likely over 3 s (~4.4-5.4 s ESTIMATED): markers wait for MapLibre `load`
   (`SnowMap.tsx:41`), and the live NRCS fetch and the 118.6 KB detail-chunk prefetch share the link with the tiles.
   Fix: O6 (user OK), O13, O14; confirm live.
4. `build_data.py` still downloads ~56 MB from NRCS per run and has no overall deadline (worst 99.6 min of station
   lists). Fix: O7, O8.
5. A `?site=` deep link now waits for a 118.6 KB gz chunk before the detail renders (~0.6 s on 4G). Fix: O15.

No loop-1 budget regressed. The new validation costs ~0.3 s of engine time and ~2-3 s of pipeline CPU per run
(section 2d), with no change in peak memory except +65 MB in `build_forecast` on a cache miss.

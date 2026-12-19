# Adversarial review: Upstream good citizen

- Reviewer perspective: get the site rate-limited or blocked, or make it load a free public service unfairly (NRCS AWDB, Open-Meteo, OpenFreeMap, AWS Terrain Tiles).
- Code: `46ea64769de440d5acfa8d96f2eb5a0cffb4925b` (worktree `/workspace/snow/.claude/worktrees/agent-a25f01fbae326fafa`, `git rev-parse HEAD` confirmed)
- Spec: `specs.md` P5, P6, P12-P17, F8, F9, F16, Interim ruling Q2 ("total Open-Meteo calls stay under 10,000/day **including** the cache-miss case") and Q3 ("report the per-visitor load").
- Method: Python `unittest` with a counting fake `urlopen` and a fake clock for the Action (`build_forecast.build`, `build_data.build`), vitest with a counting `fetch` for `fetchLive`, and Playwright (Chromium, SwiftShader WebGL) against `vite` dev, with every third-party host stubbed and counted by `page.route`. Synthetic `public/data` has all 833 stations from `drive_times.json`, so in-range counts per hub match production.
- Live calls: 4 of the 20 allowed (1 NRCS hourly batch, 1 Open-Meteo forecast, 2 OpenFreeMap metadata). No load testing.
- Repro files: `repro/upstream-good-citizen/` (same repo-relative paths). Outputs are in `repro/upstream-good-citizen/_output/`. The Python file fails on purpose: each failing assertion is a finding. Don't add it to CI as it stands.

## Urgent note for the orchestrator (environment, not code)

At 06:27 UTC on 2026-12-19, this container's egress IP was already over Open-Meteo's daily limit: `HTTP 429 {"reason":"Daily API request limit exceeded. Please try again tomorrow."}`, `X-RateLimit-Limit: 10000.0`, `X-RateLimit-Remaining: 0.0`, `Retry-After: 63164`, reset at 2026-12-20 00:00:24 UTC (`_output/om1.h`). **A Phase 5 "full live pipeline run" from this container will get no Open-Meteo data until 00:00 UTC.** It will publish `unavailable`, or `stale` if a last-good exists. I don't know what used the quota (maybe other sessions behind the same proxy IP). It does show that a shared egress IP can use up the quota, which is the same risk the GitHub-hosted runner has (S1 below).

## 1. Call patterns tried, ranked by expected impact

1. The Action's Open-Meteo daily total on a cache-miss day (history refetched on every run).
2. The Action retrying into Open-Meteo hourly limits, 5xx, or a persistently failing batch (retry storms, no circuit breaker).
3. Extra full pipeline runs from `push` to main or `workflow_dispatch`, with no daily ledger or cap.
4. Many visitors at once after a storm or a share: each one sends NRCS requests directly, and nothing is shared or cached (Q3).
5. Refresh spam: NRCS and Open-Meteo per tap, Open-Meteo requests overlapping.
6. Auto Open-Meteo call on every site open when the published forecast is more than 6 h old (and when the Action is failing, that is every open).
7. NRCS outage: a failed set is automatically re-requested on every range change.
8. Fan-out from hub/hours changes and shared links (`?hours=99`).
9. A cron run overlapping a push or manual run (cache and budget races).
10. Polling from an idle tab.
11. Attribution and terms (Open-Meteo CC BY 4.0, OSM/OpenFreeMap, Terrain Tiles).

## 2. Confirmed findings

### U1. High: a cache-miss day sends about 17,600 Open-Meteo calls, against the 10,000/day free tier
- **Repro:** `python3 -m unittest pipeline/tests/test_upstream_budget.py`, test `test_cache_miss_day_every_run_refetches_history`. 8 cron runs on one UTC day, 87 Idaho stations, 8 models, no cache restored: **184 requests, 17,579 calls**. The steady state with the cache restored every run is 4,633 calls (40 forecast requests = 2,784, plus 18 history requests = 1,849).
- **Why it happens:** history is "fetched once per UTC day" only if the cache from an earlier successful run comes back. The cache key is unique per run and is saved only when the whole build job succeeds (`actions/cache` post step, `post-if: success()`). Any job that fails *after* `build_forecast.py` doesn't save it, so the next run refetches all 87 stations' history (~1,850 calls). Examples: a `tsc -b` type error in "Build site" (vitest in "Front-end tests" doesn't type-check), `upload-pages-artifact` failing, or the 45-min timeout (see U2).
  - `deploy.yml:79-80`: "`key: forecast-${{ github.run_id }}`" / "`restore-keys: forecast-`"
  - `build_forecast.py:184-186`: "`history = load_history_cache(cache, day)`" / "`missing = [s for s in sts if s["t"] not in history]`"
  - Nothing counts or caps the daily total. `openmeteo.Budget` only limits a rolling minute and is per process (`openmeteo.py:41-50`).
- **Violates:** P12 ("< 10,000 calls/day including history, retries, push and manual runs"), Interim ruling Q2, and F16 ("stay under P12"). It also contradicts the docs (P13 ~2,800, `DECISIONS.md:113` "About 3,000 calls a day"). Even the steady state is 4,633 (inventory N10).
- **Consequence:** the daily limit comes into effect around run 5 of a bad day. Later runs fall back to stale or unavailable forecasts, and on a shared runner IP the excess can also block other tenants.

### U2. High: the hourly limit is retried 4 times per batch on every batch, and the waits outlast the job
- **Repro:** `test_hourly_limit_during_the_history_fetch`. The Previous Runs API answers `429 "Hourly API request limit exceeded..."`. **72 requests** are sent into the limit (18 batches x 4 tries), with **5,490 s of sleep** in `build_forecast.py`, more than the 2,700 s job timeout (`deploy.yml:22` "`timeout-minutes: 45`"). The same limit on the forecast endpoint (`test_hourly_limit_is_retried_and_outlives_the_job`) gives 20 requests and 1,525 s.
- **Code:** `openmeteo.py:111-114`: "`if "daily" in reason.lower() or e.code in (400, 404):`" ... "`if e.code == 429:`" / "`sleep(60)  # minutely or hourly limit: wait out the window`". An hourly limit doesn't clear in 60 s, so every retry fails. `fetch_batched` (`openmeteo.py:137-140`) stops early only on "daily", so the loop goes on to the next batch, which hits the same limit. `Retry-After` and `X-RateLimit-*`, which Open-Meteo sends (see `_output/om1.h`), are ignored.
- **Consequence:** the job is killed at 45 min, so nothing deploys (Q6 ruling: no forecast failure may fail the deploy) and no cache is saved. The next run then refetches history (U1), which compounds the problem.
- **Violates:** F9 ("Back off and retry; stay under the minute budget"; backing off by 60 s against an hourly window isn't backing off), P11, and P12's hourly limit (< 5,000/hour) when combined with U3.

### U3. Medium: no circuit breaker; a down or flaky Open-Meteo endpoint gets 4 tries per batch, on every run
- **Repro:**
  - `test_previous_runs_api_down_all_day`: the Previous Runs API returns 503 all day. That is **72 requests per run, 576 per day**, and 1,225 s of backoff per run. If failed attempts are billed, that is 61,964 "calls" a day (whether Open-Meteo bills 5xx responses is a suspicion; timeouts the server finishes processing probably are billed).
  - `test_one_history_batch_persistently_failing`: one batch of 5 stations always gets a 502. It stays `missing`, so **every run of the day retries it 4 times: 32 failed requests, 3,401 calls/day** spent on them, 7,928 attempted in total.
- **Code:** `openmeteo.py:97` "`def get(url, query, budget, tries=4, backoff=5.0, timeout=120, ...`" (fixed 4 tries, no jitter, no shared stop after N consecutive failures); `build_forecast.py:185` re-adds failed stations every run; `build_forecast.py:193-194` saves only successes.
- **Violates:** P12 ("including ... retries"), and adds to U1. With `timeout=120` and a hanging upstream, 72 attempts also add up to about 2.4 h, which is the P11/N12 deadline problem seen from the upstream's side.

### U4. Medium: each push to main and each manual dispatch is a full Open-Meteo + NRCS run, with no daily cap
- **Repro:** `test_busy_push_day_with_cache`. With the cache kept, **16 extra push/dispatch runs in one UTC day take the total over 10,000** (10,201). With the cache missing (U1), 5 runs in total are enough.
- **Code:** `deploy.yml:4-5` "`push:`" / "`branches: [main]`" has no `paths` filter, so a docs-only or review-report merge also refetches 348 forecast calls and ~51 NRCS requests. `build_forecast.py:175-177` always fetches the forecast, even when last-good is minutes old.
- **Violates:** P12 ("including ... push and manual runs") and Q2.

### U5. Medium: Refresh has no cooldown, and with a site open it sends overlapping Open-Meteo requests
- **Repro:** `node web/e2e/upstream/count-calls.mjs`, scenarios 2 and 4.
  - List view (Boise 4 h), Refresh tapped whenever it is enabled for 10 s with NRCS answering in 300 ms: **20 taps, 40 NRCS requests** (about 240/min). Each tap refetches every in-range station, even ones fetched seconds earlier. NRCS hourly data changes hourly. A real batch is **310 KB uncompressed** (NRCS sends no `Content-Encoding` and `cache-control: max-age=0, private`, so the browser can't cache it) and takes about 4.8 s (`_output/nrcs1.h`).
  - Site open, Open-Meteo slow (4 s), NRCS fast (200 ms): **21 taps, 21 Open-Meteo requests, up to 10 in flight at once, 84 billed calls in 10 s from one visitor IP**, about 500/min against Open-Meteo's ~600/min per-IP limit.
- **Code:** `App.tsx:112` "`const busy = pending > 0 || inRange.length === 0;`" gates on NRCS only. `App.tsx:130-131` "`loadLive(inRange);`" / "`setRefreshTick((n) => n + 1);`". `ForecastPanel.tsx:76-78` "`const refresh = useCallback(async () => {`" / "`if (!detail || !models) return;`" doesn't check `fetching === "loading"`, and nothing aborts or deduplicates an Open-Meteo request already in flight.
- **Violates:** P15 ("At most 1 call per Refresh"). This holds per tap, but in-flight requests stack up. P6 counts are per tap. No spec item sets a minimum interval, so the missing cooldown is a design gap rather than a spec breach.

### U6. Medium: per-visitor NRCS load scales with traffic, with no shared cache, and DECISIONS #1 says the opposite
- **Measured per visitor:** page open with Boise at 4 h = **2 NRCS requests (45 stations, ~620 KB uncompressed), 0 Open-Meteo**. SLC at 4 h = 3. Largest table (SLC at 8 h, or `?from=slc&hours=99`) = **9 requests (345 stations, ~2.8 MB), 4 concurrent**. Going through all 18 hubs at 8 h = 31 requests for 833 distinct stations (deduplication works). An idle tab sends nothing.
- **Storm or share model** (arithmetic from the measured counts): 5,000 visitors in an hour on the default view is about 10,000 NRCS requests/hour (~2.8/s, ~3.1 GB uncompressed). At the measured ~4.8 s server time, that keeps about 13 requests running at NRCS at any moment, before any Refresh taps (U5). Nothing on the site's side (CDN, shared cache, rate limit) absorbs this, because the browser goes straight to `wcc.sc.egov.usda.gov` (`live.ts:5`).
- **Doc contradiction:** `DECISIONS.md:11` "NRCS sees one request batch every 3 hours instead of one per visitor." is false since the browser live fetch shipped (Q3 ruling: doc finding; no per-visitor budget defined).
- **Minor optimization:** `live.ts:112-113` asks for 4 days back from 00:00 through tomorrow 23:00 (about 5-6 days of hourly data). The math needs about 75 h + 6 h of lag (`SMOOTH_HOURS`, `MAX_LAG_HOURS`, `change(72)`), so about 30-40% of each 310 KB response isn't used.

### U7. Low: when the build is more than 6 h old, every site open (and every reopen) calls Open-Meteo, and the result is thrown away on close
- **Repro:** scenario 3. Published detail built 2026-12-18 05:30Z. First open = 1 Open-Meteo call. **5 close/reopen cycles of the same site add 5 more (6 in total)**, and opening a second site adds 1 (7). Each call weighs 4 (vitest `browser Open-Meteo request weight: 4`).
- **Code:** `ForecastPanel.tsx:105-110` "`const autoDone = useRef<string | null>(null);`" ... "`Date.now() - detail.built * 1000 > AUTO_REFRESH_MS`". The ref and `fresh` state belong to one mount, and SiteDetail unmounts on close (`App.tsx:165-166`), so nothing is cached for the session.
- **Why it matters here:** the condition is true for every visitor whenever the Action is late or failing (for example during U1-U4). That is exactly when traffic and Open-Meteo trouble coincide. It matches P15 to the letter ("at most 1 automatic call per site open"), but there is no session-level reuse of a model run fetched seconds ago.

### U8. Low: during an NRCS outage, every hub or hours change automatically re-requests all failed stations
- **Repro:** scenario 6. All NRCS calls return 503, SLC at 4 h: 3 requests on open, then **6 slider nudges send 21 more requests (684 stations)**. There's no backoff; the only throttle is the 400 ms debounce.
- **Code:** `App.tsx:64` "`bad.forEach((t) => requested.current.delete(t)); // let a later range change or Retry try again`", together with the effect at `App.tsx:78-81`.
- **Spec:** F24/F25 want "Retry"; nothing forbids this. It's user-driven and bounded, so Low.

### U9. Low: after the daily limit, each later run that day still sends 1-2 requests into it
- **Repro:** `test_daily_limit_mid_forecast_stops`. The limit is hit in run 1, batch 3. Run 1 still sends 1 history request after it, and runs 2-8 send 1 forecast request each: **9 requests answered "daily limit" across the day.** The status is then `stale` for the rest of the day, which is correct.
- **Code:** no memo of the daily limit across runs (could be read from the `X-RateLimit-Reset` and `Retry-After` headers). Small, but the fix that addresses U2 (honor `Retry-After`) also fixes this.

### U10. Low: NRCS in the Action keeps sending after the run has already failed
- **Repro:** `test_data_endpoint_down_keeps_sending_after_the_build_already_failed`. NRCS `/data` returns 503 (sleeps scaled to 1/100). Of 35 batches, **28 data requests** go out at 4 concurrent before the build fails. A healthy run is **47 NRCS requests** (12 station lists + 35 data batches), 4 concurrent, 376/day, plus about 4 observation batches from `build_forecast.py`. That is within P16 (<= 60).
- **Code:** `snotel_api.py:14-23` retries every exception the same way, including 4xx, with a fixed 3/6/9 s backoff and no jitter. `build_data.py:36-39` uses `ex.map` with 4 workers, so the batches already running keep going while the first one fails.

## 3. Suspicions (not confirmed)

- **S1. Shared runner IPs and the daily quota.** Open-Meteo limits per IP (`X-RateLimit-Window: 86400`). GitHub-hosted runners come from shared pools. Other tenants' Open-Meteo use from the same IP can push this job into the daily limit (forecast becomes `stale`/`unavailable`), and this job's U1 day can push them in turn. This container's IP was already at 0 remaining at 06:27 UTC, which shows the effect but not its cause.
- **S2. Billing of failed attempts.** U3's 61,964/day figure assumes Open-Meteo bills 5xx responses and timeouts. The request counts (576/day) are confirmed; what Open-Meteo actually bills is not.
- **S3. Aggregate browser load on Open-Meteo vs "non-commercial, ~10,000/day".** Browser calls are billed to each visitor's IP, so no single IP will hit a limit. But the site's total Open-Meteo use grows with traffic (U5, U7) without any bound. Whether Open-Meteo's free-tier terms apply per IP or per application is a terms question for the owner, not something code can settle. Visitors behind one NAT (a resort's wifi, a campus) share an IP: about 150 site opens a minute from one NAT would reach the 600/min limit.
- **S4. Terrain Tiles attribution may be incomplete.** The map credits "Terrain Tiles (USGS 3DEP, SRTM)" (`SnowMap.tsx:49`). At zoom 6 the map shows parts of Canada (Seattle, Spokane, Missoula, Bozeman hubs), and low zooms use GMTED/ETOPO1 data. Tilezen's attribution list for those sources asks for more credits (for example the Canadian DEM's Open Government Licence). I didn't verify this against the Tilezen document (I didn't spend a fetch on it).
- **S5. NRCS capacity.** NRCS publishes no rate limit. U6's ~13 concurrent requests at 5,000 visitors/hour is arithmetic. Whether that would draw throttling or a block (AWS ALB in front, per `AWSALB` cookies) is unknown.

## 4. What held up

- **The rolling-minute budget works.** On a cache-miss run, the most calls in any 60 s was **468** (budget 500, `build_forecast.py:172` "`openmeteo.Budget(per_minute=500)`"). The most in any hour was 2,197 (< 5,000). The run spends 240 s waiting on the budget. (P12 minute and hour limits, on a run with no failures.)
- **The daily limit is recognized and stops the batch loop** (`openmeteo.py:111-112`, `:137-140`). Later runs republish last-good as `stale` (F8).
- **Steady-state daily total is under 10,000** (4,633), but not the documented ~2,800 (see U1).
- **No overlapping Action runs.** `deploy.yml:15-17` "`group: pages`" / "`cancel-in-progress: false`" puts cron, push and dispatch runs in one queue (one running, one pending), so no two jobs share the Budget, cache or quota at the same moment. Cache writes can't race.
- **No retries in the browser.** `fetchLive` sends each batch once and reports failures (vitest: 345 stations with all 503 = exactly 9 requests). `fetchOpenMeteo` doesn't retry either (`forecast.ts:140-151`).
- **Browser NRCS fan-out matches P5/P17:** ceil(n/40) requests, at most 4 concurrent (vitest 45 -> 2, 105 -> 3, 345 -> 9). The 400 ms debounce works: sweeping the slider from 4 to 8 h in 100 ms steps sends one set (6 requests for the 213 new stations). Hub changes fetch only stations not already requested (833 distinct over 18 hubs, no duplicates). The longest URL is 924 characters.
- **`?hours=` abuse is bounded by the hub's drive table** (at most 8.0 h, 345 stations). `?hours=99` sends 9 requests, the same as 8 h.
- **No Open-Meteo call on page load** (P15). It happens only on Refresh with a covered site open, or on site open when the build is more than 6 h old. An idle tab sends nothing in 3 min (the 30 s timers only re-render). The WASM engine loads once per session (`engine.ts:34-46`).
- **Third-party tiles:** 24 OpenFreeMap and 39 AWS terrain requests on first load. That's normal MapLibre behavior, and the tiles are cached by the browser.
- **Attribution:**
  - The footer always shows "Data: NRCS SNOTEL" and "Weather data by Open-Meteo.com (CC BY 4.0)", linked to open-meteo.com and the CC BY 4.0 license, plus "blended and verified here" (an indication of changes) (`App.tsx:190-196`). `forecast.json` carries the attribution string too.
  - The map shows "OpenFreeMap © OpenMapTiles Data from OpenStreetMap" and the Terrain Tiles credit, expanded on load on both desktop and mobile (390x844). After the first map drag it collapses to the ⓘ button (`SnowMap.tsx:39` "`compact: true`"). That's MapLibre's standard behavior and is generally treated as acceptable by OSM's attribution guidelines, but the owner should know about it.
  - On mobile the footer is below the fold (top at y=2,216 with an 844 px viewport). It is still on the page.
- **The User-Agent identifies the client** (`openmeteo.py:16`, `snotel_api.py:9`). That's good practice for a free API.

## 5. Suggested fixes (for the fixer; behavior-neutral unless noted)

1. U1, U4: make the cache-miss path cheap, add a hard cap, or both.
   - Save `.cache/forecast` with `actions/cache/save` (`if: always()`) right after `build_forecast.py` instead of relying on the post step.
   - Or keep history per day and fetch only the new day (incremental window) instead of all 62 days.
   - Add a daily ledger in the cache (calls sent per UTC day) that skips the forecast fetch, using last-good as `stale`, once it passes about 8,000.
   - Skip the Open-Meteo forecast fetch when last-good is under about 1 h old (push/dispatch runs).
   - Optionally add `paths-ignore: ["docs/**", "**/*.md"]` to `push`.
2. U2, U3, U9:
   - Honor `Retry-After` and the `X-RateLimit-*` headers.
   - Treat "Hourly" like "Daily" for the rest of the run (stop and fall back).
   - Add a consecutive-failure circuit breaker (for example, stop the loop after 2 batches fail), add jitter, and don't retry 4xx.
   - Retry a station that failed history at most once per day.
3. U5: make Refresh a no-op if the last live fetch for these stations is under about 60 s old. Skip or abort the panel's Open-Meteo call when one is already in flight. Count it in `busy`.
4. U7: keep a per-session map `{triplet: {hourly, at}}` and reuse it for 15-30 min on reopen.
5. U6: shrink the NRCS window to about 4 days, and fix the `DECISIONS.md:11` wording (doc only, per Q3).
6. U8: on outage, don't re-request failed stations on range change for about 60 s; Retry still forces a fetch.

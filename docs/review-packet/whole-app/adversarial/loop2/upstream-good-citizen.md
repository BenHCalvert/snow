# Loop-2 adversarial review: upstream good citizen

- Reviewer slug: `upstream-good-citizen`
- Commit: `0e1bc12840eb35e659e291c4350315318ba74b0e` (`git rev-parse HEAD` confirmed after `git checkout --detach`)
- Worktree: `/workspace/snow/.claude/worktrees/agent-ad92b29e608ee0f40`
- Scope: how the site and its scheduled job load NRCS AWDB, Open-Meteo (free tier, about 10,000 calls a day, CC BY 4.0), OpenFreeMap and AWS Terrain Tiles. Approved budget: Open-Meteo under 10,000 calls a day, cache misses included (P12, ruling Q2).
- Live calls: 1 to NRCS (to read cache headers) and 2 to OpenFreeMap (the style and TileJSON, saved and then served from stubs). None to Open-Meteo.
- `git diff` shows no product-code changes. The only additions are untracked test and repro files (listed at the end).

## 1. Attacks, ranked by likely impact

1. Total daily Open-Meteo calls when the Actions cache misbehaves: saves fail while restores still work, the cache is lost now and then, the cache service is down along with push or manual runs, or a busy push day has one miss. The ledger is the only daily guard.
2. Whether the ledger is correct: day rollover, a ledger dated a different day, a missing or corrupt ledger, how the cap is applied mid-run, and what happens to last-good when the cap stops a run.
3. Retry storms in the job: Open-Meteo 5xx, 429 or daily and hourly limits; NRCS down or slow; and whether runs overlap.
4. Per-visitor fan-out: page load, a shared link (largest hub table), a shared site link, Refresh spam, Retry spam during an outage, and reopening sites.
5. Caching and dedup of browser requests: NRCS cache headers, the in-memory cooldowns, failure memory.
6. Whether the CI test steps (run 8 times a day) call the real services.
7. Attribution and terms in the UI: Open-Meteo CC BY 4.0, OpenFreeMap, OpenStreetMap and OpenMapTiles, Terrain Tiles.

## 2. Confirmed findings

### UGC2-1 (medium): if the cache save fails but restore works, the day starts over on every run: about 17,600 Open-Meteo calls a day

**What happens.** `actions/cache/restore` hands back the newest cache that saved successfully. If saves are failing (on a failed save `actions/cache/save` only logs a warning, so nobody notices), every run gets back the last cache saved on an earlier UTC day. The ledger in that cache is dated the earlier day, so `load_ledger` treats it as a fresh day rather than an unknown one: it returns 0 calls and 0 history tries, sets the cap to 8,000, and the cold-run cap never applies. Today's history file is never kept, so every run fetches the full verification history again.

- `pipeline/build_forecast.py:118-119`: `if d.get("day") != day:` / `return {"day": day, "calls": 0.0, "history_tries": 0}`
- `.github/workflows/deploy.yml:98-103`: the save step (`if: always() && steps.forecast-cache.outcome == 'success'`). A failed save does not fail the step.

**Repro.** Run `python3 -m unittest pipeline.tests.test_upstream_citizen_loop2.CacheFailurePatterns.test_cache_save_failing_all_day_restores_yesterdays_ledger`. Before each of the 8 cron runs, the test restores the cache as it was at the end of the previous day.

```
calls per run   [2197, 2197, 2197, 2197, 2197, 2197, 2197, 2197]
calls/day       17579   (limit 10000)   -> FAIL
```

**Spec violated.** P12 and ruling Q2 (under 10,000 a day including the cache-miss case). The `build_forecast.py:21-23` docstring says "a run that finds no ledger ... is held to COLD_RUN_CALLS_CAP, so even a day of cache misses stays under the free tier's 10,000". That holds for an empty cache, but not for a stale one.

**Suggested direction (not applied).** Store the time the ledger was last written. A ledger older than about one cron interval plus slack (for example 4 hours) should be treated as unknown, so the run gets the cold cap. The first run of a normal UTC day (00:17) finds a ledger written at 21:17, 3 hours old, so normal days are unchanged.

### UGC2-2 (medium): losing the ledger resets the day's count, so the cold cap doesn't bound the day

**What happens.** A run without a ledger is capped at 1,200 calls, but it then writes a fresh ledger that holds only its own spend. Every later run that day gets a new 8,000 allowance and a second history try, and the spend before the loss is forgotten. The docs say "even 8 such runs stay under 10,000", but the workflow also runs on every push and dispatch.

- `pipeline/build_forecast.py:214-216`: `cap, ledger = COLD_RUN_CALLS_CAP, {"day": day, "calls": 0.0, "history_tries": 0}`
- `pipeline/build_forecast.py:52`: `COLD_RUN_CALLS_CAP = 1_200  # a run without the cache can't know today's spend: 8 such runs still stay under 10,000`
- `docs/DECISIONS.md:90`: "may send at most 1,200 calls: even 8 such runs stay under 10,000."

**Repro.** All three tests are in `pipeline/tests/test_upstream_citizen_loop2.py`, class `CacheFailurePatterns`, and all fail.

| Case | Calls/day |
|---|---|
| Cache service down all day, 8 cron runs + 1 push (`test_cache_service_down_all_day_plus_one_push`) | 10,785 |
| Plain cron day, cache lost 3 times (`test_cache_lost_three_times_in_a_day`) | 10,181 |
| 8 cron + 30 push runs, cache lost once (`test_one_cache_miss_on_a_busy_push_day`) | 15,851 |

The existing `test_budget.py` only checks "lost before every run" with exactly 8 runs (9,586) and "lost twice" (8,332), which sit just under the limit.

**Spec violated.** P12 and ruling Q2 (push and manual runs included). The doc claim in `DECISIONS.md:90` is also wrong.

**Suggested direction.** Make a cold run assume the worst for the rest of the day: for example, the ledger it writes starts at `DAILY_CALLS_CAP - (runs left in the UTC day × forecast weight)`, or at `calls = DAILY_CALLS_CAP - COLD_RUN_CALLS_CAP`. Separately, add a test with 9 or more runs per day.

### UGC2-3 (low): when the daily cap stops the forecast part-way, a partial build replaces last-good for the rest of the day

**What happens.** Near `DAILY_CALLS_CAP`, `fetch_batched` stops after the batches that fit. The engine builds those stations, the result is published as `ok`, and it is promoted to last-good. Every later run that day is over the cap and republishes the partial build as `stale`.

- `pipeline/build_forecast.py:302-306`: `n = built_sites(out_dir)` … `if n == 0:` … `save_last_good(cache, out_dir)`

**Repro.** Run `python3 -m unittest pipeline.tests.test_upstream_citizen_loop2.CapReachedMidForecast`. With 250 calls left in the ledger:

```
statuses ['ok', 'ok', 'stale', 'stale']
sites published per run [87, 60, 60, 60]
last-good afterwards 60 of 87
```

**Spec.** W4 (ASSUMED: promote only if at least 90% of stations were built). Q7 is UNDECIDED, so this is not a ruled violation. It is a failure mode of the call ledger.

**Suggested direction (behavior-neutral for upstream).** The forecast's weight is known before sending (`query_weight` per batch). If the remaining cap can't cover the whole forecast, skip straight to last-good instead of spending calls on a partial build.

### UGC2-4 (low): after a 429 or other failure, browser Refresh has no cooldown and ignores Retry-After

**What happens.** A successful run is reused for 60 seconds on Refresh and for an hour on reopen. A failure isn't remembered at all: `runs.set` happens only on success. NRCS answers fast, so the header's Refresh button isn't busy, and every tap sends a new Open-Meteo request (weight 4: 5 variables × 8 models) straight into a rate limit.

- `web/src/components/ForecastPanel.tsx:113`: `if (had && Date.now() - had.at < reuseMs) {`
- `web/src/components/ForecastPanel.tsx:127`: `runs.set(t, run);` (success only)
- `web/src/components/ForecastPanel.tsx:155`: `autoDone.current = detail.t;` (per mount, so every reopen tries again)

**Repro.**
- vitest: `npx vitest run src/upstream.loop2.test.tsx`. Ten taps, one a second, against a 429 with `Retry-After: 60` send 10 requests. Opening A then B five times with a build more than 6 hours old, while Open-Meteo fails, sends 10 requests.
- Playwright: `web/e2e-review/upstream-loop2.cjs`, scenario "Refresh x20 in 10 s, site open, Open-Meteo 429". It sent 20 Open-Meteo requests (80 weighted calls) in 10 seconds from one visitor.

**Spec.** P15 is met literally (at most one call per Refresh). This is a good-citizen gap: the client keeps sending into a rate limit. The cost lands on the visitor's own IP, which matters behind carrier NAT. Low.

### UGC2-5 (low): Retry during an NRCS outage has no backoff; each tap sends ceil(in-range/40) requests

- `web/src/App.tsx:208`: `loadLive(inRange.filter((t) => failed.has(t) || !(now - (live[t]?.fetched ?? -Infinity) < REFRESH_COOLDOWN_MS)));`

**Repro.** Playwright scenario "Retry x20 in 10 s during an NRCS outage (503)" at `?from=slc&hours=8`: 180 NRCS requests in 10 seconds (9 per tap, sent 4 at a time). Taps are serialized only while a request is in flight, and a 503 comes back at once.

**Spec.** P17 is met per tap. This is load amplification while NRCS is already failing. Low, because it is user-paced.

## 3. Suspicions and questions (not reproduced; not presented as bugs)

- **Q: P15 "none on page load" versus a shared `?site=` link.** When the published build is more than 6 hours old, a page load that opens a site from the URL makes 1 Open-Meteo call per visitor (measured: scenario "shared site link, published forecast > 6 h old" → `openMeteo: 1`). Does opening a site from the URL count as a site open (allowed) or as page load (not allowed)?
- **A dispatch on another branch splits the ledger.** By GitHub's cache scoping, a branch run can restore main's cache, but it saves to its own scope, so main's ledger never sees those calls. Not testable locally. Low.
- **Open-Meteo's "daily" limit may be a rolling 24 hours.** The ledger resets at 00:00 UTC. If the limit is rolling, late-day and early-next-day spend can stack. Open-Meteo doesn't document which applies.
- **Terrain Tiles attribution.** The UI credits "USGS 3DEP, SRTM". At the app's zooms (DEM zoom about 7 to 9), the tiles may come from GMTED or ETOPO1, and Tilezen's attribution notes ask for credit per source. Not verified.
- **Per-visitor NRCS load (Q3, informational).** The default view (Boise 4 h) sends 2 requests; the largest table (SLC 8 h) sends 9, at most 4 at a time. NRCS answers `cache-control: max-age=0, private` (live check), so every load or reload fetches again; the 60-second cooldown lives in memory only. 10,000 visitors after a share means about 20,000 to 90,000 AWDB requests. No budget is defined.

## 4. What held up

- **Normal day:** 4,633 Open-Meteo calls (2,784 forecast + 1,849 history). History is fetched once a day.
- **Ledgered push and dispatch runs:** capped at 8,000 a day (40 pushes: 7,925).
- **Previous Runs API down all day:** 16 history requests a day. One history batch always failing costs 850 calls a day.
- **Rate limits:** an hourly or daily limit stops at once (1 request). The rolling minute stays at or under 500; the hour stays under 5,000.
- **Retry accounting:** every attempt is counted in the budget before it is sent, which is conservative. Weights match Open-Meteo's rule. The browser and pipeline requests have the same weight (4).
- **Overlapping runs:** none. `concurrency: pages` with `cancel-in-progress: false` serializes the runs. The forecast step has a 10-minute upstream deadline and a 20-minute step timeout, so the ledger's `finally` runs. The cache is saved with `always()`.
- **NRCS from the Action:** at most 60 requests a run, at most 4 at once.
- **NRCS `/data` down or slow:** `Executor.map` cancels batches that haven't started, so there are about 32 to 40 requests, and the step fails at about 17 to 21 minutes, inside the 45-minute job (`NrcsDataEndpointDown` passes). If the station list is down, it fails after 4 requests.
- **CI test steps make no live calls:** the whole pipeline suite passes with the proxy pointed at a dead port, and the vitest suites stub `fetch`.
- **Browser (Playwright, counted stub routes):**
  - Default landing: 2 NRCS requests, 0 Open-Meteo, 25 terrain tiles, about 4 OpenFreeMap tiles.
  - Phone: 2 NRCS, 9 terrain tiles.
  - 20 Refresh taps within a minute of a good fetch: 0 NRCS requests.
  - Refresh with no site open: no Open-Meteo call.
  - Range changes during an outage respect `FAILED_BACKOFF_MS`, `fetchLive` never retries by itself, and only one Open-Meteo request per station is in flight at a time.
- **Attribution:**
  - The footer always shows "Weather data by Open-Meteo.com (CC BY 4.0), blended and verified here", on desktop and phone, which covers the credit and the indication of changes.
  - MapLibre attribution starts expanded (`maplibregl-compact-show`): "Terrain Tiles (USGS 3DEP, SRTM) | OpenFreeMap © OpenMapTiles Data from OpenStreetMap".
  - `forecast.json` carries the attribution string. The README credits every source.
- **Optimizations noted (not findings):**
  - `build_data.py` fetches 2 seasons of daily data with medians for every station every 3 hours (about 35 heavy requests a run, about 280 a day); the previous season and the medians could be cached.
  - `fetch_obs` asks again for TMAX and TMIN that `build_data.py` already fetched; adding PREC to that request would save about 4 requests a run.
  - `snotel_api.get_json` retries 4xx errors.
  - The NRCS User-Agent (`snow-within-reach/0.1`) has no contact URL, unlike the Open-Meteo one.

## 5. Repro files (untracked; no product code changed)

- `pipeline/tests/test_upstream_citizen_loop2.py`: UGC2-1, UGC2-2, UGC2-3, and the NRCS held-up check.
- `web/src/upstream.loop2.test.tsx`: UGC2-4. `npx tsc -b` is clean.
- `web/e2e-review/upstream-loop2.cjs` and `web/e2e-review/make-fixture-data.py`: the Playwright scenarios. Steps: `sh engine/build-wasm.sh`, `python3 -I web/e2e-review/make-fixture-data.py`, `npx vite build`, `npx vite preview --port 47391`, then `OFM_DIR=<dir with positron.json and planet.json> BASE=http://localhost:47391/ node e2e-review/upstream-loop2.cjs`.

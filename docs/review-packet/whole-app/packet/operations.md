# Operations: Snow Within Reach (whole app)

Pinned SHA `46ea64769de440d5acfa8d96f2eb5a0cffb4925b`. Adapted from the packet's Phase 3: there are no tenants, no
backend and no flag system, so "feature flags per tenant" and "staged rollout to pilot districts" are N/A. What exists
instead is listed and, where possible, tied to a gate in `gates.md`. Nothing here was run against the live site.

## 1. Runbook (one page)

**What it is.** A static site on GitHub Pages. One workflow (`.github/workflows/deploy.yml`) runs every 3 hours
(`deploy.yml:7` "`- cron: "17 */3 * * *"`"), on push to `main`, and on manual dispatch. It tests the engine, pipeline and
front end, fetches NRCS snapshots (`build_data.py`), builds the Idaho multi-model forecast (`build_forecast.py` + Rust
engine), builds the site, and deploys it. Browsers then call NRCS (live hourly readings) and Open-Meteo (Refresh) directly.

**Owner.** The repository owner (single maintainer). No on-call rotation.

**Where to look.** There are no dashboards or metrics. Everything is in the Actions run log:

| Signal | Where | Healthy | Act when |
|---|---|---|---|
| Run status | Actions tab, "Refresh data and deploy" | green every ~3 h (GitHub may run late) | 2 consecutive red runs, or no run for 9 h |
| Station count | "Fetch SNOTEL data" step, stderr `NNN stations; fetching ...` and `wrote NNN stations` | ~840 (12 states) | far below the last run (no gate: T7/Q12 UNDECIDED) |
| Forecast status | "Build forecast" step: `::warning::Forecast is stale/unavailable`; `forecast.json` `status` | no warning | `unavailable`, or `stale` for 2+ runs |
| Forecast failures | "Build forecast" stderr `forecast: N stations, M failed` and `failed <triplet>: <reason>` | M = 0 | M > ~10% of stations (a mostly-failed build still becomes last-good: N6, Q7 UNDECIDED) |
| Open-Meteo use | stderr `open-meteo: verification history for X of Y stations (~N calls this run)` | ~350 most runs, ~2,200 once a day | ~2,200 on more than one run a day (cache lost; see alert 3) |
| Job duration | run summary | well under 45 min (`deploy.yml:22` "`timeout-minutes: 45`") | over 30 min (P10 p95 budget) |
| Daily limit | stderr `open-meteo: batch N failed: HTTP 429: Daily API request limit exceeded` | absent | present: forecast goes stale until the next UTC day |

**Alerts that exist.** Only GitHub's own failed-workflow email to the person who last changed the schedule or pushed.
Nothing alerts on a `stale`/`unavailable` forecast (it deploys green with a `::warning::`), on a low station count,
or on Open-Meteo daily use. Recommended (not built, product/CI change): a final workflow step that fails or posts a
summary when `forecast.json` is `unavailable` twice in a row, and an Open-Meteo calls-per-day line in the job summary.

**Kill switches and fallbacks.** See section 2. There is no remote switch: stopping browser calls to NRCS or
Open-Meteo needs a code change and a deploy (inventory K13).

**Rollback.** See section 3.

**Common failures** (from the failure-mode table, `specs.md` section 4):

| Symptom | Likely cause (spec) | What happens now | What to do |
|---|---|---|---|
| Run red at "Fetch SNOTEL data" | NRCS down or slow (F1, F2) | Fails closed; previous site stays live; browsers fill in live data | Nothing; next run retries. If it lasts a day, check NRCS status |
| Run red at "Build forecast" with `TimeoutExpired` | Engine hung > 600 s (F15) | **The whole deploy fails** (G-P3 FAILING), contrary to "never fails the deploy" | Re-run; if it repeats, look for a huge station input (T9, G-E2) |
| Run red at "Build forecast" with a Rust panic / `capacity overflow` in stderr | One bad Open-Meteo response (T9, T18, F40) | Engine exits non-zero, so the forecast falls back to last-good or unavailable (whole build, not one station: G-E3 FAILING) | Find the station in the engine input (cache `engine-input.json` is deleted after a run; reproduce with `fetch=` hooks) |
| Forecast `unavailable` while Open-Meteo is fine | `snow-engine models` failed (F13) | Goes straight to unavailable, skips last-good (G-P1 FAILING) | Check the engine build step output |
| Forecast `stale` all day | Open-Meteo daily limit (F8) | Last good (<= 24 h) shown as stale, then unavailable | Check for extra runs (pushes, dispatches) and a lost cache (F16); wait for the UTC day |
| Header stuck on "Getting live readings…", Refresh dead | Malformed NRCS body (F26) | Stuck until reload (G-W5, G-W13 FAILING) | Reload; fix needs a deploy |
| Map blank, list works | WebGL off or OpenFreeMap/AWS tiles down (F34, F35) | List and details work; no message for tile failure | Nothing on our side |
| Idaho station says "next on the list" | Station in `forecast.failed` (F10) | Misleading copy (G-W15 FAILING) | Check `failed` reasons in the run log |

## 2. Kill switches, flags and fallbacks

No feature-flag system exists and none was added (it would be a product change; not requested). Existing controls:

| ID | Control | How to use it | Proven by |
|---|---|---|---|
| K1/K2 | Forecast is optional; `unavailable` hides it | Publish `forecast.json` with `status: "unavailable"` (what `write_unavailable` does) | G-W10, G-W17 (PASSING) |
| K3 | Browser falls back to the published forecast if WASM, re-blend or Open-Meteo fails | Automatic | G-W18, G-W19, G-W20 (PASSING) |
| K4/K5 | Pipeline republishes last good (<= 24 h, `stale`) or marks unavailable | Automatic | G-X1, G-P2 (PASSING); G-P1, G-P3, G-P4 (FAILING: three paths bypass it) |
| K6 | Yesterday's verification history if today's fetch fails | Automatic | G-P5 (FAILING when part of the batch succeeds) |
| K8 | Previous Pages deploy stays live when a run fails | Any red run | GitHub behavior (ASSUMED, not tested here) |
| K11 | Forecast scope `FORECAST_STATES = ["ID"]` (`build_forecast.py:37`) | Code change + push | n/a |
| K13 | Disable the workflow (Actions tab, "Disable workflow") | Stops scheduled refresh; the site stays up with ageing data; browsers keep calling NRCS and Open-Meteo | not tested (GitHub UI) |
| (none) | Global kill switch for browser calls to NRCS/Open-Meteo | **MISSING**: needs a code change and deploy | n/a |

The packet's "flag off / kill switch off" proofs are therefore N/A, except that the "forecast off" path (K1/K2) is gated.

## 3. Rollback

Interim ruling Q15: "Document the current rollback path; no new mechanism."

1. **Bad code or bad config on `main`:** `git revert <sha>` on `main` and push. The push triggers the workflow
   (`deploy.yml:4-5`), which runs all tests, rebuilds data from NRCS/Open-Meteo, and deploys. Time to live: one full
   run (typically well under 45 min). If the revert's run fails, the previous deploy stays live.
2. **Bad data from one run (code is fine):** run the workflow again (Actions, "Run workflow"). Data is rebuilt from
   scratch each run; nothing is stored between runs except the Actions cache.
3. **Bad cached state** (wrong last-good forecast or verification history): delete the `forecast-*` entries in
   Actions, Caches. Per `DECISIONS.md:101` "a rate-limit memo, not state: delete it and the next run rebuilds the same
   result". Cost: the next run refetches history (~1,850 Open-Meteo calls). Each deletion adds ~1,850 calls to the ~4,630/day
   baseline, so a third deletion in one UTC day passes the 10,000/day limit (G-P9, G-D2).
4. **No faster path:** there is no "re-deploy the previous Pages artifact" step; a rollback always re-fetches fresh
   upstream data. Data and migrations: none (no database); committed inputs (`hubs.json`, `drive_times.json`) roll back
   with the revert.
5. **Kill the forecast only:** set `FORECAST_STATES = []` or make `build_forecast.py` write unavailable, push; the map
   and other metrics keep working (K1).

Rollback test status: **UNVERIFIED**. Exercising it needs a push to `main` or a Pages deploy, which this review may not
do (STATUS.md: "Never touches the live site or main").

## 4. Staged rollout

N/A as written (no tenants, one static site). The practical equivalent for the fix loops:

| Stage | What | Check before moving on | Rollback trigger |
|---|---|---|---|
| Branch | Fixes on `claude/festive-clarke-s6iy9m` | `cargo fmt --check`, `cargo test --locked`, pipeline unittest, `tsc -b`, `npm test`, and the gates in `gates.md` that the fix targets turn PASSING with the rest unchanged | any previously PASSING gate turns FAILING |
| Local run | `build_data.py` + `build_forecast.py` against live APIs once (approved Phase 5 run), `vite preview` | `forecast.json` `status: ok`, station count ~840, `failed` small, Open-Meteo calls logged, job under 30 min | status not ok, or calls over plan |
| `main` (user only) | Merge; the push deploys | first scheduled run green, no `::warning::` | red run or forecast `unavailable`: section 3 step 1 |

## 5. What to watch after a change

- First two scheduled runs after merge: run status, station count, forecast status, `M failed`, `~N calls this run`.
- The first run of each UTC day (history fetch): duration and Open-Meteo calls.
- In the browser (mobile 4G profile): header reaches "Live hourly readings · updated just now"; a covered Idaho site
  opens with the chart and forecast; Refresh re-blends within 5 s (P6).

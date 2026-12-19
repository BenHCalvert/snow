# Loop-2 adversarial review: on-call SRE

- Reviewer slug: `on-call-sre`
- Commit: `0e1bc12840eb35e659e291c4350315318ba74b0e` (`git rev-parse HEAD` confirmed, detached)
- Worktree: `/workspace/snow/.claude/worktrees/agent-ada194fcda6ce77af`
- Question: what breaks the site or the scheduled job at 2am, or quietly serves wrong or stale data?
- Repro files: `pipeline/tests/test_oncall_sre.py` (12 tests: the 8 named `test_gap_*` fail at this commit by design, and the other 4 pass and record behavior that is confirmed but not tied to a spec) and `scratch/tiles_down.cjs` (Playwright). Both are copied to `adversarial/loop2/repro/on-call-sre/`.
- `git diff` shows no product-code changes. `git status` lists only the two untracked files I added: `pipeline/tests/test_oncall_sre.py` and this report.
- Live calls: 2 of the 20 allowed. Both went to Open-Meteo from this container: one Previous Runs request for 5 stations and one forecast request for 20 stations. None went to NRCS.

## 1. Attack list, ranked by likely impact

1. Slow upstreams that keep the per-read timeout alive: a body that trickles in (the existing gate covers this), a status line or headers that trickle in, a server that never sends anything, and DNS. Do `timeout`, `seconds` and STEP_SECONDS actually bound wall time?
2. What the workflow's backstop leaves behind when the forecast step hits `timeout-minutes: 20` with `continue-on-error: true`: is last-good republished, and what is in the Pages artifact?
3. The Open-Meteo daily budget when the cache misses on every run (an Actions cache outage) and pushes or manual runs also happen (ruling Q2).
4. NRCS answers 200 with nothing usable. What does `build_data.py` publish, and who would notice?
5. Signals: who sees `::warning::` annotations on a green run? Can the cron stop silently?
6. Deadline ordering on a slow Open-Meteo day: the once-a-day history fetch against the NRCS observation fetch.
7. Fallback consistency: does every path that fails try last-good first (ruling Q6)?
8. Workflow validity: pinned SHAs, action input names at those SHAs, the wasm-bindgen version lookup, cache save and restore semantics, per-job permissions, how a cancelled step is signaled.
9. Rollback and kill switch: can the documented rollback deploy while an upstream is down?
10. Front end at 2am: basemap tiles down, NRCS down, forecast.json missing.
11. Tests that gate the deploy: could a date-dependent test fail a scheduled deploy on some future date?

## 2. Confirmed findings

### SRE2-1 (medium): a server that trickles its status line or headers is not bounded by any deadline, including the forecast step's 10-minute promise

The fix for slow reads covers only the body. `fetch_json` passes `timeout` to `urlopen`, which bounds each socket read. `urlopen` itself reads the status line and headers one line at a time and has no overall clock. A server or proxy that sends one header byte every 0.2 s (always inside the per-read timeout) holds the request for as long as it likes. The run deadline (`Budget.seconds`) and NRCS's `seconds` don't help either, because they only decide whether a *new* request may start.

- `pipeline/guards.py:75` `with opener(request, timeout=seconds) as r:` runs before `read_body` starts its clock (`guards.py:58-60`, which says "a server that sends one byte at a time could otherwise keep a request open indefinitely", but it guards only the body).
- `pipeline/openmeteo.py:132` "`timeout` bounds each attempt as a whole (not just each socket read)." This is false for the status line and headers.
- `pipeline/snotel_api.py:16` "Each try must finish within `timeout` seconds as a whole". This is false in the same way.
- `README.md:101-102` "The forecast step sends no new request after 10 minutes ... so a slow or rate-limited upstream can't hold up the site". It holds for new requests, but not for the one already open.
- Spec items: P11 ("an overall deadline, not only per-call timeouts"), F2 (NRCS slow: "never hit the 45-min kill"), and the code's own contract. The ruling on loop-1 SRE questions puts a forecast-step deadline in scope.
- Reproduction, `python -m unittest test_oncall_sre` in `pipeline/tests`. Each test below fails, and the server's trickle length sets the observed time:
  - `test_gap_open_meteo_header_trickle_runs_past_the_attempt_timeout`: `om.get(..., tries=1, timeout=1)` took **8.0 s**, which is the full trickle.
  - `test_gap_open_meteo_status_line_trickle_runs_past_the_attempt_timeout`: **6.0 s** with `timeout=1`.
  - `test_gap_budget_deadline_does_not_bound_a_header_trickle`: `Budget(seconds=2)` let one request run **8.0 s**.
  - `test_gap_nrcs_seconds_bound_does_not_cover_a_header_trickle`: `get_json(timeout=1, seconds=2)` ran **8.0 s**.
  - `test_gap_forecast_step_overruns_its_deadline`: `build_forecast.build(..., seconds=2)` took **10.0 s**, again the full trickle.
- Effect:
  - Forecast step: only the workflow's 20-minute step timeout stops it, and that leads to SRE2-2.
  - `build_data.py`: only the 45-minute job timeout stops it, so the job is killed and nothing deploys. That fails closed, but slowly.

### SRE2-2 (medium): when the forecast step hits its step timeout, the site deploys with no forecast.json even if a last-good forecast under a day old is in the cache

The workflow says the step timeout and `continue-on-error` are "a backstop so nothing in it can fail the deploy" (`deploy.yml:91-96`). The deploy does go ahead, but without the documented fallback:

- On a step timeout, the runner signals only the step's shell. `actions/runner` `src/Runner.Sdk/ProcessInvoker.cs` sends `kill(_proc.Id, SIGINT)`, waits 7.5 s (`_sigintTimeout`), then sends SIGTERM. The shell is `bash -eo pipefail <script file>`, so python is its child and receives neither signal.
- Bash waits through the SIGINT, dies on the SIGTERM, and python keeps running as an orphan, still stuck, while "Save forecast cache" and "Build site" run.
- `fallback()` is never reached. Even if python had received the SIGINT, `build_forecast.py:320` `except Exception as e:` doesn't catch `KeyboardInterrupt`. I checked this separately: the stderr ended in `KeyboardInterrupt` and no forecast.json was written.
- Result: `web/dist` has no `forecast.json`. The page shows "forecast.json didn't load" (`App.tsx` NO_FORECAST) even though a last-good forecast 3 hours old was available.
- This violates README.md:97-98 ("republishes the last good forecast (under a day old)"), F7/C30 and ruling Q6. There is also a smaller side effect: the orphan may still be writing `.cache/forecast` while the cache-save step archives it.
- Reproduction: `StepTimeoutKill.test_gap_step_timeout_leaves_no_forecast_although_last_good_is_fresh`. It runs the step through `bash --noprofile --norc -eo pipefail <file>` against a server that trickles its headers, then sends SIGINT, waits 7.5 s and sends SIGTERM, exactly as the runner does. It fails with: "no forecast.json when Build site runs (python still running: True); the 3 h old last-good was never republished".
- Prerequisite: something in the step that SRE2-1 leaves unbounded, or a DNS hang (suspicion U1).

### SRE2-3 (low-medium): nine cold runs in one UTC day exceed 10,000 Open-Meteo calls

- `build_forecast.py:52` `COLD_RUN_CALLS_CAP = 1_200  # a run without the cache can't know today's spend: 8 such runs still stay under 10,000`.
- Pushes to main and manual dispatches are full runs too (`deploy.yml:3-8`). A cold run can't count them, because the ledger lives in the cache that missed.
- If the Actions cache misses all day (a cache-service outage, or restore failing) and there is one push, the day reaches **10,785 calls**.
- This violates ruling Q2 ("under 10,000/day **including** the cache-miss case") and P12.
- Reproduction: `ColdRunsAndPushes.test_gap_cache_service_down_all_day_plus_one_push`, which uses the existing `test_budget` harness: 8 cron runs plus 1 push, each starting without a cache.
- Likelihood: low. It needs a cache outage lasting a day and a push on the same day. The cap leaves no room for any run beyond the 8 scheduled ones.

### SRE2-4 (low): no qualifying forecast station publishes "unavailable" without trying last-good

- `build_forecast.py:236-238` `if not sts: write_unavailable(out_dir, f"no stations in {','.join(states)}", now)`. Every other failure path goes through `fallback()`, which tries last-good first.
- Plausible trigger: NRCS drops or renames `elevation`. `build_data.py:122` then writes `elev: 0` for every station, `forecast_stations` filters all of them out, and the forecast goes "unavailable" while a last-good forecast 3 hours old sits unused.
- Spec items: ruling Q6 ("should try last-good first") and F7.
- Reproduction: `NoForecastStations.test_gap_no_qualifying_station_skips_last_good` (it gets 'unavailable' where 'stale' was expected).

### SRE2-5 (low): the basemap failing leaves a blank map with no message; the list still works

- I routed `tiles.openfreemap.org` and the terrain tiles to 503 in Playwright against `vite preview`. The ranked list rendered all 5 sites, and the NRCS banner and Retry worked. The map area stayed empty with no text, and markers never appeared because they are added only in `SnowMap.tsx:41` `m.on("load", ...)`. The console shows `AJAXError: Service Unavailable (503): https://tiles.openfreemap.org/styles/positron`, and the page has no error handler.
- Spec items: F35 ("map shows a message", ASSUMED) and T16. It is still NOT FOUND, as it was at the older commit.
- Reproduction: `scratch/tiles_down.cjs` (run as `NODE_PATH=/opt/node-tools/node_modules node tiles_down.cjs <web dir> <png>` after `npm run build`). Output: `rowsWithSiteName: 5, mentionsMap: false`.

## 3. Confirmed behavior that needs a decision (no spec violation at this commit)

### SRE2-Q1: NRCS answering 200 with nothing usable replaces a good snapshot with an empty or all-stale map, and the deploy shows green

- If every state returns `[]`, `build_data.build` writes `stations.json = []`, exits 0 and deploys. The data endpoint returning `{}` for every batch ships every station as `stale` with `depth: null`. The only signal is a `::warning::` (`build_data.py:14`, `:158-161`).
- Reproduction: `SnapshotWithNoData.*`. Both tests pass, which records the behavior.
- Q12 (the completeness gate) is UNDECIDED, so I'm not reporting this as a bug. It is the snapshot-side counterpart of the loop-1 ruling that a 0-station engine build is a failure. **Question for the user:** should the 0% case (no stations, or no station with any value) fail the build step, so the previous deploy stays live?

### SRE2-Q2: nobody would notice a broken forecast or a thin snapshot

- Forecast "unavailable" or "stale", a crashed forecast step (hidden by `continue-on-error: true`), and thin-snapshot warnings all end up as annotations on a run that GitHub reports as **successful**. GitHub sends failure emails only for failed runs.
- The forecast could stay "unavailable" for a week with no notification. There is no external check on the deployed site, such as the age of meta.json or the status in forecast.json.
- No spec item requires alerting (W1 lists the run log as the audit record). This is an operational gap for the user to decide on.

### SRE2-Q3: the cron can stop on its own

- GitHub disables scheduled workflows in public repositories after 60 days with no repository activity. After an off-season with no commits, "Data refreshes every 3 hours" (C54) stops silently. The page then shows a snapshot that keeps getting older, and the browser's live NRCS data papers over most of it.
- There is no keepalive and no note in the README. This is GitHub policy, not something I could reproduce here.

### SRE2-Q4: the documented rollback needs NRCS to be up (Q15 is doc-only)

- README.md:133-135 says to roll back by reverting on `main`. Every run, including a re-run of an old run, executes `build_data.py` against live NRCS before the deploy job (`deploy.yml:76-77`; `deploy: needs: build`). During an NRCS outage there is no way to redeploy a known-good site.
- The existing `test_budget.test_data_endpoint_down_fails_the_step` shows the step failing. The README should say that a rollback depends on NRCS being up.

### SRE2-Q5 (low): on a slow Open-Meteo day the history fetch starves the observation fetch

- Step 2 (history) runs before step 3 (NRCS observations) and shares STEP_SECONDS (`build_forecast.py:249-276`). I measured one live Previous Runs request for 5 stations at **14.3 s** (2.2 MB) and a forecast request for 20 stations at 1.4 s.
- I simulated the 18 history requests at different latencies on a virtual clock:

  | Latency per request | Time left for observations | Observation batches sent |
  |---|---|---|
  | 14.3 s (measured) | 288 s | 4 |
  | 25 s | 115 s | 4 |
  | 33 s | none | 0 |

  At 33 s per request, the run is graded with history but no observations, published as `ok`, and promoted to last-good (F6 allows this; logged only).
- Reproduction: `ObservationsStarved.test_slow_history_day_skips_every_observation_batch`. It passes, which documents the behavior.
- At today's measured latency the history day has about 48% headroom.

## 4. Suspicions (not reproduced)

- **U1, DNS.** `urlopen`'s timeout doesn't cover `getaddrinfo`. In practice glibc's resolver timeouts (5 s with 2 attempts by default) bound it, so this probably isn't unbounded on a GitHub runner. If it does hang, SRE2-2 follows.
- **U2, retries multiplying on a failing NRCS data endpoint.** In `build_data.py`, `ThreadPoolExecutor.map` runs all ~34 batches with 4 tries each before the exception surfaces. That is about 136 requests against P16's 60. If each request hangs for its 120 s timeout, that adds up to about 75 minutes, so the job hits its 45-minute timeout and is killed rather than failing fast (F2). Ruling Q14 says no overall upstream deadline is required, so I'm listing this only.
- **U3, a cache restored from an older entry.** If a run's cache save fails, the next run restores the entry before it, whose ledger undercounts today's calls. That is bounded by DAILY_CALLS_CAP's 2,000 headroom, and I didn't test it.

## 5. What held up

- **Pinned actions:** All 9 SHAs equal their tag or branch heads today (`git ls-remote`): checkout v4, setup-python v5, setup-node v4, rust-toolchain `stable`, rust-cache v2 (annotated tag, peeled), install-action v2, cache v4, upload-pages-artifact v3 and deploy-pages v4.
- **Action input names, read at the pinned SHAs:**
  - cache/restore: `path`, `key`, `restore-keys`
  - cache/save: `path`, `key`
  - rust-toolchain: `toolchain`, `targets` (`toolchain` is required when pinned by SHA, and it is set)
  - install-action: `tool`; `wasm-bindgen@0.2.130` is in its manifest
  - rust-cache: `workspaces`
- **wasm-bindgen version lookup:** The step's grep/sed command returns `0.2.130`, which matches the locally installed CLI.
- **Cache save cannot fail the job:** In `actions/cache` `src/saveImpl.ts`, every error, including a missing path, becomes `logWarning`. The `if: always() && steps.forecast-cache.outcome == 'success'` condition saves after a later step fails, and the step is skipped when the job died before restore. Keys are unique per run and attempt, so there is no reservation collision. `restore-keys: forecast-` returns the newest entry.
- **Concurrency and permissions:** The `pages` group with `cancel-in-progress: false` serializes runs, so no two forecast runs share a cache. Permissions are per job: `contents: read` for build, `pages`/`id-token` for deploy only.
- **Silent server:** A server that accepts and never sends is bounded by the socket timeout (`test_silent_server_is_bounded_by_the_socket_timeout`, under 2.5 s). The body trickle stays bounded (existing gate).
- **Engine failures:** A hanging engine (`models` 60 s, `build` 60-600 s), a non-zero exit, SIGKILL and a 0-station build all fall back (existing tests pass). The deadline arithmetic keeps the step at or under about 12 minutes when no request hangs.
- **Fallback and cache safety:** Last-good is rejected when it is over 24 h old or dated in the future. Cache files that are corrupt or non-finite lead to a refetch. A corrupt ledger means a cold run held to 1,200 calls.
- **Tests that gate the deploy are not date-sensitive:** The pipeline (110 tests), the web suite (143 tests, with WASM built as in CI) and the Rust tests all pass. I re-ran the web suite with the wall clock shifted +30, +120, +200, +290 (across the Oct 1 water-year boundary) and +400 days; all passed. No Rust test reads the system clock.
- **Front end with every upstream down:** With NRCS at 503 and forecast.json at 404, the page shows "Couldn't reach NRCS. Showing snapshot from 10 hr ago." with Retry, and the list is ranked. It does not get stuck loading. Same-origin JSON has a 30 s timeout (`data.ts:7`), and live NRCS uses `AbortSignal.timeout(20s)`.
- **Hourly and daily limits:** These stop the run at once (`stop=True`). Two failed batches in a row stop the endpoint. Every retry is counted in the budget and the ledger (existing `test_budget` passes).

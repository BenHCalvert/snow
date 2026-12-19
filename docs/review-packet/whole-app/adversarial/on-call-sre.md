# Adversarial review: On-call SRE

- Pinned SHA: `46ea64769de440d5acfa8d96f2eb5a0cffb4925b` (checked with `git rev-parse HEAD`)
- Worktree: `/workspace/snow/.claude/worktrees/agent-a73220f646de4269e`
- Spec: `docs/review-packet/whole-app/specs.md`, including the interim rulings table
- Question asked: what breaks the site or the scheduled job at 2am, or quietly serves wrong or stale data with nobody noticing?
- Live API calls: **0**. Every upstream was simulated: injected openers on a virtual clock, a local socket server that sends one byte at a time, and a fake engine binary.
- Repro files (copied with repo-relative paths kept) are in `docs/review-packet/whole-app/adversarial/repro/on-call-sre/`:
  - `pipeline/tests/test_sre_adversarial.py`: 18 tests. 14 fail on purpose (each failure reproduces a finding); 4 pass (behavior that held up, or documentation of current behavior).
  - `pipeline/tests/sre_fixtures/fake_engine.py`: a `snow-engine` stand-in. Set `FAKE_ENGINE_MODE` to `ok`, `exit1`, `hang`, `models_fail`, `models_hang` or `sigkill`. Set `FAKE_ENGINE_CAPTURE` to save the engine input.
  - `web/src/sre_stale.test.ts`: a vitest check of how long an old `ok` forecast keeps ranking stations.
- How to run, from the worktree root:
  - Pipeline: `python3 -m unittest discover -s pipeline/tests -p 'test_sre_*.py' -v`. `cargo build --release` in `engine/` first, for the one real-engine test.
  - Web: `cd web && npx vitest run src/sre_stale.test.ts`.
  - **Do not commit the pipeline repro into `pipeline/tests` as it is.** CI runs `unittest discover` on that folder, and the failing repros would block every deploy.
- The existing suites still pass: pipeline 31 tests OK.

## 1. Failure scenarios tried, ranked by impact

| # | Scenario | Why it matters at 2am |
|---|---|---|
| 1 | The Open-Meteo Previous Runs API hangs, or answers with hourly 429s, on the first run of a UTC day | The step can outrun the 45-minute job limit. If it does, nothing deploys and no cache is saved, so the same thing repeats on every run that day. |
| 2 | The Open-Meteo Forecast API hangs | Same chain as #1 |
| 3 | The engine `build` hangs for more than 600 s | The step is documented as "never fails the deploy" |
| 4 | Open-Meteo returns 200 but every station is unusable (for example after a schema change) | The good last-good copy is overwritten with an empty forecast |
| 5 | The cache is lost (any failed or cancelled run) | Open-Meteo daily budget |
| 6 | Previous Runs returns fast 5xx errors | Retry amplification and step time |
| 7 | Engine `models` fails while a fresh last-good exists | Fallback order |
| 8 | Part of the history fetch fails | The history fallback reads a file that was just deleted |
| 9 | An upstream sends a slow trickle of bytes | Per-read timeout vs per-request deadline |
| 10 | The NRCS data endpoint hangs | Data-step time |
| 11 | NRCS returns 200 with empty data, or a state returns zero stations | Wrong data deploys with nothing flagged |
| 12 | Forecast unavailable or stale | Is anyone alerted? |
| 13 | The job stops running (NRCS outage, job killed, cron disabled) | An old `ok` forecast is shown as current |
| 14 | A bad deploy needs a rollback or hotfix during an NRCS outage | No fast rollback, no kill switch |
| 15 | The engine is killed by a signal (OOM) or exits non-zero | Fallback path |
| 16 | The cron runs late, or is skipped or disabled | Staleness without notice |

## 2. Confirmed findings

Severity reflects what happens on the live site.

### SRE-1 (High): a hung or rate-limited Open-Meteo makes the forecast step outrun the 45-minute job. Nothing deploys, and the job never recovers on its own.

- **Reproduction:** tests in `ForecastStepWallTime`, 87 Idaho stations, virtual clock, fake engine:
  - **Previous Runs API hangs** (each attempt waits out the 120 s timeout): the step runs **163.5 min** (18 history batches x 545 s).
  - **Previous Runs API returns hourly 429s:** the step runs **91.5 min** (18 x (4 x 60 s + 65 s backoff)).
  - **Forecast API hangs:** the step runs **45.4 min** (5 batches x 545 s) before falling back. That alone is past `timeout-minutes: 45`, before counting the ~10 minutes of setup, tests and builds ahead of it.
- **Code:**
  - `pipeline/openmeteo.py:97`: "`def get(url, query, budget, tries=4, backoff=5.0, timeout=120, opener=urllib.request.urlopen, sleep=time.sleep):`"
  - `pipeline/openmeteo.py:114`: "`sleep(60)  # minutely or hourly limit: wait out the window`"
  - `pipeline/openmeteo.py:118`: "`sleep(backoff * 3 ** i)`"
  - `pipeline/build_forecast.py:40`: "`HISTORY_BATCH = 5  # ~21 calls per station`" (18 sequential batches)
  - `.github/workflows/deploy.yml:22`: "`timeout-minutes: 45`"
  - `fetch_batched` never stops after repeated timeouts. It only short-circuits on "daily" (`openmeteo.py:137`).
- **Cascade:**
  1. GitHub cancels the job at 45 minutes. Pages is not deployed, so the NRCS snapshot also stops updating, even though NRCS is healthy.
  2. `actions/cache@v4` saves only when the job succeeds (its `action.yml`: `post-if: "success()"`, checked on raw.githubusercontent.com), so today's history is never stored.
  3. Every later run that UTC day fetches history again and is killed again.
  4. The site stays frozen until Previous Runs recovers. The "never fails the deploy" fallback never gets a chance to run.
- **Violates:**
  - C30 and F7 (SOURCE, `README.md:97-98`: "without failing the deploy")
  - F11 (SOURCE)
  - Ruling Q6 ("no forecast failure may fail the deploy")
  - P10 (`build_forecast.py` <= 10 min)
- **Spec note:** ruling Q14 says "No overall upstream deadline required". The behavior still breaks Q6, which does not require a deadline. Capping per-batch retries or timeouts, or stopping after N consecutive timed-out batches, would satisfy Q6 without one. The orchestrator should confirm that Q14 does not rule that out.

### SRE-2 (High): an engine `build` hang fails the step and the deploy

- **Reproduction:** `EngineFailures.test_engine_build_hang_falls_back_instead_of_raising`. The fake engine sleeps, and `subprocess.run` is wrapped to cap the timeout at 1 s, which follows the same code path as the real 600 s. `subprocess.TimeoutExpired` escapes `build()` even though a 3-hour-old last-good exists. `forecast/` had already been deleted.
- **Code:**
  - `pipeline/build_forecast.py:217-218`: "`res = subprocess.run([str(engine), "build", "--input", str(inp), "--out", str(out_dir)],`" / "`capture_output=True, text=True, timeout=600)`". Nothing catches it.
  - `pipeline/build_forecast.py:215-216` deletes `forecast/` first.
- **Violates:** F15, C30, ruling Q6.
- **Related:** a hostile Open-Meteo time axis (T9/F40, `hourly.rs:135`) that makes the engine allocate and thrash, rather than be OOM-killed, ends up here too.

### SRE-3 (High): a run where every station fails publishes `status: "ok"` with 0 sites and overwrites the good last-good copy

- **Reproduction:** `CacheIntegrity.test_all_stations_failing_does_not_replace_a_good_last_good`, with the real release engine.
  - Run 1 is good: 1 site.
  - Run 2, 3 hours later: Open-Meteo answers 200, but every location has an empty `hourly.time`. The engine exits 0 with `status=ok`, `sites=0`, and the station listed under `failed`. `save_last_good` replaces the copy from run 1.
  - Run 3, 6 hours after the good build: Open-Meteo is down. The site republishes **0 sites** marked "stale", although a 6-hour-old good forecast existed.
  - I also ran the engine CLI directly: 4 of 4 stations failed, `rc=0`, `status ok`.
- **Code:**
  - `engine/src/publish.rs:312`: "`status: "ok",`" (unconditional)
  - `pipeline/build_forecast.py:221-223`: "`if res.returncode != 0:`" ... "`save_last_good(cache, out_dir)`"
- **What visitors see:** the "Forecast snow" ranking is all "–". Every Idaho panel says "next on the list" (inventory N5).
- **Violates:** F7, W4 and W5 (the 24-hour fallback must be a good forecast), and C30 in spirit.
- **Decision needed:** the partial case is ruling Q7, which is UNDECIDED. This is its 0% extreme. Whether "0 stations built" should count as an engine failure (F14) needs that decision.

### SRE-4 (Medium-High): losing the cache breaks the daily Open-Meteo budget, and any failed or cancelled run loses it

- **Reproduction:** `CacheIntegrity.test_history_cache_lost_each_run_breaks_daily_budget`, using the code's own `query_weight` with 8 models and 87 stations.
  - Per run: forecast 348, history 1,849.
  - Normal day: **4,633**. The docs say ~2,800.
  - If the cache is lost on every run: **17,579 per day**.
- **Code:**
  - `.github/workflows/deploy.yml:76-80`: "`key: forecast-${{ github.run_id }}`" plus `actions/cache` `post-if: success()`
  - `pipeline/build_forecast.py:183-194`
- **Triggers:** any run that fails after the forecast step (`npm run build`, the Pages upload), and any run cancelled by the job timeout (SRE-1), leaves the next run with a cache miss.
- **Violates:** P12, and ruling Q2 ("under 10,000/day **including** the cache-miss case"). The 4,633 vs ~2,800 gap is a doc fix (Q2).

### SRE-5 (Medium): fast 5xx errors from Previous Runs get 4x retries and 20 minutes of sleep, and nothing is cached

- **Reproduction:** `ForecastStepWallTime.test_previous_runs_503_retries_amplify_calls_and_time`. One run spends **20.4 min** and sends **7,745 weighted calls**, against ~2,200 nominal.
- Nothing is cached when every batch fails (`build_forecast.py:193` "`if got:`"), so every run that day repeats it.
- **Code:** `pipeline/openmeteo.py:115-118`. All non-400/404 errors are retried 4 times, regardless of how many batches before them already failed.
- **Violates:**
  - P10: 20 minutes for the step, and with the other steps the job lands around the 30-minute p95 accepted under Q14.
  - P12: < 10,000/day "including retries", if Open-Meteo counts failed requests. Whether it does is unverified; see S2.

### SRE-6 (Medium): when the engine `models` call fails, the step writes "unavailable" without trying last-good

- **Reproduction:** `EngineFailures.test_engine_models_failure_tries_last_good_first`. With a 3-hour-old last-good present, the step writes `unavailable`.
- **Code:** `pipeline/build_forecast.py:162-166`: "`models = engine_models(engine)`" / "`except Exception as e:`" / "`write_unavailable(out_dir, f"engine not available: {e}", now)`"
- **Violates:** F13 (SOURCE: `build_forecast.py:14`), ruling Q6 (fixable).

### SRE-7 (Medium): when part of the history fetch fails, the step deletes yesterday's history before reading it

- **Reproduction:** `CacheIntegrity.test_partial_history_failure_uses_yesterdays_history`. Yesterday's file has both stations. Today, station A succeeds and station B gets a 503. The engine input for B has `history: null`, and the cache afterwards holds only `history-2026-12-18.json.gz`.
- **Code:**
  - `pipeline/build_forecast.py:193-194`: "`if got:`" / "`save_history_cache(cache, day, history)`"
  - `pipeline/build_forecast.py:87-89`: "`old.unlink()`"
  - `pipeline/build_forecast.py:197`: "`old = latest_history_cache(cache)`", which now reads today's file
- **Violates:** F11 (SOURCE, `build_forecast.py:196`: "Yesterday's history is still a fine record of skill").
- **Effect:** those stations quietly fall back to regional or prior weights for the rest of the day.

### SRE-8 (Medium): timeouts bound each socket read, not the request, so a trickling upstream keeps a request alive indefinitely

- **Reproduction:** `PerReadTimeout`, with a real local socket server that sends one byte every 0.25 s.
  - `snotel_api.get_json(timeout=1, tries=1)` took **3.8 s**.
  - `openmeteo.get(timeout=1, tries=1)` took **3.8 s**.
  - At the production `timeout=120`, there is no upper bound at all.
- **Code:**
  - `pipeline/snotel_api.py:18`: "`with urllib.request.urlopen(req, timeout=timeout) as r:`"
  - `pipeline/openmeteo.py:105`: "`with opener(urllib.request.Request(full, headers=UA), timeout=timeout) as r:`"
- **Violates:** F2 ("finish inside P10 or fail fast; never hit the 45-min kill").
- **Effect:** a trickling Open-Meteo or NRCS response leads to SRE-1's outcome.

### SRE-9 (Low-Medium): a hung NRCS data endpoint costs about 17 minutes before the data step fails

- **Reproduction:** `DataStepWallTime.test_nrcs_data_hang_fails_only_after_two_full_retry_cycles`. 840 stations, 4 workers, per-thread virtual time: **20 requests, ~17 virtual min** before the `TimeoutError` comes out.
- Earlier, I expected all 34 batches to run. `Executor.map` cancels the queued batches, but the in-flight ones still finish their four 120 s tries.
- **Code:**
  - `pipeline/snotel_api.py:14`: "`def get_json(url, timeout=120, tries=4):`"
  - `pipeline/build_data.py:36`: "`with ThreadPoolExecutor(4) as ex:`"
- **Outcome:** fails closed, as F1 requires, but slower than P10 (10 min). A hung station-list endpoint fails after 498 s (arithmetic: 4 x 120 s plus 3+6+9 s, sequential).
- **Violates:** P10 and F2 (fail fast). It does not hit the 45-minute kill.

### SRE-10 (Medium): wrong or stale data deploys green, and nobody is told

- **Reproduction 1:** `DataCompleteness.test_nrcs_200_with_empty_data_publishes_an_all_stale_site`. NRCS returns 200 with no data. `build_data.py` exits normally, with `meta = {"stations": 100, "reporting": 0}`. All 840 stations would deploy faded as "stale", replacing a good snapshot.
- **Reproduction 2:** `test_a_state_returning_no_stations_is_dropped_silently`. A state that returns `[]` disappears from the site.
- **Reproduction 3:** `EngineFailures.test_forecast_outage_exits_zero_with_only_a_warning`. A forecast outage exits 0 with only "`::warning::Forecast is unavailable`" on stdout.
- **Why nobody notices:** GitHub sends failure emails only for failed runs, and only to the person who last edited the cron line. A green run with `reporting: 0`, or with forecast `unavailable` for days, alerts no one.
- **Code:**
  - `pipeline/build_data.py:84-85` (the `reporting` count is computed and never checked)
  - `pipeline/build_forecast.py:235-236`: "`print(f"::warning::Forecast is {status}; the site deploys without a fresh forecast.")`"
- **Violates:**
  - T7 and F5 (ASSUMED; ruling Q12 is UNDECIDED, so a gate that blocks the deploy is not fixable without the user).
  - No spec item requires alerting. That is a **spec gap**. A non-blocking signal (for example a step summary, or a separate monitor job that fails when `reporting/stations` is low or the forecast has been `unavailable` for more than N runs) would not block deploys and is the user's call.

### SRE-11 (Medium): when the job stops, an old `ok` forecast keeps ranking stations for up to 5 days with no age shown

- **Reproduction:** `web/src/sre_stale.test.ts`, run against the engine's own fixture. `usable()` accepts it, and `next72()` still returns a value from a **120-hour-old** build.
- **Why it happens:** the 24-hour cap (F39) is enforced only inside `build_forecast.py`, which needs the job to run. The job stops whenever NRCS is down (F1), the job is killed (SRE-1), or the cron is disabled (S1). The deployed `forecast.json` keeps `status: "ok"`, and the list shows no forecast age. The detail panel does show "Updated X ago" and refreshes itself from the browser after 6 hours, so only the ranking is affected.
- **Code:**
  - `web/src/forecast.ts:96-97`: "`i != null && (i.status === "ok" || i.status === "stale") && i.sites != null;`" (no age check)
  - `web/src/forecast.ts:116`: "`return have >= 65 ? ...`"
- **Violates:** F39 and C30 in intent (SOURCE `README.md:97`: "(under a day old)"). Ruling Q5 (no new warning threshold) is UNDECIDED, so treat this as a decision for the user, not a fix.

### SRE-12 (Medium): there is no fast rollback or kill switch, and every deploy path depends on NRCS and Open-Meteo

- **Reproduction:** `DataStepWallTime.test_any_deploy_requires_nrcs`. With NRCS down, `build_data.build` raises, and the job has no other path.
- **Code:** `deploy.yml:71-72` has no input to skip the data fetch, and push and dispatch run the whole pipeline.
- **Consequences:**
  - During an NRCS outage, neither a revert nor a hotfix (for example to stop browser calls to Open-Meteo or NRCS, K13) can deploy.
  - Every rollback also spends ~348 Open-Meteo calls, or ~2,200 on a cache miss.
  - `actions/upload-pages-artifact@v3` keeps artifacts for 1 day by default (`retention-days` default `"1"`, checked in its `action.yml`), so re-deploying an older artifact is not available.
- **Violates:** W1 ("MISSING documented rollback") and Q15 (doc only: document this limitation).

## 3. Suspicions (not confirmed by a test)

- **S1: The cron disables itself after 60 days.** GitHub disables scheduled workflows in public repositories after 60 days with no repository activity (Pages on a free plan needs a public repository). Scheduled runs do not count as activity. Mid-season, the site would freeze. NRCS live data hides it in the header, the forecast ages out of the ranking after about 5 days (SRE-11), and nothing alerts anyone. I could not check the repository's visibility from here.
- **S2: Failed Open-Meteo requests may count toward the daily limit.** If they do, SRE-5's 7,745 weighted calls per failing run would use up the 10,000/day limit within two runs. The forecast would then get "daily limit" errors until UTC midnight. I did not test this against the live API (it would use up a real quota).
- **S3: Snapshot metrics go stale behind a reassuring header.** When the browser's live fill succeeds, the header reads "Live hourly readings · updated just now" (`live.ts:179`). Meanwhile 7-day SWE change, 3-day temperatures and the season chart are as old as the last successful job. Only the footer shows the snapshot time. Found by reading the code (`live.ts:80-102` overlays only depth, SWE, `pctMed` and `dDepth3`); there is no browser test. Q5 is UNDECIDED.
- **S4: The deploy job has no `timeout-minutes`** (`deploy.yml:93-101`; the GitHub default is 360). `deploy-pages` has its own 10-minute default, so the risk is low.
- **S5: Hourly limit.** A cache-miss run (2,200), plus a push or dispatch in the same hour, plus retries, could pass Open-Meteo's 5,000/hour limit. The 429 path then becomes SRE-1. The client's `Budget` (`openmeteo.py:34`) tracks only a per-minute window.

## 4. What held up

- **Engine exits non-zero:** the step republishes last-good as stale and copies `forecast/` back (`test_engine_nonzero_exit_republishes_last_good`). F14 holds.
- **Engine killed by SIGKILL** (the OOM-killer case): `returncode` is -9, so the stale fallback is used (`test_engine_killed_by_signal_republishes_last_good`).
- **Engine missing:** `unavailable`, exit 0 (existing `test_missing_engine_is_unavailable_not_a_crash`, plus my subprocess run of `main()`).
- **All forecast batches fail fast:** stale if the last good copy is under 24 hours old, otherwise unavailable. The 24-hour age cap is enforced at build time (existing tests; F7, F39).
- **Daily-limit errors:** no retry, and the remaining batches are skipped (existing tests; F8).
- **NRCS down:** `build_data.py` fails closed, and the previous site stays (F1).
- **The engine writes `forecast.json` after the detail files** (`main.rs:33-40`, read): a killed engine never leaves an index pointing at missing files.
- **The engine creates `forecast/` even when every station fails** (`main.rs:34`, observed), so `save_last_good`'s `copytree` cannot crash on a missing directory.
- **History is fetched once per UTC day on success**, and later runs reuse it (existing test). The 03:17 run picks up history if the 00:17 cron is late or skipped.
- **`concurrency: pages`** prevents two deploys from overlapping.
- **The detail panel shows forecast age** and refreshes in the browser after 6 hours (`ForecastPanel.tsx:30`, `:107`, `:162`). Only the ranking lacks an age (SRE-11).

## 5. Questions for the orchestrator (not blocking)

1. Ruling Q14 ("No overall upstream deadline required") and ruling Q6 ("no forecast failure may fail the deploy") pull against each other for SRE-1 and SRE-8. Is a fix that bounds retries or timeouts per batch, or stops after N consecutive timeouts, acceptable under Q14?
2. SRE-3 is the 0% case of the UNDECIDED ruling Q7. Should "engine built 0 stations" count as an engine failure (F14), or wait for the user?
3. SRE-10 and SRE-11 call for alerting or an age warning. Both depend on UNDECIDED rulings (Q12, Q5). Should a non-blocking monitor (one that warns but never blocks a deploy) be proposed to the user?

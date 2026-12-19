# Loop-2 fixes: pipeline and CI

- Worktree: `/workspace/snow/.claude/worktrees/agent-afb26409d9e48e002`
- Branch: `fix/loop2-pipeline`, based on `0e1bc12`. Commits are local only.

## Commits

| SHA | Subject |
|---|---|
| e9a5316 | Pipeline: bound every upstream request by wall-clock time |
| b07fb9b | Pipeline: stop the forecast step itself and always leave a forecast |
| 7aad68d | Pipeline: keep the Open-Meteo day under 10,000 when the cache fails |
| 9249b1d | Pipeline: keep hostile upstream input to the record it touches |
| a99cde2 | Pipeline: snotel-data CLI stops retrying bad requests, clearer errors |
| f60b78b | Pipeline: stop sending NRCS batches once one has failed |
| 5ce532e | Pipeline: warn only when --ensure had to publish; restore handlers |
| f31c134 | Pipeline: test the forecast step the way the runner stops it |

## Findings

- **SRE2-1: FIXED.** `guards.fetch_json` runs each request in a daemon thread and stops waiting at the deadline. This covers the status line, the headers, DNS and the body.
- **OR-1: FIXED.** The per-request deadline was already capped at the time left in the run. With SRE2-1 fixed, it now holds in real time: `build(seconds=2)` against a server that trickles its headers ends in under 6 s.
- **SRE2-2: FIXED.**
  - The script stops itself at `HARD_SECONDS` (14 min) and on SIGTERM or SIGINT, and falls back to last-good in each case.
  - `deploy.yml` runs it as `timeout --kill-after=30s 15m python ...`, which finishes before the 20-minute step timeout, so no orphaned process is left to write to the cache.
  - A new always() step runs `build_forecast.py --ensure` after the cache save.
  - last-good is swapped in whole, so a stop part-way through can't leave it half-copied.
  - One test runs the real `run:` line from the workflow the way the runner does.
- **SRE2-4: FIXED.** When no station qualifies, the step goes through `fallback()`, so it tries last-good first.
- **UGC2-1, SA2-2: FIXED.** The ledger now records when it was saved. A ledger from an earlier day is trusted only if it was saved in the last 5 h. Otherwise the run treats today's spend as unknown.
- **UGC2-2, SRE2-3: FIXED.** A run whose spend is unknown:
  - fetches no history (it uses the newest cached history, or prior weights)
  - sends only the forecast, about 350 calls (the cap stays 1,200)
  - leaves a ledger that blocks history fetches for the rest of the day and assumes the cap is spent, except what the day's remaining cron runs need.
- **UGC2-3: FIXED.** When the cap can't cover the whole forecast, the run republishes last-good. It does this before sending any request, and also when retries run into the cap.
- **Daily totals from the repro cases** (all under 10,000, counted in `test_budget_cache_failures.py`):

  | Case | Calls/day |
  |---|---|
  | Cache save failing all day | 4,633 |
  | Cache lost 3 times | 4,633 |
  | Cache down all day, 8 cron + 1 push | 3,132 |
  | Cache down all day, 8 cron + 5 other runs | 4,524 |
  | 8 cron + 30 pushes, cache lost once | 9,505 |
- **H2-3: FIXED.** A negative, NaN or infinite Retry-After now means the default wait. `Budget.pause` never sleeps for a bad value.
- **H2-4: FIXED.** A history error object is not cached. The station counts as failed for that run, is retried later that day, and uses yesterday's history meanwhile.
- **H2-5: FIXED.** The triplet id must be 1 to 10 ASCII digits. A subnormal median now gives `pctMed: null` instead of an OverflowError.
- **H2-6 (pipeline side): FIXED.** NRCS values dated after today (UTC) are treated as missing.
- **CR suspicion: FIXED.** `no_workflow_commands` treats `\r` as a line break. `build_data.py` failures are logged through it and still exit 1.
- **SN-1, SN-2: FIXED.** A 4xx is no longer retried, and errors print one line with exit 1. `--start` after `--end` is a usage error. Duplicate elements are removed. `dist/snotel-data.skill` was rebuilt.
- **Also fixed:**
  - `snotel_api.get_json` no longer retries a 4xx.
  - `build_data.py` stops starting NRCS batches once one has failed (at most 16 data requests, down from 32 to 64). The old count was timing-dependent and made a test flaky.

## Tests

- Pipeline: **159 run, 158 pass, 1 skipped.** The skipped test is the WASM size docs gate, because WASM isn't built in this worktree. Baseline was 110.
  - The release engine was built, so the real-engine tests ran.
  - The whole suite takes about 25 s. It passed 16 runs in a row.
- Engine and web: not changed, so not re-run.
- New test files: `test_oncall_sre.py`, `test_budget_cache_failures.py`, `test_hostile_loop2.py`. Tests were also added to `test_cli.py` and `test_workflow.py`.
- No assertion was changed. Some fixtures were updated, as the commit body of 7aad68d explains:
  - Tests that exercise the history fetch now start with today's ledger.
  - The warm-cache ledger in `test_budget.py` now records when it was saved.

## Needs another area (docs)

- DECISIONS #10 and the README should describe the new budget rules:
  - an untrusted ledger, and its 5-hour window
  - a cold run fetches no history and blocks it for the rest of that day
  - a run the cap would cut short republishes last-good.

  The doc test's "1,200" and "even 8 such runs" wording still matches the code.
- The README failure-mode text could mention the 14-minute hard stop and the ensure step.

## Left for the user / surprising

- **Trade-off:** if GitHub drops the cron run around midnight, so the gap is more than 5 h, that day grades on yesterday's history. The tests pin this behavior.
- **Theoretical edge:** the bound assumes the spend before a cache loss leaves room for the day's remaining cron runs. If a day had already spent the full 8,000-call cap by early morning (17 or more runs before about 06:00) and then lost the cache, the remaining scheduled runs could take the total past 10,000. The most it could reach is 8,000 + 8 × ~350. The worst realistic case measured 9,505.

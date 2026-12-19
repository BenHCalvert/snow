# Loop 1 fixes: pipeline and CI

Worktree `/workspace/snow/.claude/worktrees/agent-a658ec6ed93ad76fe`, branch `fix/loop1-pipeline` (from 46ea647).

## Commits
- b773889 Pipeline: keep the forecast step in time and never fail the deploy
- 62e6a3c Pipeline: validate NRCS station data and flag thin snapshots
- 137ca19 Pipeline: harden the hand-run tools and the snotel-data CLI
- 1f527b4 CI: scope permissions, pin actions, save the forecast cache always
- 2ac19d4 Pipeline: tidy a long line and an unused test import

## Findings
- FIXED: SRE-1, H4, U2, SRE-8 (whole-request deadline; 10-min step deadline; hourly 429 stops the run), SRE-2/F15/SA-8, Q6 missing stations.json, SRE-3/SA-11, F13/SA-9/SRE-6, F11/SA-10/SRE-7, L2, U1/SA-12/SRE-4/O1 (cache saved with `if: always()`; ledger caps a day at 8,000; a run without the cache is capped at 1,200, so 8 cold runs = 9,586), U3/SRE-5 (2 failed batches in a row stop an endpoint; history retried once more per day), U4, H1 (pipeline), H2, H3, M6 (negative depth/SWE), M2 (non-finite), M4 (pipeline), L4, L5, L7, T15, M8/Q16, SRE-10 (non-blocking `::warning::`), CC-11, CC-13, CC-14, SA-13 (staleness by station-local date; unlisted, report says the code is wrong).
- NOT FIXED: pctMed from a tiny median (UNDECIDED bound); SRE-9 (fails closed inside the job limit; the data step already takes ~7 min in CI, so a deadline could fail slow runs that would succeed); U9 (daily-limit memo: runner IPs differ per run); O3/O7/O8 (cache semantics, owner's call).
- NEEDS ANOTHER AREA: engine: M7 value bounds (parsed in `hourly.rs`), H1 twin in `detail_file`, M1/M3 time axis. Docs: Open-Meteo numbers (normal day 4,633; 8,000 cap; 1,200 cold cap), cache ledger and save step, 10-min forecast deadline. Web: M4 browser reason bound.

## Left for the user
- Budget residual: the ledger lives in the cache, so several mid-day cache losses plus many push runs can still pass 10,000. Two losses on a normal day: 8,332.
- After a cache loss, the next run fetches history for ~40 of 87 stations; the rest use yesterday's or prior weights for one run.
- Warning thresholds (under 90% of the hubs' stations; under 50% reporting) are my choice. They never block.
- SHA pins reflect the tags on 2026-12-19 (`gh api` was blocked; used `git ls-remote`). The workflow was not run.

## Tests
Pipeline 96 (31 kept + 65 new in six files; each new file fails on 46ea647). Engine 74, fmt clean. Web tsc clean, 50 passed + 3 skipped (unchanged).

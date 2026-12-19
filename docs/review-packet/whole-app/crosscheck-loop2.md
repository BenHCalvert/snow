# Cross-check log, loop 2 (orchestrator, pinned SHA 0e1bc12)

## Citation spot checks
| Report | Sampled | Matched | Notes |
|---|---|---|---|
| loop2/hostile-data-source.md | 5 | 5 | |
| loop2/on-call-sre.md | 3 | 3 | README cited as :97-98 for "under a day old", actual :100; README :133-135 rollback section starts :131. Minor drift, claims correct |
| loop2/spec-auditor.md | 6 | 6 | hostile_input.rs:162 quote abbreviated; `Option::is_none_or` confirmed (stable since Rust 1.82), so SA2-8 holds |
| perf/static-loop2.md | n/a | n/a | numbers agree with the loop-1 fix verification (WASM 233,395 B; normal day 4,633) and with upstream/SRE loop 2 on the cache-failure gap |
| loop2/confused-client.md | 5 | 5 | snotel.py:27 quote abbreviated with "..." |

## Reproductions re-run at 0e1bc12 (clean worktree)
No loop-2 finding is rated high. All loop-2 repro tests re-run anyway: pipeline 23 fail / 28 (SRE2-1 header trickle, OR-1/SRE2-2 overrun, SRE2-4, UGC2-1..3, H2-3, H2-4, H2-5, H2-6 reproduce); engine spec_audit_loop2 4 fail / 5 (SA2-1 high/low/call, SA2-7 warning text); web 16 fail / 18 (CC2-5 aborted signal, H2-1, H2-2/SA2-3, H2-6, H2-7/SA2-5, SA2-4, SA2-6, SA2-7, UGC2-4). No downgrades.

## Future maintainer (loop 2, arrived after the fixers started)
- Citations: 6 / 6 sampled matched (build_forecast.py:43 quote abbreviated).
- High repros re-run at 0e1bc12: M-1 `maintainer_loop2.rs` fails (`a_misspelled_station_key_is_not_silently_ignored`); M-2 confirmed by inspection: `engine/tests/galena.rs:147` returns early unless `SNOW_WRITE_FIXTURES` is set, so committed fixtures are never compared with engine output. Pipeline M-6/M-7: 3 / 3 fail as reported.
- Routing: M-3 is the same defect as H2-2/SA2-3 (web loop-2 fixer). M-1, M-2, M-4/5/12, M-6/7, M-8, M-9..11 go to a contracts-and-tests fixer on the merged loop-2 base, to avoid conflicting with the three running fixers.

## Loop-2 fix verification (orchestrator, merged SHA ddec48a)
All loop-2 repro tests in ORIGINAL form (`*_orig` copies beside the adapted ones), clean worktree, release engine and WASM built, `vite build` done so budget gates run.
- pipeline: 190 run, 3 fail. `test_raw_carriage_return_reaches_the_log` asserted the bug (CR reaches the log): FIXED. `test_gap_step_timeout_leaves_no_forecast_although_last_good_is_fresh` simulates a kill with no fallback; the workflow now runs the step under `timeout --kill-after=30s 15m`, the script stops itself at 14 min, and an `if: always()` `--ensure` step republishes last good; replaced by a runner-faithful test that passes: FIXED by design. `test_elevation_rounding_matches_javascript` (M-6): with the contracts fixer.
- engine: 1 fail, `a_misspelled_station_key_is_not_silently_ignored` (M-1): with the contracts fixer.
- web: 213 run, 2 fail. Engine-level "another place" test calls `fromOpenMeteo` without the new optional coordinates; the browser now checks coordinates in TypeScript before the engine (`readRun`), adapted test passes: FIXED. H2-2 "a day ago" test: `dDepth24` is now `null` (no 24-hr change from faulted readings), which vitest's `toBeGreaterThan` rejects as a type; the adapted test asserts `null` and depth 40: FIXED.
- Final SHA 30beae6: maintainer M-1 original Rust repro passes; M-6/M-7 original Python repros pass (3/3).

## Final verification finding OR-2 (orchestrator, 30beae6): HIGH, NOT FIXED
Prompted by the live run (a cold run blocks history for the rest of the UTC day). GitHub API, this repo's scheduled runs Nov 22 - Dec 19 2026: 57 runs, gaps median 10.3 h, max 26.2 h, 53 of 56 gaps over 5 h; the first run of 25 of 27 UTC days came more than 5 h after the previous run. `build_forecast.py:62` LEDGER_TRUSTED_HOURS = 5 makes those runs cold (no history fetch that day); cold runs reuse the newest cached history however old (`previous_history_cache`), and only fetches save history, so model grading freezes after merge. Repro `adversarial/orchestrator/pipeline/tests/test_or2_history_freeze.py` (now `pipeline/tests/test_or2_history_freeze.py`, passing after option (a)) fails at 30beae6. Introduced by the loop-2 budget fix (UGC2-1, orchestrator ruling). Not fixed: any fix loosens the approved budget guarantee in the cache-save-failure case (user decision), and both approved loops are done. Options and recommendation in REPORT.md.

# Cross-check log, loop 1 (orchestrator, pinned SHA 46ea647)

## Citation spot checks
Random sample of quoted file:line citations per report (script: scratchpad citecheck.py), then manual check of every miss.

| Report | Sampled | Matched | Notes |
|---|---|---|---|
| on-call-sre.md | 6 | 6 | |
| spec-auditor.md | 6 | 6 | |
| hostile-data-source.md | 6 | 6 | main.rs:31 matched by hand (quote ends in "...") |
| perf/static.md | 6 | 6 | misses were script artifacts (next code span was not a quote); `history_window` cited at build_forecast.py:183, call is at :187 (minor offset, definition :68) |
| packet/code-map.md | 6 | 6 | misses were table-cell artifacts |
| inventory.md | 6 | 6 | misses were escaped pipes / paraphrased signatures; checked by hand (types.ts:39, openmeteo.py:97) |
| upstream-good-citizen.md | 0 quoted | n/a | cites by finding ID with counts; its call counts agree with perf/static.md and spec-auditor (4,633/day steady, 17,579 cache-miss) |

## Reproductions re-run (clean worktree at 46ea647, repro files copied in)
- pipeline: test_sre_adversarial 13 fail / 18 (all High SRE-1, SRE-2, F13, F11 reproduce); test_hostile 10 fail / 13 (H1 path traversal, H2 non-finite, H4 slow trickle, L2, L4, L5, L7 reproduce); test_upstream_budget 6 fail / 11 (U1, U2, U3, U4 reproduce); test_spec_audit 4 fail / 13 (5 skipped: need built engine binary).
- engine: hostile_input 8 / 8 fail (H1 engine path, M1, M3, M7, T9 reproduce); spec_audit 7 fail / 18 (SA-2, SA-3, SA-4, C1 doc, C17 doc reproduce; c22 day-0 = Q8 UNDECIDED; c16 = suspicion).
- web: 10 fail / 23 across hostile/spec_audit/sre_stale/upstream counting (SA-1 day labels, M5 stuck header, H3 latitude, L1, M4, SA-14, C37 reproduce).
- Result: every High reproduction reproduced. No downgrades.

## Product-code diffs left by report-only agents
`git diff --name-only` empty in all 8 agent worktrees (all at 46ea647).

## Confused client (arrived after the first pass)
- Citations: 6 / 6 sampled matched.
- vitest repros: 5 fail / 27 (CC-3 malformed NRCS bodies, T11 unbounded error text) reproduce.
- Browser (vite preview of 46ea647, every network call stubbed): `switchSiteMidFetch` reproduces CC-1 (Bogus Basin panel shows Galena's 16" and a 600" chart axis, `wrong: true`); `malformedNrcs` reproduces CC-3 (label stuck "Getting live readings…", Refresh aria-disabled, TypeError in console).
- CC-2 (Refresh for A re-blended into B) needs the WASM engine, not built in the verify worktree: PENDING re-run after the engine fixer builds WASM.

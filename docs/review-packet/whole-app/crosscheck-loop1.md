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

## Fix verification (orchestrator, merged SHA 0e1bc12)

All loop-1 repro and gate tests, in their ORIGINAL form (adapted copies in the repo plus `*_orig` copies of the originals), run against 0e1bc12 in a clean worktree. Every remaining failure was triaged:

| Original test(s) | Result | Triage |
|---|---|---|
| upstream_budget (9 tests) | error: test stub `budget()` lacks the new `cap` arg | harness API drift. Behavior covered by new `pipeline/tests/test_budget.py`, which drives whole days through a counting fake and asserts < 10,000 for normal, cache-lost-every-run, cache-lost-twice, many push runs, API down all day |
| P12 / Q2 / SRE cache-lost arithmetic (3) | fail: 17,579 | static arithmetic of the old design (348 + 1,849 x 8); superseded by the ledger/caps, verified behaviorally above |
| SRE per-read timeout (2) | error: `TimeoutError: response not complete after 1 s` | the deadline now fires: FIXED |
| SRE forecast step vs hung API (2) | fail: step ran 1,090 s (18.2 min) vs test's 600 s | **NEW FINDING OR-1 (medium):** the 10-min forecast deadline stops new requests only; an in-flight request still runs its full per-request deadline, so worst case is ~18 min. Inside the 45-min job limit (ruling Q6 holds), but docs say "10-minute deadline". Candidate for loop 2: cap each request's deadline at the time left |
| SRE NRCS data hang (1) | fail: ~17 min then fails | SRE-9, deliberately not fixed (fail closed; listed for the user) |
| SRE empty/partial NRCS (2) | fail: deploy not blocked | Q12 UNDECIDED; now logs `::warning::` |
| hostile poisoned history (1) | ('ok','ok') vs expected ('unavailable','ok') | better than expected: the engine now drops the non-finite value instead of failing the station. FIXED |
| hostile station validation (1) | `pctMed 1000000 published` | % of median from a tiny median: no physical bound; UNDECIDED (listed for the user) |
| spec-audit P13 2,800-3,000, C37 "2+ days", C1 rain wording, C17 five calls, C46 335 KB | fail | encode the old docs; rulings said the docs were wrong; docs fixed and gated in `test_review_docs.py` |
| spec-audit c37 UTC date (1) | error: `build_data.date` removed | API drift; SA-13 fixed with its own test |
| spec-audit day labels SA-1 (2) | fail | old `dayLabel(date, lead)` call; the panel now passes the station's today (`ForecastPanel.tsx:235`), covered by `panel.races.test.tsx:204` |
| spec-audit c22 day-0 wind, c16 GFS partial day, F27/SA-14 | fail | Q8 / suspicion / UNDECIDED, unchanged by design |
| confused-client CLI docs (3) | fail | tests recorded old CLI behavior; CC-15 changed it on purpose |
| hostile implausible precip (1) | panic: no entry for site | station with 40 in/hr every hour is now dropped, not published. FIXED |
| hostile MapLibre latitude (1) | fail | tests MapLibre itself (always throws); invalid stations are now skipped before the map. FIXED upstream |

Browser (vite preview of 0e1bc12 with WASM, all network stubbed): `switchSiteMidFetch` wrong=false (2.9"); `switchSiteMidRefresh` 2.9" (CC-2 FIXED, re-run here for the first time with WASM); `autoRefreshRace` Bogus Basin shows its own 15" before and after A's x10 response lands (would be ~149" if leaked): FIXED; `malformedNrcs` "Couldn't reach NRCS", Refresh works; `forecastIndexMissing` "isn't available right now".

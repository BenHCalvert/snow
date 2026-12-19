# Loop 1 fixes: docs

Worktree `/workspace/snow/.claude/worktrees/agent-aaf0f7c85349e5cde`, branch `fix/loop1-docs` (from 932e53f). Local commits only.

## Commits
- 6a1f78c Front end: say "more than 2 days" in the stale-station footer
- 506c8c3 Docs: bring the README, decisions and brief in line with the code
- 052e907 Pipeline: test that the docs state what the code does

## Findings
- Q1 / C35 / C36 / C51: FIXED. The docs now say 18 hubs (README twice, DECISIONS #2 twice, PRODUCT).
- Q2 / SA-12 / P13 / C48: FIXED in DECISIONS #10, #13 and #15. A run makes ~350 forecast calls, so ~2,800 a day, plus ~1,850 history calls once a day: ~4,600 on a normal day (code: 4,634). Also documented: the 8,000/day ledger cap, the 1,200 cap for a run without the cache, the cache save on `always()`, the 10-minute request deadline, and that a daily or hourly limit stops the run. The README links to these. The `build_forecast.py` docstring is already correct.
- Q3 / C56: FIXED. DECISIONS #1 no longer says "instead of one per visitor". It adds a note on the browser's requests: one per 40 stations in range, on open, when the range grows, and on Refresh.
- Q4 / C37 / C53: FIXED. "more than 2 days" in DECISIONS #5, PRODUCT and the App footer. PRODUCT's quality metric now counts stations that aren't stale, not "within 48 h".
- Q9 / SA-16 / C17 / C18: FIXED. The README lists all seven calls. Powder is "4" or more of new snow that day with a high at or below 31°F", the same as the engine and the panel.
- C1 / SA-15: FIXED in the README: snow at or below 32°F, rain at or above 35°F, a mix between, and 8:1 rising to 13:1 (12°F and below).
- Wind (SA-4 / C22): FIXED. The README states the thresholds, checked before rounding, using the same models as the snow.
- Q10 / C62: FIXED. One "Superseded:" line each on #3 and #9.
- C46: FIXED. ~233 KB raw, ~88 KB gzip (measured: 233,395 B and 87,815 B).
- Q15: FIXED. New README section, "Deploys and rollback".
- Gates: `pipeline/tests/test_review_docs.py` has 14 tests: G-D1 to G-D4, C1, C17, C18, C22, Q10, Q15, the budget numbers and caps, and the WASM size (skipped when it isn't built). All 14 fail at 932e53f and pass now. The engine's spec-audit contradictions are covered here as doc-vs-code checks, so no engine tests were added.
- snotel-data skill: checked against `snotel.py`; nothing stale, so `dist/` was not rebuilt.

## Tests
- Engine: 128 passed, fmt clean.
- Pipeline: 110 passed (96 + 14).
- Web: `tsc -b` clean; 143 passed + 3 skipped, with WASM built.

## Needs another area
- Web: the help text at `ForecastPanel.tsx` (~line 425) still says "rain above 35°F" (C1 UI copy). It should match the README: all rain at or above 35°F, a mix from 32°F.
- Engine: a comment in `engine/tests/review_gates.rs` (G-E6) quotes the old README wording "rain above 35°F". Comment only.

## Left for the user
- Q5: DECISIONS #1 "Data can be up to 3 hours old" vs README "many hours old" is UNDECIDED and left as is.
- PRODUCT's "V1 scope (shipped)" still lists the three V1 metrics. I read it as history and left it.
- The WASM-size gate allows 10% drift, so a large engine change will need the DECISIONS number updated.

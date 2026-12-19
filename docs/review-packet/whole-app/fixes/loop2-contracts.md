# Loop-2 fixer: contracts and tests (future-maintainer M-1 to M-12)

Worktree `/workspace/snow/.claude/worktrees/agent-a719c1dd005cbe0b5`, branch `fix/loop2-contracts`, from ddec48a. Local commits only.

## Commits
- 0420188 Pipeline: round elevation halves up, as the browser's Refresh does
- 2ca7601 Engine: name input keys it ignores; warn on history without obs
- 365f936 Pipeline: test the app's help text against the engine and states
- 7e69b82 CI: run the front-end size budgets on the built site
- 5047dad Pipeline: pin the thresholds mutation testing found unguarded
- 42094cb Front end: pin the thresholds mutation testing found unguarded

## Findings
- **M-1 FIXED.** Unknown keys stay accepted (compatible). `parse_input` collects keys the engine doesn't read, using serde's own field list (`keys_of`, so it can't drift from the structs). Per station they go into `warnings` (existing free-text map, unread by the web); top-level ones are printed by the CLI. History without obs now warns ("no observations to grade its history against, using ..."). `pipeline/tests/test_engine_contract.py` runs the real input builder (NRCS parsing included) and checks keys against the Rust structs, and with the engine built checks the station is actually graded. drift `rename_obs` now fails unittest (it passed before).
- **M-2, M-10, M-11, M-3** already done by other fixers (verified: R2/R3/R4, R5, R11-R15, R19 killed; maintainer's M-3 web repro passes).
- **M-4, M-5, M-12 FIXED** (test only): `test_app_copy.py` ties the panel's Powder/wind/snow-ratio numbers, "Eight"/"8 weather models", the lead-time model names, the Idaho-only wording and its pooling claim to the Rust constants, model.rs and FORECAST_STATES; also the test doubles' model lists. drift `gust`, `powder`, `states`, `ninth_model` now fail unittest.
- **M-6 FIXED.** Pipeline rounds halves up like Math.round (no current station on the edge). Pinned on both sides with the same table, plus a node cross-check.
- **M-7 FIXED** (rules already matched after the pipeline fixer). Cross-language tests; maintainer's 3 Python repro tests pass.
- **M-8 FIXED.** deploy.yml runs `budgets.gates.node.test.ts` after "Build site" with REQUIRE_BUILD=1 (missing build fails, not skips); test_workflow.py asserts the step.
- **M-9 FIXED.** Boundary tests for auto-refresh 6 h, NRCS 20 s timeout, 6 h lag guard, 404/Retry-After policy, future last-good, west box, drive-time table vs slider, window 366 d, forecast axis 18 d, observed temp bounds; plus P12-P14, P20, W11, W20, W22.

## Mutation run (mutate.py, anchors updated for P3, R5, W15, W24)
Before at ddec48a: 21 survivors: py 10 survived (P6 P8 P9 P12 P13 P14 P20 P21 P22 P26), web 7 (W1 W7 W11 W14 W20 W22 W26), rs 4 (R7 R8 R16 R18). After: only P21 survives (equivalent, per the reviewer). 20 survivors killed. Py 25/26, web 27/27, rs 19/19 (R6 folded into R5's shared constant).

## Test counts (WASM built, `npm run build` done)
Engine 149 (was 139), pipeline 190 (was 159), web 200 + 1 skipped (the CI-only REQUIRE_BUILD check; was 190 + 3 skipped).

## Needs another area / left for the user
- docs: `pipeline/tests/test_review_docs.py` still hard-codes `MODELS = 8` (M-12); README/DECISIONS could mention the new engine warnings.
- S-1 (two notions of "today" for stale) and S-5 (dependabot, unpinned toolchain): not changed.

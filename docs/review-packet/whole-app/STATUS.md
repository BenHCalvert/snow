# Review status: Snow Within Reach (whole app)

- Target: whole repository (web/, engine/, pipeline/, .github/workflows/deploy.yml, .claude/skills/snotel-data/)
- Pinned SHA: 46ea64769de440d5acfa8d96f2eb5a0cffb4925b
- Branch for report: claude/festive-clarke-s6iy9m (report files only; nothing to main)
- Started: 2026-12-19

## Approvals (given by the user before leaving for the weekend)

| Item | Decision |
|---|---|
| Scope | Adapted set: review packet, static performance review, reviewers Hostile data source, Confused client, On-call SRE, Upstream good citizen, Spec auditor, Future maintainer. Skipped: verify-access-controls (no auth or tenants; reduced to a CI permissions/secrets check), Prompt injector (no AI client or LLM) |
| Phase 2 specs | Approved by delegation. Agent-drafted from README and DECISIONS; every assumed item marked ASSUMED for the user's review |
| Default budgets | Mobile 4G: first map visible <= 3 s; Refresh <= 5 s; Action well inside 45-min timeout; Open-Meteo < 10,000 calls/day |
| Live APIs | Full live pipeline run approved (Phase 5 only, once). Other agents: fixtures, at most 20 live spot calls each |
| Environment | This cloud container. Never touches the live site or main |
| Save | Commit and push report files only (docs/review-packet/) to claude/festive-clarke-s6iy9m; publish a private report page |
| Product code | Updated by the user mid-run: fix confirmed findings and clear optimizations, then re-review; up to 2 full loops. Fixes are committed to claude/festive-clarke-s6iy9m only (never main, so no deploy). Each fix must pass cargo fmt/test, pipeline tests, web tsc + tests. Not done without the user: changes that reverse a DECISIONS.md entry, materially change user-visible behavior, or add dependencies (listed in the report instead). Reviewers stay report-only; fixes are made by a separate fixer step |

## Phases

| Phase | Status |
|---|---|
| 1 Inventory | done (inventory.md, 42 entry points) |
| 2 Specs | done (specs.md); 16 open questions given interim rulings by delegation, see specs.md end |
| 3 Packet + static perf | running (loop 1) |
| 4 Adversarial | running (loop 1) |
| 5 Perf measurement | pending |
| 6 Cross-check (loop 1) | done for 7 of 8 reports, see crosscheck-loop1.md |
| 7 Report (loop 1) | loop-1 packet pushed (fe355d2); merged report written at the end |
| 8 Fix (loop 1) | engine, web, pipeline merged into session branch at 932e53f (all suites green: engine 128, pipeline 96, web 143 + 3 skipped); docs merged; orchestrator fixed panel rain help text. Loop-2 pinned SHA 0e1bc12 (engine 128, pipeline 110, web 143 + 3 skipped) |
| 9 Re-review (loop 2, pinned 0e1bc12) | done except future maintainer; all loop-2 repros re-run and reproduce (see crosscheck-loop2.md) |
| 10 Fix (loop 2) | done: engine, web, pipeline, docs, contracts merged; orchestrator help-text commit. Final code SHA 30beae6 (engine 149, pipeline 196 after the docs gates, web 200 + 1 CI-only skip). Loop-2 repros re-verified (crosscheck-loop2.md) |
| 11 Live performance (Phase 5) | done (perf/live.md): pipeline budgets pass; browser P1, P5, P6, P9 fail on Slow 4G lab |
| 12 Merged report | done: REPORT.md (183 spec items: 151 PASSING, 9 FAILING, 7 UNDECIDED, 13 UNVERIFIED, 3 N/A; 110 findings, 94 fixed, 16 open). Orchestrator spot-checked summary, OR-2 section and 49 cited commits |

## Agents

| Role | Agent ID | Worktree | SHA | Status |
|---|---|---|---|---|
| Inventory + specs | a91dc5657511dcc20 | main checkout, read-only | 46ea647 | done |

## Baseline at 46ea647 (orchestrator, before any change)

- engine `cargo test --locked`: 74 passed (64 unit, 3 + 7 integration), 0 failed; `cargo fmt --check` clean
- pipeline `python3 -m unittest discover -s pipeline/tests`: 31 passed
- web `npm ci && tsc -b`: clean; `npm test`: 50 passed, 3 skipped (engine.node.test.ts skips without built WASM)
| Agent B packet (loop 1) | aaf8a52205c49ffc9 | .claude/worktrees/agent-aaf8a52205c49ffc9 | 46ea647 | done: 73 gates, 39 PASSING, 34 FAILING |
| Agent C static perf (loop 1) | a8a1ebfc457b55936 | .claude/worktrees/agent-a8a1ebfc457b55936 | 46ea647 | done: 4 budgets fail |
| Hostile data source (loop 1) | a13cbb63e49caa047 | .claude/worktrees/agent-a13cbb63e49caa047 | 46ea647 | done: 4 high, 8 medium, 7 low |
| Confused client (loop 1) | a1e1ba805bfc11e0c | .claude/worktrees/agent-a1e1ba805bfc11e0c | 46ea647 | done: 3 high, 4 medium, 8 low |
| On-call SRE (loop 1) | a73220f646de4269e | .claude/worktrees/agent-a73220f646de4269e | 46ea647 | done: 12 confirmed (3 high) |
| Upstream good citizen (loop 1) | a25f01fbae326fafa | .claude/worktrees/agent-a25f01fbae326fafa | 46ea647 | done: 2 high, 4 medium, 4 low |
| Spec auditor (loop 1) | a0ce8d0844179b8fa | .claude/worktrees/agent-a0ce8d0844179b8fa | 46ea647 | done: 19 contradictions, 6 suspicions |
| Future maintainer (loop 1) | a3f7b3f039a5d6356 | .claude/worktrees/agent-a3f7b3f039a5d6356 | 46ea647 | STOPPED by orchestrator: stuck on a permission prompt about 50 min, no report; replaced in loop 2 |

## Notes

- 06:37 UTC: the upstream reviewer reported a daily-limit 429 from Open-Meteo for this container. Orchestrator re-check at 06:37 UTC: 200 OK, per-minute limit 600, 599 remaining. Not reproduced (the container shares egress with other users, so the limit state is not ours to control). Phase 5 re-checks before the live run and waits for the 00:00 UTC reset if it is limited. Live calls from this container do not count against the GitHub Action's quota (different IP).
| Fixer engine (loop 1) | a08a3cea80402c2d4 | .claude/worktrees/agent-a08a3cea80402c2d4, branch fix/loop1-engine | from 46ea647 | done: 4 commits, engine 128 pass, web 53 pass (WASM parity runs) |
| Fixer pipeline (loop 1) | a658ec6ed93ad76fe | .claude/worktrees/agent-a658ec6ed93ad76fe, branch fix/loop1-pipeline | from 46ea647 | done: 5 commits, pipeline 96 pass |
| Fixer web (loop 1) | a9663cf779e2981c5 | .claude/worktrees/agent-a9663cf779e2981c5, branch fix/loop1-web | from 46ea647 | done: 7 commits, web 138 pass |
| Fixer docs (loop 1) | aaf0f7c85349e5cde | .claude/worktrees/agent-aaf0f7c85349e5cde, branch fix/loop1-docs | from 932e53f | done: 3 commits, 14 doc gates |
| Hostile data source (loop 2) | afbd19ab57ec236b3 | .claude/worktrees/agent-afbd19ab57ec236b3 | 0e1bc12 | done: 7 confirmed (2 medium, 2 medium-low, 3 low), 4 suspicions |
| Confused client (loop 2) | a6967530575452dfb | .claude/worktrees/agent-a6967530575452dfb | 0e1bc12 | done: 1 medium, 3 low-medium, 5 low |
| On-call SRE (loop 2) | ada194fcda6ce77af | .claude/worktrees/agent-ada194fcda6ce77af | 0e1bc12 | done: 2 medium, 1 low-medium, 2 low |
| Upstream good citizen (loop 2) | ad92b29e608ee0f40 | .claude/worktrees/agent-ad92b29e608ee0f40 | 0e1bc12 | done: 2 medium, 3 low |
| Spec auditor (loop 2) | a34c417fa09c38aab | .claude/worktrees/agent-a34c417fa09c38aab | 0e1bc12 | done: 10 contradictions (1 medium) |
| Future maintainer (loop 2) | a58b5f1f5d22c9b19 | .claude/worktrees/agent-a58b5f1f5d22c9b19 | 0e1bc12 | done: 2 high (test gaps), several medium/low; mutation 43/73 killed |
| Static perf (loop 2) | a2da608caf60c3003 | .claude/worktrees/agent-a2da608caf60c3003 | 0e1bc12 | done: P2, P3, P8 now pass; first map on 4G est. 4.4-5.4 s; budget gap under cache failure |
| Fixer pipeline (loop 2) | afb26409d9e48e002 | .claude/worktrees/agent-afb26409d9e48e002, branch fix/loop2-pipeline | from 0e1bc12 | done: 8 commits, pipeline 159, merged at c0be6d2 |
| Fixer engine (loop 2) | a490e9a863d12cb8f | .claude/worktrees/agent-a490e9a863d12cb8f, branch fix/loop2-engine | from 0e1bc12 | done: 6 commits, engine 139 pass, merged |
| Fixer docs (loop 2) | a5af87834fa25f930 | .claude/worktrees/agent-a5af87834fa25f930, branch fix/loop2-docs | from ddec48a | done: 2 commits, 6 new doc gates, merged |
| Fixer web (loop 2) | a40c184ad8ad4858f | .claude/worktrees/agent-a40c184ad8ad4858f, branch fix/loop2-web | from 0e1bc12 | done: 4 commits, web 193, merged |
| Fixer contracts (loop 2) | a719c1dd005cbe0b5 | .claude/worktrees/agent-a719c1dd005cbe0b5, branch fix/loop2-contracts | from ddec48a | done: 6 commits, mutation survivors 21 -> 1, merged |
| Live perf (Phase 5) | a2b61cec1720aebd5 | .claude/worktrees/agent-a2b61cec1720aebd5 | 30beae6 | done: 2,893 Open-Meteo calls, no 429s |

## Delivered
- REPORT.md (this folder) and a private report page for the owner: https://claude.ai/artifact/KEnM1HyMCgywAvBZ1fNbTb
- Session branch claude/festive-clarke-s6iy9m pushed; main untouched; no deploy.
- OR-2 fixed in 5ab7c35 (owner chose option a, 30 h window). All suites green. Owner approved pushing to main.

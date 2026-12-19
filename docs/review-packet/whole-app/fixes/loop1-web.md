# Loop 1 fixes: web

Worktree `/workspace/snow/.claude/worktrees/agent-a9663cf779e2981c5`, branch `fix/loop1-web` (from 46ea647). Local commits only.

## Commits
- f419f4a Front end: treat malformed NRCS bodies as failed batches
- d271dbf Front end: check URL params and published data before using them
- 018196c Front end: keep the detail view on the open station and its date
- fe71c63 Front end: stop Refresh and range changes from piling onto NRCS
- 6f8c04f Front end: load the detail view on demand and start data early
- 1ec2838 Front end: skip station and hub records the page can't render
- aa6cfe2 Front end: parse each NRCS timestamp once per session

Every commit passes `tsc -b` and `npm test`.

## Findings
- **FIXED:** CC-1, CC-2/C27, CC-3/M5/F26/T8, F33 (30 s timeout), CC-5, CC-7, CC-8, CC-4/SA-18/L6/T1/T2 (Q11), H3/T12 (bad records skipped, plus error boundaries around the map, the detail view and the app), L1, M4/T11/CC-10 (browser side), SA-1, F10/CC-9/SA-6, SA-7, U5, U7, U8, P2/P3 (O2), O5, O11.
- **H2:** the browser already showed the error screen for a bare `Infinity`. Shape checks were added. The root cause is in the pipeline (`allow_nan`).
- **NOT FIXED:** SA-14 and the stale threshold (both UNDECIDED; `live.test.ts` is unchanged). O6 and O10 need the user's OK. SRE-11 (no age cap on the ranking) needs a new rule (Q5).
- **NEEDS ANOTHER AREA:**
  - Engine: WASM size (P8 raw, C46, O4); CC-6, M3 and L3 traps. `hostile.engine.node.test.ts` and `confused-client.node.test.ts` (in web/src) should come in with the engine fix.
  - Pipeline: H2 and the `forecast.json` side of M4.

## Tests
- web: **138 passed** (WASM and dist built); **132 passed + 6 skipped** without them. Baseline was 50 + 3 skipped.
- `tsc -b` is clean.
- New: the packet's hooks harness and gates, plus race, hostile, spec-audit and upstream tests.

## Bundle (gzip)
Initial JS went from **391.5 KB to 274.0 KB**. The lazy SiteDetail chunk is 118.9 KB. Preloaded data JSON is requested before the JS.

## Browser (Playwright, `confused-client.cjs`, before -> after)
- switchSiteMidFetch: Bogus showed 16" and a 600" axis -> 2.9" and 16".
- switchSiteMidRefresh: 149" -> 2.9", "Updated 30 min ago".
- autoRefreshRace: 149" -> B's own run.
- malformedNrcs: stuck, TypeError -> "Couldn't reach NRCS", Refresh enabled.
- forecastIndexMissing: "Loading the forecast…" forever -> "isn't available right now".
- refreshBeforeDetail: 0 -> 1 Open-Meteo call.
- siteOutOfRange, urlParams (18 queries), uncoveredSites, tripleRefresh (3 -> 1 call) also fixed; no regressions in the rest.

## For the user
- Cooldowns chosen by the fixer: Refresh skips NRCS stations fetched less than 60 s ago, and Open-Meteo runs less than 60 s old. A reopened site reuses a run under 1 h old. Failed stations wait 60 s before a range change retries them.
- A tap on Refresh within a minute of loading now sends nothing.

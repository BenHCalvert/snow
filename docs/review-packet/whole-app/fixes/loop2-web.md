# Loop-2 fixes: front end (web)

- Worktree: `/workspace/snow/.claude/worktrees/agent-a40c184ad8ad4858f`, branch `fix/loop2-web` (from 0e1bc12)
- Commits:
  - `1351c90` Front end: guard live NRCS and forecast records against bad data
  - `5dc2232` Front end: make the forecast panel honest under races and failures
  - `72e44ab` Front end: back off NRCS Retry and say the forecast is loading
  - `9c402b4` Front end: retry the detail view's code and keep the first map's link free

## Findings

| ID | Result |
|---|---|
| CC2-1 | FIXED. The loader is shared by the prefetch and every open. A failed or hung download is forgotten and replaced with a fresh `lazy`. The fallback has "Try again". Verified in Chromium (cc-repro: held; Try again recovers in place) |
| CC2-2 | FIXED. App passes `openTick` (the Refresh count when the site was opened). A tap made while the chunk or forecast.json is loading is applied once they arrive (cc-repro: held for all 3 stages) |
| CC2-3 | FIXED. Chips are disabled while the engine loads and after a failed re-blend. A failed re-blend shows every model as on (cc-repro: held) |
| CC2-4 | MESSAGE ONLY: "No model left on covers …" plus "Use all models". The math is unchanged |
| CC2-5 | FIXED. `fetchOpenMeteo` and `getJson` don't send anything when the signal is already aborted (cc-repro: 0 requests) |
| CC2-6 | FIXED. While the chunk loads, the panel shows a close button, and after 8 s a "slow connection" note. A download still hung after 30 s shows an error with "Try again". Verified in Chromium |
| CC2-7 | FIXED ("Loading the forecast…") |
| H2-1 | FIXED. `siteOf`/`siteUsable` treat an unreadable record as "no forecast", and `next72` never throws (the hostile e2e page renders) |
| H2-2 / SA2-3 | FIXED. Negative live depth or SWE counts as missing |
| H2-6 | FIXED (browser side). A snapshot dated more than 1 day past the station's own date doesn't block live readings and is marked stale |
| H2-7 / SA2-5 | FIXED in TypeScript (`samePlace`/`readRun`, 0.5°, "Open-Meteo answered for another location"). Works with or without the engine's new coordinate parameters |
| SA2-4 | FIXED. Stale is counted from the station's own standard-time date, using `stdOffsetHours`, a port of `metrics.std_offset_hours` |
| SA2-6 | FIXED. The stale label is built from `staleReason`: engine, call cap, Open-Meteo's limit, out of time, Open-Meteo, or unknown |
| SA2-7 | FIXED (panel side). When the index has a regional record, the summary says "across all Idaho stations". "Usual strengths" appears only when no station has a record |
| UGC2-4 | FIXED. After a failure, Open-Meteo calls from the tab pause for at least 60 s, or for Retry-After if longer (capped at 1 h). The panel says when to try again |
| UGC2-5 | FIXED. After a first failure, Retry asks again at once. Further failures in a row wait 10/20/40/60 s |
| O13 / O14 | DONE. The first NRCS fetch waits for the map's first draw (at most 4 s after the snapshot). The chunk prefetch waits for the map's first idle (at most 10 s; 2 s when no map reports) |
| O15 | DONE. A `?site=` link starts the chunk at module load (in Chromium: chunk at 120 ms, data at 23 ms) |
| SRE2-5 | FIXED. If the basemap fails before the first draw, a message appears over the map (tiles_down: `mentionsMap: true`, 5 rows) |
| O6 | Not done, as instructed |

## Tests and gates

- `npx tsc -b` is clean.
- `npm test`: 193 passed, 0 skipped. That is with the WASM and `dist/` built; the budget gates read `dist/`. Baseline was 143 + 3 skipped.
- New or adapted test files: `confused-client.loop2.node`, `hostile.loop2`, `hostile.loop2.engine.node`, `spec_audit_loop2*`, `upstream.loop2`, `panel.loop2`, `app.loop2`.
- `vi.resetModules()` was added to the `beforeEach` of `panel.gates.test.tsx`; no assertion changed. Without it, the new per-tab failure pause made T11 pass on F23's held reason.
- Bundle (gzip): initial JS 275.42 KB (budget ≤ 350), CSS 10.83 KB, SiteDetail chunk 119.36 KB.

## Needs another area

- Engine (optional): publish an explicit pooling flag, so the panel need not infer the regional record from `skill.models`.
- Pipeline: H2-6 on the snapshot side (future-dated `asof`).

## Left for the user / notes

- A cross-origin page can read Retry-After only if Open-Meteo exposes it (Access-Control-Expose-Headers). Otherwise the 60 s pause applies.
- A basemap that loads its style but loses its vector tiles still gets no message. Only failures before the first draw are reported.
- Escape and browser Back don't close the detail view. This was not in scope.

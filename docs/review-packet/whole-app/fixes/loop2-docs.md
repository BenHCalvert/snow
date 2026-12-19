# Loop-2 fixes: docs

- Worktree: `/workspace/snow/.claude/worktrees/agent-a5af87834fa25f930`, branch `fix/loop2-docs`, from `ddec48a`. Commits are local only.

## Commits

| SHA | Subject |
|---|---|
| 2e44eac | Docs: state the loop-2 call budget and failure limits |
| ce8e7eb | Docs: Rust versions, Powder before rounding, snapshot age, roadmap |

## Findings

- **Budget (UGC2-1, UGC2-2, UGC2-3, SA2-2): FIXED.** DECISIONS #10 has a new "When the cache fails" part:
  - a ledger from an earlier day counts only if it was saved in the last 5 h; otherwise today's spend is unknown
  - a run with unknown spend fetches no history (it uses cached history or prior weights) and sends only the forecast (~350 calls; the cap is 1,200)
  - the ledger it leaves blocks history for the rest of the day
  - a run the cap would cut short republishes last good
  - the worst cases the tests check (busiest about 9,500)
  - two known limits, stated plainly (see Surprising)

  The 8,000 and 1,200 caps are unchanged. The README fallback paragraph gained one clause on this.
- **Failure behavior (SRE2-1, SRE2-2): FIXED.** README and DECISIONS #10 now state:
  - every request has a hard wall-clock limit
  - the step stops itself at 14 min (and on SIGTERM) and falls back
  - it runs under a 15-minute `timeout`
  - an always-run `--ensure` step makes sure forecast.json exists before the site builds
- **SA2-8: FIXED.** README: "Rust 1.80+ for the native engine and its tests; the WebAssembly build needs 1.81, because wasm-bindgen 0.2.130 does". The version comes from Cargo.lock, and rust-version 1.81 was confirmed in the crate's Cargo.toml.
- **SA2-9: FIXED.** README: the Powder rule applies "before rounding". Because the page shows the high in whole degrees, a day shown as 31° can still be Dense.
- **SA2-10: FIXED.**
  - DECISIONS #1 now uses the README's wording: GitHub runs cron late, so the snapshot can be many hours old.
  - PRODUCT roadmap: 24-hour new snow (`metric=dDepth24`, 3-hour median smoothing, in the browser) and its links are marked shipped. 48 h and the SWE cross-check are listed as not built.
- **SA2-7 (docs): no change needed.** README step 4 and DECISIONS #14 already describe pooled-then-prior weighting correctly. No doc quotes the warning or panel text.
- **Refresh 60 s pause: not added.** The README doesn't describe Refresh timing.
- **Skill docs: unchanged.** SKILL.md and the references don't describe retry or error behavior, so `dist/snotel-data.skill` was not rebuilt.

## Gates

`test_review_docs.py` now has 20 tests, 6 of them new. No existing gate was changed.

| New gate | What it checks against |
|---|---|
| cache-failure rules | `LEDGER_TRUSTED_HOURS` and `DAILY_CALLS_CAP`, plus the computed per-run forecast calls (for "~350", "8 × ~350" and "about 28 runs") |
| hard stop and `--ensure` | `HARD_SECONDS`; the `timeout` in deploy.yml and that it exceeds the script's own stop; that the always() `--ensure` step comes before Build site; that both API modules use `fetch_json` |
| Powder before rounding | that blend.rs's `DayInput` takes unrounded values |
| Rust versions | the wasm-bindgen version in Cargo.lock; no `is_none_or` in the engine |
| snapshot-age wording | the same wording in README and DECISIONS #1 |
| `metric=` keys in docs | that each exists in `MetricKey`; the smoothing matches `SMOOTH_HOURS` |

All 6 new gates fail on the docs at ddec48a.

## Tests (final, on ce8e7eb)

| Suite | Result |
|---|---|
| Engine | fmt clean, 139 pass |
| Pipeline | 165 pass (WASM built, so the size gate ran) |
| Web | tsc clean, 193 pass |

## Surprising / left for the user

- **A second budget limit.** With no cache all day, every run costs ~350 calls, whatever the ledger says. A simulation with the test harness gave 28 runs = 9,744, so 29 or more runs that day pass 10,000. DECISIONS #10 states this alongside the "8,000 spent before 09:00 UTC, then lost cache" limit (at most 8 × ~350 over). Neither is fixed in code. Whether to bound unknown-spend runs per day is a product call.
- **Needs another area (web).** The panel help (ForecastPanel.tsx, the Powder and Wind loading help) still doesn't say "before rounding". The loop-2 ruling asks the docs to say so for both.

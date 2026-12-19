# Fix brief, loop 1 (shared by all fixers)

The user asked: fix confirmed findings and clear optimizations, then re-review, up to 2 loops. They are away; you cannot ask them. Their approvals and the orchestrator's interim rulings are in `STATUS.md` and at the end of `specs.md` in this folder. Read both first.

## Inputs (all under /workspace/snow/docs/review-packet/whole-app/)
- `specs.md` (spec IDs T*, P*, W*, F*, C*, S*; rulings table and reviewer-question rulings at the end)
- `adversarial/*.md` (findings with IDs: SRE-*, SA-*, H*/M*/L*, U*, CC-*), `perf/static.md` (O1-O12), `packet/gates.md`
- Repro tests: `adversarial/repro/<reviewer>/...` and gate tests: `packet/tests/...`, both laid out by repo-relative path

## Rules
1. Work only on the files your area owns (your prompt lists them). If a fix needs a change outside your area, or a change to a JSON contract between engine, pipeline and front end, do not make it: list it under "Needs another area" in your result.
2. Do NOT fix anything UNDECIDED: Q5, Q7 (except the 0-station case, which is in scope), Q8 (day-0 wind badge counting yesterday's snow), Q12, the weighted-percentile definition (spec auditor S-a), SA-14 (lagging station keeps the snapshot's 3-day change). Leave behavior exactly as is there.
3. Fixing code to match a rule the docs or help text already state is in scope. Choosing a new product rule is not.
4. Never weaken, delete, or loosen an existing test or a budget. Do not edit an existing test's assertion unless the test encoded the bug and a reviewer showed it; if so, say which and why in the commit message.
5. Test-first: for each finding, bring in the matching repro or gate test (adapt it to be a normal passing test after the fix; drop parts that only "document" behavior or encode UNDECIDED items), watch it fail, fix, watch it pass. Keep tests readable and asserting real behavior. Tests that count calls for the budget must assert the approved bound (<10,000 Open-Meteo calls/day including cache-miss).
6. No new dependencies (npm, cargo, pip). Standard library only in pipeline/.
7. Keep user-visible behavior unchanged except where a finding requires it.
8. Gates per edit: Rust `cargo fmt` and `cargo test --locked` in engine/; Python `python3 -m unittest discover -s pipeline/tests`; web `npx tsc -b` and `npm test` in web/ (run `npm ci` first). All must pass at the end, including the pre-existing tests (baseline: engine 74, pipeline 31, web 50 + 3 skipped).
9. No debugger statements, no leftover debug logging, no conflict markers.
10. Commit in your worktree (local commits are approved; never push, never touch main). Small commits, one per finding or tight group, subject in the repo's style ("Engine: ...", "Pipeline: ...", "Front end: ...", "CI: ..."), imperative, under 72 chars, body says why and lists finding IDs. End every commit message with exactly these two trailer lines after a blank line:

```
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01Ks9MK3AjqHTtrkno3NVfmB
```

11. If something needs a decision you can't make under these rules, skip it and list it under "Left for the user" with why.

## Result to return (under 400 words)
Worktree path and branch, commit list (sha + subject), per finding ID: FIXED / NOT FIXED (why) / NEEDS ANOTHER AREA, final test counts per suite, and anything surprising. Also write the same as `/workspace/snow/docs/review-packet/whole-app/fixes/loop1-<area>.md` using a shell `cp` if the Write tool refuses that path.

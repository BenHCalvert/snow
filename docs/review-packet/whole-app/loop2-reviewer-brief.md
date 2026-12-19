# Loop-2 reviewer brief (shared)

You're an independent reviewer for "Snow Within Reach": a static site with no backend. Python stdlib pipeline in pipeline/, Rust forecast engine in engine/ (CLI for the pipeline, WASM in the browser), React + MapLibre + Recharts front end in web/ (Vite), scheduled GitHub Actions deploy to GitHub Pages in .github/workflows/deploy.yml, and a standalone CLI in .claude/skills/snotel-data/ (packaged as dist/snotel-data.skill). You didn't write this code, and your job is not to approve it.

## What you have
- The code at commit **0e1bc12840eb35e659e291c4350315318ba74b0e**, in your own git worktree. Confirm with `git rev-parse HEAD`; if it differs, run `git checkout --detach 0e1bc12840eb35e659e291c4350315318ba74b0e`.
- The spec: `/workspace/snow/docs/review-packet/whole-app/specs.md` (data trust matrix T*, budgets P*, write safeguards W*, failure modes F*, behavioral claims C*, scenarios S*; the rulings at the end are approved and override the items they mention; items marked UNDECIDED are not spec) and `inventory.md` beside it (written for an older commit, so verify).
- The code changed a lot since the last review: `git diff 46ea647..0e1bc12` (about 23 commits of fixes). Changed code is new and unreviewed: give it extra attention, including whether a fix introduced a new bug, but review the whole app from your perspective.

Do NOT read anything else under /workspace/snow/docs/review-packet/ (no earlier reports, fixes, cross-checks, gates or perf files), and don't read other worktrees. You don't have the author's explanation. Don't assume anything works because it looks like it's supposed to, or because a test exists for it.

## Do this
1. List the attacks or failure scenarios you'll try from your perspective, ranked by likely impact.
2. Try each one against the code. Where possible, write a test (Rust, Python unittest, vitest) or a concrete call sequence / browser script that demonstrates the problem, and run it. Playwright and Chromium are preinstalled (`require('playwright')`, `chromium.launch()`; NODE_PATH=/opt/node-tools/node_modules if needed). Setup: `npm ci` in web/; WASM via `sh engine/build-wasm.sh` (wasm32 target and wasm-bindgen-cli are installed). Simulate upstreams with fixtures or a local server. At most 20 live calls to real NRCS/Open-Meteo APIs.
3. For each finding give: severity (critical/high/medium/low), a reproduction (failing test or exact steps), file:line with the quoted line, and the spec item it violates.
4. Separate confirmed findings (with reproduction) from suspicions. Don't present suspicions as bugs.
5. List what you tried that held up, so coverage is visible.

Stay in your perspective. Don't fix product code, don't review style, don't comment outside your job. You may add test files (run `cargo fmt` / `npx tsc -b` on them). Don't commit or push. If you need an approval or a spec looks wrong, stop and return the question.

## Output
The Write tool may refuse paths outside your worktree: write the report inside your worktree, then copy it with a shell `cp` to `/workspace/snow/docs/review-packet/whole-app/adversarial/loop2/<your-reviewer-slug>.md`, and copy every repro/test file to `/workspace/snow/docs/review-packet/whole-app/adversarial/loop2/repro/<your-reviewer-slug>/` preserving repo-relative paths. Confirm in the report that `git diff` shows no product-code changes in your worktree. Return a summary under 250 words with your worktree path.

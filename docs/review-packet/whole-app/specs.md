# Draft specs: Snow Within Reach (whole app)

- Pinned SHA: `46ea64769de440d5acfa8d96f2eb5a0cffb4925b`
- Status: DRAFT, approved by delegation (`STATUS.md:13` "Approved by delegation. Agent-drafted from README and DECISIONS; every assumed item marked ASSUMED for the user's review"). Every ASSUMED item below needs the user's review.
- Entry points and IDs (U, A, NB, NP, NM, SF, J, E, TB, R, K, N) refer to `inventory.md`.
- Tags: **SOURCE** = stated in the product docs (quoted with file:line) or in the user's approvals in `STATUS.md`. **ASSUMED** = proposed by the drafter. "Impl" gives where the code does it, or **NOT FOUND**.
- Adaptation: there is no auth or tenancy, so the permissions matrix is replaced by a **data trust matrix** (section 1).

---

## 1. Data trust matrix (T)

Each external input x how it must be treated. "Validate" = shape/type/allowlist; "Escape" = how it may reach HTML, URLs, file paths; "Bound" = size/range limits; "Fallback" = what happens when it is bad or missing.

| ID | Input | Enters at | Validate | Escape | Bound | Fallback | Tag | Impl / current state |
|---|---|---|---|---|---|---|---|---|
| T1 | URL `from` | U1 | Must equal a hub id | Never rendered as HTML or used in a path | n/a | Default hub, and the URL is rewritten to the hub actually shown | SOURCE for shareable URLs: `PRODUCT.md:42` "Shareable URLs (`?from=boise&hours=3&metric=pctMed`)". Fallback details ASSUMED | `App.tsx:53` falls back to `hubs[0]`; URL keeps the bad value (`App.tsx:42` uses `hubId`). Partial |
| T2 | URL `hours` | U2 | Finite number | Rendered as text only | Clamp to [1, 8] in 0.5 steps | Default 4 | SOURCE for range: `PRODUCT.md:39` "within **1–8 hours' drive**". Clamp/default ASSUMED | **NOT FOUND**: `App.tsx:22` "`useState(Number(params.get("hours") ?? 4))`" (NaN, 0, 99 accepted) |
| T3 | URL `metric` | U3 | Allowlist of metric keys | n/a | n/a | `depth`; old links keep working | SOURCE: `PRODUCT.md:88` "and keep old links working" | `App.tsx:11`, `App.tsx:23`. Implemented |
| T4 | URL `site` | U4 | Lookup key only | Never used to build a fetch path, link, or HTML; paths come from the matched snapshot record | Length irrelevant (lookup) | No detail shown | ASSUMED | `App.tsx:102`. Implemented |
| T5 | NRCS station metadata (triplet, name, state, lat/lon, elevation) in the pipeline | TB2 (NP1) | Triplet matches `^\d+:[A-Z]{2}:SNTL$`; lat/lon finite and inside the western US; state in the requested list | Name only ever rendered as text (React) and CSV; triplet only used in file names after validation | n/a | Skip the station and log it | ASSUMED | **NOT FOUND** for triplet validation: file names built at `build_data.py:74` and `publish.rs:335-338` (R7). Elevation > 0 required for forecast: `build_forecast.py:60` "`and (s.get("elev") or 0) > 0]`" |
| T6 | NRCS daily values (SWE, depth, temps, PREC, medians) | TB3 (NP2, NP5) | Number or null | Text only | Physically plausible (e.g. depth and SWE >= 0; daily gauge change <= 6") | Treat bad values as missing | SOURCE (principle): `README.md:57` "**Data quality is handled explicitly:** stale stations fade out, sensor noise is explained in the UI". Bounds ASSUMED | Partial: `metrics.py:36` (median <= 0), `obs.rs:51` "`if delta <= MAX_DAILY_PRECIP {`". No bound on depth/SWE: **NOT FOUND** |
| T7 | NRCS completeness (station count per run) | NP1, NP2 | Station count compared with the previous run | n/a | Publish only if >= 90% of last run's stations (ASSUMED threshold) | Keep the previous deploy | SOURCE for the quality target: `PRODUCT.md:65` "% of stations reporting within 48 h". Gate ASSUMED | **NOT FOUND**: an empty state list ships silently (inventory NP1) |
| T8 | NRCS hourly values in the browser | TB4 (NB1) | Response is an array of objects; elements have `stationElement.elementCode`; values have `date` + numeric `value` | Text only | Smoothing (3 h median), lag guard (6 h), and snapshot-newer guard | Snapshot values plus "Couldn't reach NRCS" and Retry; `fetchLive` never rejects | SOURCE: `README.md:53` "the browser fills the gap by pulling"; `DECISIONS.md:31` "says plainly in the UI that small changes are noise". Shape rules ASSUMED | Partial: `live.ts:55`, `live.ts:62`, `live.ts:82`. Shape not validated; a malformed body rejects and hangs the header (inventory N2) |
| T9 | Open-Meteo responses in the pipeline (forecast and previous runs) | TB5 (NP3, NP4) | Location count matches; `error` flag; finite numbers; known model ids; `hourly.time` strictly increasing | Model ids/labels come from engine constants, not from the response | Time axis length <= forecast 9 days x 24 h (history 62 days x 24 h) plus slack | Failed station listed in `failed`; all failed -> last good (<= 24 h) or unavailable | SOURCE for fallback: `README.md:97` "a failed fetch in the scheduled job republishes the last good forecast (under a day old) or marks the". Bounds ASSUMED | Partial: `openmeteo.py:129-130`, `hourly.rs:122`, `hourly.rs:145`, `hourly.rs:138`. Time axis unbounded: `hourly.rs:135` "`let n = ((times.last().unwrap() - t0) / HOUR + 1) as usize;`" |
| T10 | Open-Meteo response in the browser (Refresh) | TB5 (NB2 -> E5) | As T9 | As T9 | As T9 | Published forecast | SOURCE: `README.md:96` "If the engine or Open-Meteo is unavailable, the page shows the published" | `ForecastPanel.tsx:85-91`. Implemented except bounds |
| T11 | Upstream error text (`reason`, HTTP status) | TB6 | String | Text only (React escapes) | <= 200 characters shown | `HTTP <status>` | ASSUMED | Escaped (`ForecastPanel.tsx:188`); length bound **NOT FOUND** |
| T12 | Published JSON read by the browser (SF1-SF6) | NB6 | Required top-level shape; `forecast.status` in {ok, stale, unavailable} | Text only | n/a | SF1-SF3 fail: error screen; SF4-SF6 fail: feature hidden with a message | ASSUMED (same-origin, produced by our own pipeline) | `forecast.ts:96-97` (`usable`); other files cast without checks |
| T13 | Actions cache (`.cache/forecast`: history memo, last-good) | TB7 | Parses; last-good `built` <= 24 h old | n/a | Age <= 24 h | Unreadable -> refetch / unavailable | SOURCE: `DECISIONS.md:101` "a rate-limit memo, not state: delete it and the next run rebuilds"; `README.md:97` "(under a day old)" | `build_forecast.py:80-82`, `build_forecast.py:127-130`. Implemented |
| T14 | Committed hub list and drive times | `pipeline/hubs.json`, `pipeline/data/drive_times.json` | Changed only by reviewed commits | n/a | <= 8 h per entry | n/a | SOURCE: `DECISIONS.md:17` "and commit the result" | `build_drive_times.py:22` `MAX_HOURS = 8` (by construction) |
| T15 | OSRM table responses (manual) | TB9 (NM1) | Shape check; durations >= 0 | n/a | n/a | Abort without writing | ASSUMED | Abort-without-write holds (single write at `build_drive_times.py:52`); shape check **NOT FOUND** |
| T16 | Basemap style/tiles (OpenFreeMap) and terrain tiles (AWS) | TB8 (NB4, NB5) | n/a (third party) | Style attribution is rendered as HTML by MapLibre: accept as a trusted third party or override attribution | n/a | Map failure leaves list and details usable | SOURCE for the providers: `DECISIONS.md:47` "MapLibre GL with OpenFreeMap vector tiles. No API key, no billing, no usage caps." Fallback ASSUMED | WebGL failure handled (`SnowMap.tsx:33-38`); style/tile errors unhandled |
| T17 | CI supply chain (actions, toolchains, npm, crates) | TB10 (J2-J18) | Lockfiles; third-party actions pinned to a full commit SHA | n/a | Least privilege: `pages: write` and `id-token: write` only on the `deploy` job | n/a | ASSUMED | Lockfiles yes (`npm ci`, `--locked`); actions tag/branch-pinned; permissions workflow-wide (`deploy.yml:10-13`) |
| T18 | Engine build input (pipeline -> CLI) | E2 | serde schema | n/a | Per-station failures isolated; nothing in one station's data can abort the whole build | Failed station listed | SOURCE (code doc): `publish.rs:226` "Stations that fail are listed in `failed`, never fatal." Panic-isolation ASSUMED | A panic (e.g. T9 allocation) aborts the whole build. Partial |
| T19 | `snotel.py` arguments and NRCS output written to CSV | NM2 | argparse types | Query values URL-encoded; CSV cells not starting with `=`, `+`, `-`, `@` | n/a | n/a | ASSUMED (low risk) | URL-encoded (`snotel.py:49`); CSV formula guard **NOT FOUND** |

---

## 2. Performance budgets per entry point (P)

Approved defaults are SOURCE from `STATUS.md:14` "Mobile 4G: first map visible <= 3 s; Refresh <= 5 s; Action well inside 45-min timeout; Open-Meteo < 10,000 calls/day". Transfer sizes are ASSUMED, derived from the 3 s budget on a 4G profile (about 1.6 Mbps, 150 ms RTT): about 500 KB of compressed transfer fits in 3 s with room for parse and render. No artifacts are built at this SHA, so none of these is measured yet (Phase 5).

| ID | Entry point | Budget | Tag |
|---|---|---|---|
| P1 | A1 page load, mobile 4G | First map with markers visible <= 3 s (p75 of 5 runs, cold cache) | SOURCE (`STATUS.md:14`); percentile and run count ASSUMED |
| P2 | A1 critical-path transfer (HTML + JS + CSS + SF1-SF3) | <= 500 KB compressed total; JS <= 350 KB gzip; SF1+SF2+SF3 <= 120 KB gzip | ASSUMED |
| P3 | A1 code splitting | Recharts and the forecast panel are not on the critical path (lazy) or fit inside P2 | ASSUMED (currently in the initial bundle: inventory SF8) |
| P4 | A1 `forecast.json` (SF4) | <= 150 KB gzip; loaded after first map paint or only when needed | ASSUMED |
| P5 | A1/A2/A3 live NRCS (NB1) | Requests = ceil(new in-range stations / 40), <= 4 concurrent, 20 s timeout each; one request set per slider settle (400 ms debounce); no requests on metric change; live label updated <= 5 s p75 for Boise 4 h | Counts and timeout from code (`live.ts:6-8`, `App.tsx:77-80`); latency ASSUMED |
| P6 | A7 Refresh | Tap to updated freshness label (and re-blended panel when a site is open) <= 5 s, p75 on 4G; calls = ceil(in-range / 40) NRCS + at most 1 Open-Meteo | SOURCE (`STATUS.md:14`); call counts from code |
| P7 | A5 open a site | Series chart and published forecast visible <= 1.5 s on 4G; SF5 <= 10 KB gzip; SF6 <= 60 KB gzip | ASSUMED |
| P8 | SF7 WASM engine | <= 400 KB raw and <= 150 KB gzip; never fetched on initial load; fetched at most once per session | SOURCE for size and laziness: `DECISIONS.md:90` "The WASM file is about 335 KB before compression, fetched only when a forecast panel opens."; limits ASSUMED |
| P9 | A8 model toggle re-blend | <= 100 ms on a mid-range phone; no network | ASSUMED |
| P10 | J build job (scheduled) | p95 <= 30 min; hard limit 45 min (`deploy.yml:22` "`timeout-minutes: 45`"); `build_data.py` <= 10 min (doc says ~5); `build_forecast.py` <= 10 min including the once-a-day history fetch; engine build <= 2 min | SOURCE for principle (`STATUS.md:14`) and `README.md:103` "`# ~5 min; writes web/public/data/`"; numbers ASSUMED |
| P11 | J overall deadline | Worst-case upstream retry time must fit inside P10 (an overall deadline, not only per-call timeouts) | ASSUMED (currently per call: 498 s NRCS, ~725 s per Open-Meteo batch; inventory N12) |
| P12 | Open-Meteo, Action IP | < 10,000 calls/day including history, retries, push and manual runs; <= 500 per rolling minute (client budget) and < 5,000 per hour | SOURCE: `DECISIONS.md:110` "tier is about 10,000 a day." and `STATUS.md:14`; minute/hour limits from code comment `openmeteo.py:3` (ASSUMED as spec) |
| P13 | Open-Meteo, planned steady state | ~2,800-3,000 calls/day for Idaho | SOURCE: `DECISIONS.md:146` "the precipitation-only request (~2,800 a day for Idaho), still well inside the free tier."; code arithmetic gives ~4,630/day (Open question Q2) |
| P14 | Open-Meteo history | Fetched at most once per UTC day per station, ~21 calls per station | SOURCE: `DECISIONS.md:100` "The history request is the expensive one (about 21 Open-Meteo calls per station), so it is fetched" |
| P15 | Open-Meteo from browsers | At most 1 call per Refresh with a covered site open, plus at most 1 automatic call per site open when the published forecast is > 6 h old; none on page load | Code (`ForecastPanel.tsx:30`, `:96-111`); as spec ASSUMED |
| P16 | NRCS from the Action | <= 60 requests per run (12 station lists + ~34 data batches + ~4 observation batches) | ASSUMED (from code) |
| P17 | NRCS from browsers | <= ceil(in-range / 40) requests per page load and per Refresh per visitor | ASSUMED; conflicts with `DECISIONS.md:11` (Open question Q3) |
| P18 | Actions cache | One entry per run; <= 50 MB per entry; history refetch only on a UTC day change or a lost cache | ASSUMED |

---

## 3. Write and destructive actions (W)

| ID | Action | Code | Idempotent | Confirmation / dry run | Blast radius | Audit record | Undo | Tag / gaps |
|---|---|---|---|---|---|---|---|---|
| W1 | Deploy whole site to GitHub Pages | J16-J18 (`deploy.yml:85-101`); triggers `deploy.yml:4-8` | Yes (full replace) | Automatic; gated only by engine, pipeline and front-end tests (J9, J11, J12) | Entire live site and all data | Actions run log | **MISSING** documented rollback (re-deploy a previous artifact or revert + dispatch) | ASSUMED: a data sanity gate (T7, forecast.json parses, stations > 0) before J17. **MISSING** |
| W2 | `build_data.py` writes `stations.json`, `hubs.json`, `meta.json`, `series/*` | `build_data.py:74-85` | Yes | None | Every snapshot value on the site | stderr counts (`build_data.py:32`, `:86`) | Previous deploy stays if the job fails | Fails closed on NRCS exceptions. **MISSING**: completeness gate (T7), triplet validation (T5). Writes are in place, not atomic (ASSUMED acceptable in CI's fresh checkout) |
| W3 | `build_forecast.py` deletes `forecast/` before running the engine | `build_forecast.py:215-216` | Yes | None | Forecast detail for every station | Logs | Fallback (W5/W6) on engine failure | Gap: an engine timeout raises instead of falling back (inventory N3) |
| W4 | Promote this run to last-good (overwrites the cache copy) | `build_forecast.py:140-146`, called at `:223` | Yes | None | The 24-hour fallback | Logs | Next good run | SOURCE for last-good existing: `README.md:97`. ASSUMED requirement: promote only if >= 90% of stations built and the blend has history. **MISSING** (inventory N6) |
| W5 | Republish last-good as `stale` | `build_forecast.py:121-137` | Yes | Age check <= 24 h (`:129`) | Forecast index and details | `staleReason` field + `::warning::` | Next good run | SOURCE: `README.md:97-98`. UI shows "(Open-Meteo didn't answer the last update)" (`ForecastPanel.tsx:162`) |
| W6 | Write `forecast.json` with `status: unavailable` | `build_forecast.py:114-118` | Yes | None | Forecast ranking and panel | `reason` field + `::warning::` | Next good run | SOURCE: `README.md:98` "forecast unavailable without failing the deploy." Note: `forecast/` from the previous step may already be deleted (W3) |
| W7 | Save history cache; delete other days' files | `build_forecast.py:85-90` | Yes | None | Verification history memo | Logs | Refetch (~1,850 calls) | SOURCE: `DECISIONS.md:101` "a rate-limit memo, not state". Gap: deletes yesterday's file before the fallback reads it (inventory N4) |
| W8 | `actions/cache` save (new key each run) | `deploy.yml:76-80` | n/a | Only default-branch runs (push to main, schedule, dispatch); no PR trigger | Next runs' history and last-good | Actions cache list | Delete cache entries | SOURCE: `DECISIONS.md:101-102`. OK |
| W9 | Engine CLI writes `DIR/forecast/*.json` then `DIR/forecast.json` | `main.rs:33-40` | Yes | None | Forecast output | stderr summary | Re-run | Index written last (good). File names unvalidated (T5) |
| W10 | Regenerate web test fixtures | `engine/tests/galena.rs:146-155` | Yes | Opt-in env var | `web/src/test/fixtures/forecast.json`, `490_ID.json` | git diff | `git checkout` | SOURCE: `README.md:122` "`SNOW_WRITE_FIXTURES=1 cargo test` (in `engine/`) regenerates the front end's test fixtures from real engine output." OK |
| W11 | Rebuild drive times | `build_drive_times.py:51-52` | Yes | Manual run; `--only` merges | `pipeline/data/drive_times.json` (all hub tables) | git diff | `git checkout` | SOURCE: `DECISIONS.md:17`. ASSUMED: diff reviewed before commit |
| W12 | Build WASM into `web/public/engine/` | `engine/build-wasm.sh:7-9` | Yes | n/a | Local/CI build output | n/a | Rebuild | OK |
| W13 | `snotel.py --out` writes a CSV | `snotel.py:80-83` | Yes | None; overwrites without prompt | User-chosen path | stderr line | n/a | ASSUMED acceptable (user-invoked CLI) |
| W14 | `history.replaceState` rewrites the URL | `App.tsx:44` | Yes | n/a | Current tab URL | n/a | n/a | Not destructive. Listed because it normalizes `metric` but not `from`/`hours` (T1, T2) |

No write path accepts input from a visitor: the site has no backend (`README.md:52` "**No backend, $0 to run.**").

---

## 4. Failure modes (F)

"Required" quotes the docs where they say something (SOURCE); otherwise ASSUMED.

| ID | Entry point x dependency x condition | Required behavior | Tag | Implemented where |
|---|---|---|---|---|
| F1 | J13 x NRCS x down (all retries fail) | Job stops before deploy; the previous site stays live; browser live data fills the gap | ASSUMED (consistent with `README.md:53` "so the snapshot can be many hours old; the browser fills the gap") | `snotel_api.py:20-22` re-raises; `build_data.py` has no try. Implemented (fail closed) |
| F2 | J13 x NRCS x slow | Finish inside P10 or fail fast with a clear log; never hit the 45-min kill | ASSUMED | **NOT FOUND**: per-call 120 s x 4 tries, no overall deadline (inventory N12) |
| F3 | J13 x NRCS x partial (station missing from a batch) | Station shown faded, labeled stale | SOURCE: `DECISIONS.md:37` "Fade stations that haven't reported in 2+ days, and label them "stale" in the list." | `build_data.py:47`, `metrics.py:42`, `SnowMap.tsx:75`, `App.tsx:179` |
| F4 | J13 x NRCS x malformed (missing keys, wrong types) | Fail closed (no deploy) or skip bad records with a log; never publish garbage | ASSUMED | Fails closed by KeyError (no explicit validation). Partial |
| F5 | J13 x NRCS x a state returns zero stations | Do not publish a dataset missing a state (T7) | ASSUMED | **NOT FOUND** |
| F6 | J15 x NRCS observations x down/partial | Station graded without observations (regional/prior weights), logged | ASSUMED | `build_forecast.py:105-107`; `publish.rs:174-178` |
| F7 | J15 x Open-Meteo forecast x down (all batches fail) | Republish last good if under a day old, else mark unavailable; deploy continues | SOURCE: `README.md:97-98` | `build_forecast.py:179-180`, `:121-154` |
| F8 | J15 x Open-Meteo x daily limit | Stop sending immediately; fallback as F7 for stations without a forecast | SOURCE (code doc) `openmeteo.py:23` "A request that failed after retries, or one not worth retrying (the daily limit)." | `openmeteo.py:111-112`, `:137-140` |
| F9 | J15 x Open-Meteo x 429 per-minute/hour | Back off and retry; stay under the minute budget | ASSUMED | `openmeteo.py:113-114`; budget `openmeteo.py:41-50` |
| F10 | J15 x Open-Meteo x partial (some batches fail) | Built stations publish; failed stations listed; the UI says the station's forecast is unavailable (not "not covered") | SOURCE for listing: `publish.rs:145` "Stations we couldn't build, with the reason." UI wording ASSUMED | Listing implemented (`publish.rs:244-246`). UI **NOT FOUND**: shows "`${site.st} is next on the list.`" for failed Idaho stations (`ForecastPanel.tsx:141`, inventory N5) |
| F11 | J15 x Open-Meteo Previous Runs x down/partial | Use yesterday's cached history, else regional/prior weights, with a warning | SOURCE (code comment) `build_forecast.py:196` "Yesterday's history is still a fine record of skill; better than priors alone." | `build_forecast.py:195-198`. Gap when part of the batch succeeded (inventory N4) |
| F12 | J15 / A7 x Open-Meteo x malformed (wrong location count, error flag, NaN, odd time axis) | Station fails cleanly; no crash, no huge allocation | ASSUMED | `openmeteo.py:129-130`; `hourly.rs:122-152`. Time-axis size unbounded (`hourly.rs:135`) |
| F13 | J15 x engine x missing/crash at `models` | Republish last good (<= 24 h) or unavailable; deploy continues | SOURCE (code doc) `build_forecast.py:14` "Never fails the deploy. If Open-Meteo or the engine fails, it republishes the last good forecast (if under a" | Writes unavailable without trying last-good (`build_forecast.py:162-166`). Partial |
| F14 | J15 x engine x non-zero exit at `build` | As F13 | SOURCE as F13 | `build_forecast.py:221-222`. Implemented |
| F15 | J15 x engine x hangs > 600 s | As F13 | SOURCE as F13 | **NOT FOUND**: `subprocess.TimeoutExpired` uncaught (`build_forecast.py:217-218`); step fails, deploy fails |
| F16 | J14/J15 x cache x missing (first run, eviction, previous job failed) | Rebuild from scratch; same result; stay under P12 | SOURCE: `DECISIONS.md:101-102` "delete it and the next run rebuilds the same result." | Rebuild implemented (`build_forecast.py:183-194`). Budget risk: a failing job saves no cache, so each run refetches history (~1,850 calls); 8 such runs a day exceed 10,000 |
| F17 | J15 x cache x corrupt | Ignore and refetch; last-good unusable -> unavailable | ASSUMED | `build_forecast.py:80-82`, `:127-128`. Implemented |
| F18 | Engine x a model missing days (HRRR past ~2 days, RRFS past 3, GFS copying HRRR) | No weight that day; others renormalized; UI says "not used" | SOURCE: `README.md:80-82` "A model that doesn't cover a day (HRRR past about two days, RRFS past three," ... "gets no weight that day, and the page says "not used" rather than showing a share." | `blend.rs:231`, `blend.rs:242`, `daily.rs:13`, `hourly.rs:75-112`; UI `ForecastPanel.tsx:306`, `:338`, `:418` |
| F19 | Engine x a model missing entirely | Excluded from blend and chips; weights renormalized | ASSUMED (follows F18) | `hourly.rs:158-166` (skips all-null), `ForecastPanel.tsx:151-152` |
| F20 | Engine x no model covers a day | Day shows "–", no call | ASSUMED | `blend.rs:266-267`, `calls.rs:90-93`, `forecast.ts:171-175` |
| F21 | A5/A7/A8 x WASM x fails to load | Published forecast shown; toggles disabled with an explanation | SOURCE: `DECISIONS.md:90-91` "If it fails" / "to load, the page shows the published forecast." | `engine.ts:41-43`, `ForecastPanel.tsx:80-84`, `:301-302`. Note: failure memoized for the session (no retry) |
| F22 | A8 x WASM x re-blend throws | Published forecast | SOURCE as F21 | `ForecastPanel.tsx:116-120` |
| F23 | A5/A7 x Open-Meteo (browser) x down/slow/429 | Published forecast plus the reason; within 20 s | SOURCE: `README.md:96-97` | `forecast.ts:140-151`, `ForecastPanel.tsx:89-91`, `:187-189` |
| F24 | A1/A7 x NRCS (browser) x down | Snapshot shown; "Couldn't reach NRCS" and Retry | SOURCE (principle): `README.md:53-54`; wording ASSUMED | `live.ts:167-169`, `App.tsx:134` |
| F25 | A1/A7 x NRCS (browser) x partial | "Live readings for X of Y sites"; Retry refetches the failed ones | ASSUMED | `live.ts:171-176`, `App.tsx:64` |
| F26 | A1/A7 x NRCS (browser) x malformed body | Treated as failed batch; never stuck loading | ASSUMED | **NOT FOUND**: rejection leaves `pending` > 0 forever (inventory N2) |
| F27 | A1 x NRCS (browser) x a station lagging the others | No 24 h / 3 day change for it (an old storm can't rank as new) | ASSUMED (code comment `live.ts:12-13`) | `live.ts:62-66` |
| F28 | A1 x live reading older than the snapshot | Keep the snapshot | ASSUMED | `live.ts:82` |
| F29 | A1 x stale snapshot (Action late or failing) | Header shows snapshot age; live data fills; forecast ranking blanks stations whose hourly blend no longer covers 72 h; detail auto-refreshes if > 6 h old | SOURCE: `README.md:53` "GitHub often runs scheduled jobs late, so the snapshot can be many hours old"; mechanics ASSUMED | `live.ts:181`, `forecast.ts:104-117` (`have >= 65`), `ForecastPanel.tsx:105-111` |
| F30 | A1 x SF1-SF3 x missing/404 | Clear error screen | ASSUMED | `App.tsx:36`, `App.tsx:114` |
| F31 | A1 x SF4 x missing or `unavailable` | Map and other metrics work; forecast metric says it is unavailable | SOURCE (code comment) `App.tsx:37`; ASSUMED as spec | `App.tsx:38`, `App.tsx:161`, `ForecastPanel.tsx:142-143` |
| F32 | A5 x SF5 / SF6 x 404 | Message in the panel; rest works | ASSUMED | `SiteDetail.tsx:79`, `ForecastPanel.tsx:192` |
| F33 | A1 x static JSON x slow | Loading state; no infinite wait | ASSUMED | **NOT FOUND**: no timeout on same-origin fetches (NB6) |
| F34 | A1 x WebGL unavailable | List and details work | ASSUMED | `SnowMap.tsx:33-38`, `:136` |
| F35 | A1/A10 x OpenFreeMap / AWS terrain x down | List and details work; map shows a message | ASSUMED | **NOT FOUND** (no `error` handler; markers depend on style `load`) |
| F36 | NM1 x OSRM x down | Committed drive times unaffected; live site never calls OSRM | SOURCE: `PRODUCT.md:78` "Drive times are precomputed and committed, so routing outages don't affect the live site." | `build_drive_times.py:52` single write; no OSRM in `web/src` |
| F37 | J x third-party action / registry outage | Job fails before deploy; previous site stays | ASSUMED | Implicit |
| F38 | J18 x Pages deploy fails | Previous site stays; run marked failed | ASSUMED | GitHub behavior |
| F39 | J15 x last-good older than 24 h | Mark unavailable rather than show an old forecast | SOURCE: `README.md:97` "(under a day old)" | `build_forecast.py:129-130` |
| F40 | Engine x a hostile station input (e.g. T9 time axis) | Only that station fails | ASSUMED | **NOT FOUND**: a panic aborts the whole build (T18) |

---

## 5. Behavioral claims (C)

Each claim is what the spec auditor checks against code and tests. "Impl" is the drafter's pointer, not a verdict.

| ID | Claim (quoted) | Source | Impl pointer | Drafter note |
|---|---|---|---|---|
| C1 | "temperature-based snow ratio (8:1 near freezing," "up to 13:1 when cold, rain above 35°F)" | `README.md:70-71` | `slr.rs:22-26` (8, 13, 0.25/°F, cap at 12°F); UI copy `ForecastPanel.tsx:365-366` | |
| C2 | Rain/snow split: all snow at or below 32°F, all rain at or above 35°F, linear between | ASSUMED from code doc `slr.rs:6` | `slr.rs:18-20`, `slr.rs:29-31` | Docs say "rain above 35°F"; code is all rain *at* 35°F |
| C3 | "Hourly precipitation, temperature, and 10 m wind from HRRR, RRFS, NBM," "ECMWF IFS, ECMWF AIFS, GFS, ICON, and GEM" | `README.md:67-68` | `model.rs:20-49`; `openmeteo.py:62` | |
| C4 | "downscaled to each station's" "elevation" | `README.md:68-69` | `openmeteo.py:58`, `forecast.ts:126`; elevation required `build_forecast.py:60` | |
| C5 | "The Previous Runs API gives what each model forecast 1 to 5 days ahead" | `README.md:72` | `openmeteo.py:73-75` (`leads=5`); `weights.rs:39` | |
| C6 | "Over a rolling 60 days the engine computes, per station, model, and" "lead day, the typical miss on wet days and the wet/dry bias." | `README.md:73-74` | `build_forecast.py:38`; `publish.rs:179`; `verify.rs:66-73` | |
| C7 | "observed precipitation from each station's gauge (`PREC` tomorrow minus `PREC` today)." | `DECISIONS.md:99` | `obs.rs:35-54` (negatives -> 0, > 6" dropped, Oct 1 reset skipped) | |
| C8 | "Only wet days count." | `DECISIONS.md:100` | `verify.rs:13`, `verify.rs:44` (gauge or forecast > 0.05") | |
| C9 | History "is fetched" "once per day and kept in the Action's cache" | `DECISIONS.md:100-101` | `build_forecast.py:183-194`; `deploy.yml:76-80` | Gap N4 |
| C10 | "Smaller misses earn much more weight." / "sharpen the weights (error to the 16th power, so the best model gets about" "half the weight)" | `README.md:75`; `DECISIONS.md:125-126` | `weights.rs:42`, `weights.rs:132` | "about half" is checkable on the live run |
| C11 | "A station with a short record" "leans on the record of every Idaho station combined" | `README.md:75-76` | `publish.rs:249-256`, `weights.rs:187-193`, `weights.rs:43` (shrink 12) | |
| C12 | "with no record anywhere, on lead-time defaults (short-range US" "models for days 0-1, ECMWF and AIFS from day 3)" | `README.md:76-77` | `model.rs:20-49` priors, `model.rs:60-67` | NBM has the top day-0 prior |
| C13 | "turn off the bias correction" | `DECISIONS.md:126` | `weights.rs:68` (`bias_correct: false`) | |
| C14 | "The forecast is the weighted mean; the range is the models' weighted 20th-80th percentile," | `README.md:79` | `blend.rs:251-256`, `blend.rs:314-315`, `blend.rs:402-403` | Range is widened to include the mean (`blend.rs:316-320`) |
| C15 | "A model that doesn't cover a day" ... "gets no weight that day, and the page says "not used" rather than showing a share." | `README.md:80-82` | see F18 | |
| C16 | GFS gets no weight "while it copies HRRR" | `README.md:81` | `model.rs:53`, `hourly.rs:75-112` | |
| C17 | "Each" "day gets a plain call: Powder, Dense, Rain risk, Crust risk, Stayed cold." | `README.md:81-82` | `calls.rs:12-25`, `calls.rs:135-149` | Code also emits "Light snow" and "No new snow" (Q9) |
| C18 | UI: "Powder is 4" or more with highs at or below 31°F" | `ForecastPanel.tsx:372` (UI copy) | `calls.rs:29-30`, `calls.rs:96-98` | Code also calls Powder on day N if day N-1 had >= 4" and day N's high <= 30°F |
| C19 | "None of it is an avalanche rating" | `README.md:82-83` | `calls.rs:1-2`; UI `ForecastPanel.tsx:125-133` | |
| C20 | "prevailing direction (a circular mean, so 350° and 10° average to" "north)" | `README.md:84-85` | `daily.rs:123-140`, `blend.rs:81` | Weighted by blend weight x speed |
| C21 | "Blend each day's peak sustained wind, peak gust, and prevailing direction with the same weights as the" "snow." | `DECISIONS.md:138-139` | `blend.rs:73-83`, `blend.rs:279-283` | Wind uses `w > 0` per model, not the day-coverage rule used for snow |
| C22 | "Flag "Wind loading" when a day has at least 2" of new snow that day or the day before, and a peak sustained" "wind of at least 15 mph or gusts of at least 30 mph" | `DECISIONS.md:139-140` | `calls.rs:38-42`, `calls.rs:61-64` | Day 0 ignores yesterday's snow (`calls.rs:84`, inventory N8) |
| C23 | The badge "sits beside the ski call, the copy says "likely drifting on lee slopes, check your avalanche center," and it" "links there." | `DECISIONS.md:141-142` | `ForecastPanel.tsx:236-240`, `:250-256` | |
| C24 | "wind isn't graded against observations yet." | `README.md:88` | `openmeteo.py:75` (history has no wind) | |
| C25 | "A walk-forward test re-blends each past day using only what was known before it" | `README.md:89` | `eval.rs:1-5`, `eval.rs:57`; published at `publish.rs:317-326` | |
| C26 | "publishes" "the table (`skill.tuning` in `forecast.json`)." | `DECISIONS.md:123-124` | `publish.rs:133`, `publish.rs:321-325` | |
| C27 | "Refresh pulls the latest model run for the open station from Open-Meteo and re-blends it with the" "published weights in WebAssembly" | `README.md:94-95` | `ForecastPanel.tsx:76-94`, `:113-123` | |
| C28 | "You can also" "turn models off to see how the blend moves." | `README.md:95-96` | `ForecastPanel.tsx:154-155` (last model cannot be turned off) | |
| C29 | "If the engine or Open-Meteo is unavailable, the page shows the published" "forecast" | `README.md:96-97` | F21-F23 | |
| C30 | "a failed fetch in the scheduled job republishes the last good forecast (under a day old) or marks the" "forecast unavailable without failing the deploy." | `README.md:97-98` | F7, F13-F15, F39 | Gaps F13, F15 |
| C31 | "A daily snapshot is rebuilt every few hours" / "every 3 hours" | `README.md:9`; `DECISIONS.md:9` | `deploy.yml:7` | |
| C32 | "the page tops it up with live hourly readings from the NRCS when you open it or tap Refresh" | `README.md:10` | `App.tsx:78-81`, `App.tsx:128-131` | |
| C33 | "pulling" "hourly depth and SWE for the stations in range straight from the NRCS API" | `README.md:53-54` | `live.ts:111-139` (`SNWD,WTEQ`, in-range only) | |
| C34 | "That is also where the "New snow (24 hr)" metric comes from." | `README.md:55` | `live.ts:72`, `metrics.ts` `dDepth24` | |
| C35 | "**Drive times are precomputed** from 15 mountain-west cities, so the live site never depends on a routing service." | `README.md:56` | `pipeline/hubs.json` (18 hubs); no OSRM in `web/src` | Count mismatch (Q1) |
| C36 | "Precompute drive times from 15 mountain-west hubs to every station within 8 hours" | `DECISIONS.md:17` | `build_drive_times.py:22` | Count mismatch (Q1) |
| C37 | "Fade stations that haven't reported in 2+ days, and label them "stale" in the list." | `DECISIONS.md:37` | `metrics.py:41-42` (`> 2`), `live.ts:100` (`> 2`), `SnowMap.tsx:75`, `App.tsx:179` | Threshold reading (Q4) |
| C38 | "Show three lines. Last season is the comparison people remember. The median is the objective baseline." | `DECISIONS.md:43` | `SiteDetail.tsx:90-92` | |
| C39 | "V1 shows the 3-day depth change and says plainly in the UI that small changes are noise." | `DECISIONS.md:31` | `metrics.ts:39` help text | |
| C40 | "MapLibre GL with OpenFreeMap vector tiles." / "Shaded relief comes from the free AWS Terrain Tiles (terrarium DEM), drawn as a MapLibre hillshade layer under Positron's labels" | `DECISIONS.md:47-48` | `SnowMap.tsx:8-10`, `SnowMap.tsx:51-65` | |
| C41 | Avalanche: our signals "are never combined into a score that looks like a danger rating." | `DECISIONS.md:55` | `calls.rs:1-5`; no score in UI | |
| C42 | "Forecast the ~85 Idaho stations first" / "The state" "list is one setting (`FORECAST_STATES` in `pipeline/build_forecast.py`)." | `DECISIONS.md:111-112` | `build_forecast.py:37` | |
| C43 | "The "Forecast snow" ranking is blank outside Idaho, and the UI says so." | `DECISIONS.md:113` | `metrics.ts:47`, `ForecastPanel.tsx:141` | |
| C44 | "the site loads the same" "code compiled to WebAssembly, lazily, only when a forecast panel opens." | `DECISIONS.md:86-87` | `ForecastPanel.tsx:67-69`, `engine.ts:34-46` | |
| C45 | "A test checks that the WASM build reproduces the" "native output exactly." | `DECISIONS.md:87-88` | `web/src/engine.node.test.ts:19-22` | Compares with a committed fixture, and is skipped when the WASM isn't built (`engine.node.test.ts:18`) |
| C46 | "The WASM file is about 335 KB before compression" | `DECISIONS.md:90` | not built | Measure in Phase 5 |
| C47 | "Python stays the fetcher, standard library only." | `DECISIONS.md:91` | `pipeline/*.py` imports are all stdlib | |
| C48 | "About 3,000 calls a day leaves" "room to grow." / "(~2,800 a day for Idaho)" | `DECISIONS.md:113-114`; `DECISIONS.md:146` | inventory 3b arithmetic: ~4,630/day | Q2 |
| C49 | "Open-Meteo" "is a free tier with rate limits and a CC BY 4.0 attribution requirement, which the UI and README carry." | `DECISIONS.md:75-76` | `App.tsx:194-195`, `ForecastPanel.tsx:382-383`, `README.md:140-141` | |
| C50 | "Shareable URLs (`?from=boise&hours=3&metric=pctMed`)" | `PRODUCT.md:42` | `App.tsx:41-45` | T1, T2 |
| C51 | "Map + ranked list of SNOTEL sites within **1–8 hours' drive** of 15 mountain-west hub cities" | `PRODUCT.md:39` | `App.tsx:150` | URL bypasses the range (T2); hub count (Q1) |
| C52 | "Mobile layout (map on top, list below)" | `PRODUCT.md:44` | `styles.css:68-72` | |
| C53 | "% of stations reporting within 48 h" "(shown in `meta.json`)" | `PRODUCT.md:65` | `build_data.py:83-85` (`reporting` = not stale, stale = > 2 calendar days) | 48 h vs > 2 days (Q4) |
| C54 | "Data refreshes every 3 hours, with no backend server" | `PRODUCT.md:45` | `deploy.yml:7` | |
| C55 | "Data can be up to 3 hours old" | `DECISIONS.md:10` | n/a | Conflicts with `README.md:53` (Q5) |
| C56 | "NRCS sees one request batch every 3 hours instead of one per visitor." | `DECISIONS.md:11` | Contradicted by NB1 | Q3 |
| C57 | "Analytics are not wired in yet." | `PRODUCT.md:69` | `web/index.html` loads only the app bundle | |
| C58 | Drive-time disclaimer: "Drive times assume summer roads" (UI) and "summer road network (check winter closures!)" | `App.tsx:192` (UI); `README.md:143` | `App.tsx:192-193` | |
| C59 | "Use this to decide where to look," "not as a statement about avalanche or slope conditions." | `README.md:147-148` | `ForecastPanel.tsx:125-133` | |
| C60 | Live % of normal rescales by the snapshot's implied median; drops the percentage when it can't | ASSUMED (code comment `live.ts:83-84`) | `live.ts:85-90` | |
| C61 | The page sums the next 72 hours "from its own" "clock, so the ranking stays right when the scheduled build is hours old" | ASSUMED (code comment `forecast.ts:100-101`) | `forecast.ts:104-117`, `App.tsx:85-90` | |
| C62 | "Offer only snow depth, 3-day depth change, and % of median SWE." | `DECISIONS.md:25` | Superseded: 5 metrics (`types.ts:39`) | Doc drift (Q10) |

---

## 6. Scenario set (S) and pass threshold

Runner: Playwright against `vite preview` of a build made from fixtures (deterministic), plus the one approved live pipeline run (`STATUS.md:15` "Full live pipeline run approved (Phase 5 only, once).") for S18-S20 and S29. Network faults injected with Playwright request routing; pipeline faults with the existing `fetch=` test hooks (`build_forecast.py:157` `fetch=None`).

| ID | Scenario | Steps | Success criteria | Specs covered |
|---|---|---|---|---|
| S1 | Default landing | Open `/` (no params), mobile 4G profile, cold cache | Map with markers <= 3 s; list sorted by depth desc; header ends in "Live hourly readings · updated just now" | P1, P2, C31-C33 |
| S2 | Shared link, forecast ranking | Open `?from=boise&hours=4&metric=fcst3` | Idaho sites ranked by forecast; non-Idaho show "–"; help says "Idaho stations only for now" | C43, C50, T3 |
| S3 | Shared link, % of normal | Open `?from=boise&hours=4&metric=pctMed` | Ranked by % of normal; colors from the RdYlBu ramp | C50 |
| S4 | Deep link to a site | Open `?from=boise&hours=4&site=490:ID:SNTL` | Detail opens with season chart (three lines) and forecast panel | T4, C38 |
| S5 | Bad params | Open `?from=nowhere&hours=abc&metric=bogus&site=x` | Boise shown and URL normalized; hours defaults/clamps; metric depth; no crash | T1-T4 |
| S6 | Change hub and drag slider | Select Ketchum, drag 2 -> 6 h | One NRCS request set per settle; only newly in-range stations requested; map re-frames | A2, A3, P5 |
| S7 | Refresh, no site open | Tap Refresh | Label updates <= 5 s; NRCS requests = ceil(in-range / 40) | A7, P6 |
| S8 | Refresh with an Idaho site open | Open Galena Summit, tap Refresh | One Open-Meteo request; status "Re-blended in your browser from the latest model run"; <= 5 s | C27, P6, P15 |
| S9 | Model toggles | Turn GFS and ICON off, then "Use all models" | Blend changes; chips show "off"; last model cannot be turned off; no network | A8, A9, C28, P9 |
| S10 | "Not used" display | Site where HRRR doesn't cover day 3+ | Chips/table say "not used"; tooltip lists "Not used this day" | C15, F18 |
| S11 | Wind loading | Fixture day with >= 2" and gust >= 30 mph | Badge beside the call; note with avalanche.org link; never phrased as a rating | C22, C23, C19 |
| S12 | NRCS blocked in browser | Route NRCS to 503 | Snapshot values; "Couldn't reach NRCS. Showing ..."; Retry works after unblocking | F24, F25 |
| S13 | NRCS malformed in browser | Route NRCS to `[null]` | Treated as failed; header not stuck on "Getting live readings…"; Refresh usable | F26, T8 |
| S14 | Open-Meteo blocked in browser | Route Open-Meteo to 429 with `reason` | Published forecast; "Couldn't get the latest run (<reason>)" | F23, T10, T11 |
| S15 | WASM blocked | Route `engine/*` to 404 | Published forecast; chips disabled with the explanation; Refresh shows "the in-browser engine didn't load" | F21, C44 |
| S16 | No WebGL / tiles down | Disable WebGL; separately route tiles to 503 | List and details usable; map message shown | F34, F35, T16 |
| S17 | Non-Idaho site and failed Idaho site | Open a Utah site; open an Idaho site listed in `forecast.failed` | Utah: "covers Idaho stations for now"; failed Idaho: says the forecast is unavailable, not "next on the list" | C43, F10 |
| S18 | Pipeline happy path (live, once) | `build_data.py` then `build_forecast.py` with a fresh cache | Both succeed; status `ok`; build job time and Open-Meteo calls logged; extrapolated daily calls < 10,000 | P10-P14, C9 |
| S19 | Pipeline, Open-Meteo down, last-good <= 24 h | `fetch=` hook returns all failed | `forecast.json` status `stale` with `staleReason`; exit 0; UI shows "(Open-Meteo didn't answer the last update)" | F7, W5, C30 |
| S20 | Pipeline, Open-Meteo down, no last-good | Same, empty cache | Status `unavailable`; exit 0; map works; fcst3 help says unavailable | F7, F31, W6 |
| S21 | Engine missing / failing / hanging | Point `--engine` at a missing file; a script exiting 1; a script sleeping > timeout | Each: last-good or unavailable, exit 0 | F13-F15 |
| S22 | Cache deleted | Run twice with and without cache on the same inputs | Same `forecast.json` apart from timing fields | F16, C9 |
| S23 | Partial history failure | History hook fails some batches after others succeed, with yesterday's file present | Failed stations use yesterday's history | F11 |
| S24 | NRCS down during `build_data.py` | Fail all NRCS requests | Step fails before deploy; nothing written to Pages | F1 |
| S25 | NRCS returns zero stations for a state | Stub one state empty | Build refuses to publish (T7 threshold) | F5, T7 |
| S26 | Hostile NRCS metadata | Station name `<img src=x onerror=alert(1)>`, triplet `../../x:ID:SNTL` | Name renders as text; no file written outside `series/`/`forecast/` | T5, R1, R7 |
| S27 | Hostile Open-Meteo response | Times out of order / spanning years; NaN; wrong location count | Station(s) fail cleanly; no crash or OOM; other stations publish | T9, T18, F12, F40 |
| S28 | WASM parity | `npm test` with the WASM built | Re-blend equals the native fixture exactly | C45 |
| S29 | snotel.py CLI (live, <= 3 calls) | `find "mores"`, `data 637:ID:SNTL --start ... --median`, `near ... --hours 2` | CSV with the documented columns | NM2 |
| S30 | Mobile layout | 375 x 812 viewport | Map on top (45dvh), list below | C52 |

**Pass threshold (ASSUMED):** every deterministic scenario (all except S18 and S29) passes 100% on 3 consecutive runs; S18 and S29 pass once in the approved live run; perf scenarios (S1, S7, S8) meet their budgets at p75 over 5 runs. Any S failure on a SOURCE item is a release blocker; failures on ASSUMED items go to the user as decisions.

---

## 7. Spec item counts

| Category | Items | SOURCE | ASSUMED / mixed |
|---|---|---|---|
| Data trust (T) | 19 | 9 cite a doc or approval | 10 ASSUMED |
| Performance (P) | 18 | 7 | 11 |
| Write/destructive (W) | 14 | 7 | 7 |
| Failure modes (F) | 40 | 13 | 27 |
| Behavioral claims (C) | 62 | 59 | 3 (C2, C60, C61) |
| Scenarios (S) | 30 | n/a | threshold ASSUMED |

---

## Open questions

These need the user's decision; the drafter did not guess.

- **Q1 Hub count.** Docs say 15 hubs (`README.md:56` "from 15 mountain-west cities"; `DECISIONS.md:14`; `DECISIONS.md:17`; `PRODUCT.md:39`); `pipeline/hubs.json` and `pipeline/data/drive_times.json` have 18 (adds Grand Junction, Durango, Steamboat). Update the docs, or is 15 the spec?
- **Q2 Open-Meteo daily budget.** Docs plan ~2,800-3,000/day (`DECISIONS.md:113`, `DECISIONS.md:146`). From the code: ~2,784 forecast + ~1,850 history = ~4,630/day, before push/manual runs and retries; ~17,600/day if the cache stops being saved. Which number is the spec, and should the Action enforce a daily cap?
- **Q3 NRCS load per visitor.** `DECISIONS.md:11` "NRCS sees one request batch every 3 hours instead of one per visitor." conflicts with the shipped browser live fetch (`README.md:53-54`). Is there a per-visitor or aggregate NRCS budget to hold to?
- **Q4 Stale threshold.** "2+ days" (`DECISIONS.md:37`, `PRODUCT.md:43`, UI `App.tsx:193`) vs code `> 2` days (`metrics.py:42`, `live.ts:100`), so a station last seen 2 days ago is not stale. And `PRODUCT.md:65` measures "within 48 h". Which is intended: >= 2 days, > 2 days, or 48 hours?
- **Q5 Snapshot age.** `DECISIONS.md:10` "Data can be up to 3 hours old" vs `README.md:53` "the snapshot can be many hours old". Is there a maximum snapshot age after which the UI should warn more strongly?
- **Q6 "Never fails the deploy".** Should every forecast failure (including an engine hang over 600 s and a missing `stations.json`) still deploy? Should an engine `models` failure try last-good first (as the docstring says) rather than going straight to unavailable?
- **Q7 Promotion to last-good.** Should a mostly-failed build (e.g. < 90% of stations) publish as `ok` and become the 24-hour fallback?
- **Q8 Wind loading on day 0.** Should today's badge count yesterday's observed snow (the sensor's recent gain is available), to match "that day or the day before" (`DECISIONS.md:139`)?
- **Q9 Ski calls list.** README lists five calls (`README.md:82`); code also emits "Light snow" and "No new snow". Update the docs, or restrict the code?
- **Q10 Stale decisions.** Decision #3 (three metrics) is superseded by five metrics, and Decision #9 (hourly fetch in the pipeline) was shipped in the browser instead. Treat those entries as historical, not spec?
- **Q11 `hours` out of range.** Clamp to [1, 8] (T2 assumes this) or reject and use the default 4?
- **Q12 Data completeness gate.** Block the deploy when NRCS returns far fewer stations than last time? Proposed threshold 90% (T7); confirm or change.
- **Q13 Front-end size budgets.** P2-P4, P7-P9 numbers are proposals (JS <= 350 KB gzip, critical path <= 500 KB). Confirm, and whether Recharts and `forecast.json` must move off the critical path.
- **Q14 Action duration.** Confirm p95 <= 30 min for the build job (P10) and whether an overall upstream deadline (P11) is required.
- **Q15 Rollback.** Is "revert on main and wait for or dispatch the workflow" the accepted rollback for a bad deploy, or should a faster path (re-deploy a previous Pages artifact) be documented?
- **Q16 CI hardening.** Require SHA-pinned third-party actions and per-job permissions (T17), or accept the current tag pins and workflow-level `pages: write` / `id-token: write`?

## Interim rulings on the open questions (orchestrator, by the user's delegation; REVIEW ON RETURN)

The user approved drafted specs and asked for fixes without waiting. Each ruling below is the conservative reading; anything that would change user-visible behavior or reverse a decision is left UNDECIDED and is not fixed.

| Q | Ruling | Fixable in the loops? |
|---|---|---|
| Q1 | Code (18 hubs) is the truth; the docs are stale. | Yes, doc update |
| Q2 | Spec: total Open-Meteo calls stay under 10,000/day **including** the cache-miss case. Doc numbers must match the code. | Yes: docs; a cap or cheaper cache-miss path if simple and behavior-neutral |
| Q3 | No per-visitor NRCS budget is defined. Report the per-visitor load; DECISIONS #1 wording is a doc finding. | Doc only |
| Q4 | Keep the code's `> 2 days`; UI/doc wording mismatch is a doc finding. | Doc/label wording only |
| Q5 | No new warning threshold. | No (UNDECIDED) |
| Q6 | Yes: no forecast failure may fail the deploy (README claim). An engine `models` failure should try last-good first, as the docstring says. | Yes |
| Q7 | UNDECIDED (changes what is published). | No |
| Q8 | UNDECIDED (user-visible badge logic). | No |
| Q9 | Docs follow the code. | Yes, doc update |
| Q10 | Decisions #3 and #9 are historical, not spec. | Doc note only |
| Q11 | Non-numeric or invalid `hours` falls back to the default 4; numeric values clamp to the range the UI offers. | Yes |
| Q12 | UNDECIDED (would block deploys). | No |
| Q13 | Proposed budgets accepted as ASSUMED. Moving heavy code off the critical path is allowed if the UI is unchanged. | Yes, if UI unchanged |
| Q14 | Accept build job p95 <= 30 min. No overall upstream deadline required. | n/a |
| Q15 | Document the current rollback path; no new mechanism. | Doc only |
| Q16 | Per-job permissions and SHA-pinned third-party actions are adopted as spec (standard hardening, no behavior change). | Yes |

### Orchestrator rulings on reviewer questions (loop 1)

- **SRE Q: a per-batch retry cap or overall forecast deadline vs Q14.** Compatible. Q14 only says an overall *upstream* deadline is not required for the job; ruling Q6 (the forecast never fails the deploy) needs the forecast step to finish inside the job timeout, so a forecast-step deadline that falls back to last-good is in scope.
- **SRE Q: a build with 0 stations.** Treat it as an engine failure: never publish it as `ok` and never promote it to last-good. This is only the 0% extreme of Q7; the general threshold stays UNDECIDED.
- **Fix scope interpretation.** Where the code contradicts a rule the product already documents or explains to users (README, DECISIONS, the panel's own help text), fixing the code to match is a bug fix and in scope, even though users see the result (e.g. SA-1 day labels, SA-3 Powder threshold, SA-4 wind threshold rounding, SA-2 wind blend using a model the snow blend dropped, SA-7 GFS record text). Where the docs are silent or two sources disagree on intent, it stays UNDECIDED.
- **Spec auditor Q: weighted-percentile definition for the range (S-a).** UNDECIDED. README does not define it and changing it changes every displayed range. Left for the user.
- **Spec auditor Q: SA-14 (lagging station keeps the snapshot's 3-day change).** UNDECIDED. The lag-guard comment and an existing test (`live.test.ts` "keeps snapshot values the live data lacks") encode opposite intents; changing it means changing that test's intent. Left for the user.
- **Hostile data Q (M7): upper limits on Open-Meteo values.** In scope only as a physical-impossibility guard, with generous bounds at or beyond US records so no real storm is ever dropped: hourly precipitation outside [0, 12 in], temperature outside [-80, 130 F], wind outside [0, 250 mph] is treated as missing for that hour. Same idea for NRCS (negative depth/SWE treated as missing). Tighter plausibility limits stay UNDECIDED.
- **Hostile data Q (L5): Open-Meteo response coordinates must match the requested station.** In scope with a loose tolerance (0.5 degrees), since Open-Meteo snaps to its grid; a mismatch is treated as a failed response for that station.

### Orchestrator rulings on reviewer questions (loop 2)

- **Upstream Q: does a shared `?site=` link count as "page load" under P15?** No. Opening a link to a station is the same as a visitor opening that station; its auto-refresh when the published forecast is over 6 h old is designed behavior (one Open-Meteo call per station opened). P15's page-load bound applies to the map without a station open.
- **Budget under cache failure (UGC2-1, UGC2-2).** Ruling Q2 requires < 10,000/day even when the cache misbehaves. Since the ledger lives in the cache, a run that cannot prove today's ledger must stay cheap enough that any realistic number of such runs fits: a restored ledger from an earlier UTC day counts as unknown, not zero, and a run with an unknown ledger should not refetch the full history. Degrading to prior weights or yesterday's history is acceptable for those runs.
- **SA2-1 (temperature blend uses models "not used" that day).** In scope: README step 5 states a model that doesn't cover a day "gets no weight that day", and the panel labels it "not used"; the daily high/low feed the ski call, so they must use the same per-day weights as the snow blend (the engine fixer's loop-1 note left this open; this ruling closes it).
- **Rounding of displayed values vs thresholds (wind 15 mph, Powder 4").** Thresholds stay on unrounded values (loop-1 fix). Docs must say so for both. Whether the display should round differently is UNDECIDED (user).
- **SA2-10 DECISIONS #1 "up to 3 hours old".** Doc correction is in scope (the README already says the snapshot can be many hours old because GitHub runs cron late). Q5 (a new warning threshold) stays UNDECIDED.

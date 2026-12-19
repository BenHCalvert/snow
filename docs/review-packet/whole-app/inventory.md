# Entry point inventory: Snow Within Reach (whole app)

- Pinned SHA: `46ea64769de440d5acfa8d96f2eb5a0cffb4925b` (read-only; nothing built, nothing run against live services)
- Method: read every file under `web/src`, `pipeline/`, `engine/src`, `engine/tests`, `.github/workflows/deploy.yml`,
  `.claude/skills/snotel-data/`, plus README.md, docs/DECISIONS.md, docs/PRODUCT.md.
- Quoting: `file:line` followed by the quoted text (a verbatim substring of that line).
- IDs used here (U, A, NB, NP, NM, NC, SF, J, E, TB, K) are referenced by `specs.md`.

**Built artifacts:** none exist at this SHA in the checkout. `web/public/` (data JSON, `public/engine/`), `web/dist/`,
`engine/target/` and `.cache/forecast/` are all absent (they are gitignored: `.gitignore:4` "`.cache/`",
`.gitignore:7` "`web/public/engine/`", `web/.gitignore:3` "`public/data/`"). So no real sizes are given below; the only
documented size is the WASM claim in DECISIONS.md:90 "The WASM file is about 335 KB before compression". Sizes of
committed inputs are given where they exist. Phase 5 (perf measurement) must measure the rest.

---

## 1. URL query parameters (U)

All are read once, at module load, from `location.search`: `web/src/App.tsx:10` "`const params = new URLSearchParams(location.search);`".
The URL is rewritten on every state change: `web/src/App.tsx:42-44` "`const p = new URLSearchParams({ from: hubId, hours: String(hours), metric });`" ... "`history.replaceState(null, "", `?${p}`);`".

| ID | Param | Read at | Parsing / validation | Where used | Notes |
|---|---|---|---|---|---|
| U1 | `from` | `App.tsx:21` "`useState(params.get("from") ?? "boise")`" | None at read. Lookup with fallback: `App.tsx:53` "`const hub = hubs.find((h) => h.id === hubId) ?? hubs[0];`" | Hub for drive-time filter; `<select value={hubId}>` (`App.tsx:144`) | Unknown value silently shows the first hub (Boise) but `hubId` keeps the bad value, so the URL keeps `from=<bad>` and the `<select>` value matches no option. Never rendered as text. |
| U2 | `hours` | `App.tsx:22` "`useState(Number(params.get("hours") ?? 4))`" | `Number()` only. **No range check, no NaN check.** UI slider is `min={1} max={8} step={0.5}` (`App.tsx:150`) but URL values bypass it. | Range filter `hub.drive[s.t] <= hours` (`App.tsx:55`, `:98`); label "`{hours} hr`" (`App.tsx:149`, `:170`) | `hours=abc` gives `NaN`: zero sites, label "NaN hr", Refresh disabled (`busy` is true when `inRange.length === 0`, `App.tsx:112`). `hours=` (empty) gives 0. `hours=99` shows every station in the hub table (max 8 h by construction). |
| U3 | `metric` | `App.tsx:23` "`isMetric(params.get("metric")) ? (params.get("metric") as MetricKey) : "depth"`" | Allowlist: `App.tsx:11` "`Object.prototype.hasOwnProperty.call(METRICS, m)`". Valid keys: `depth`, `dDepth24`, `dDepth3`, `fcst3`, `pctMed` (`web/src/types.ts:39` "`export type MetricKey = "depth" \| "dDepth24" \| "dDepth3" \| "pctMed" \| "fcst3";`") | Ranking, colors, labels | Unknown value falls back to `depth` and is overwritten in the URL. |
| U4 | `site` | `App.tsx:24` "`useState<string \| null>(params.get("site"))`" | None. Only used as a lookup key: `App.tsx:102` "`const sel = reachable.find((s) => s.t === selected) ?? null;`" | Selected marker (`SnowMap.tsx:111` "`sel: s.t === selected`"), detail view | Fetch paths and links are built from the matched station's `t` (snapshot data), not from the raw param. A `site` outside the current range shows no detail but stays in the URL. Changing hub clears it (`App.tsx:144` "`setSelected(null)`"). |

No other `location`, `hash`, `postMessage` or storage reads exist (`grep` for `location.`/`history.`/`localStorage` finds only `App.tsx:10` and `App.tsx:44`).

---

## 2. UI actions (A) and the network calls each makes

| ID | Action | Code | Network calls it triggers |
|---|---|---|---|
| A1 | Page load | `App.tsx:32-39`, `App.tsx:78-81` | SF1-SF3 (`stations.json`, `hubs.json`, `meta.json`, in parallel), SF4 (`forecast.json`, optional), then after a 400 ms debounce NB1 (NRCS hourly) for every in-range station; MapLibre style and tiles (NB4, NB5). Also loads JS/CSS bundle (SF8). |
| A2 | Change hub (`<select>`) | `App.tsx:144` "`onChange={(e) => { setHubId(e.target.value); setSelected(null); }}`" | NB1 for stations newly in range only (`App.tsx:79` "`inRange.filter((t) => !requested.current.has(t))`"), debounced 400 ms. Map re-frames (`SnowMap.tsx:125-132`), which fetches more tiles. |
| A3 | Change max drive (slider) | `App.tsx:150` "`onChange={(e) => setHours(Number(e.target.value))}`" | Same as A2: NB1 for newly in-range stations, debounced (`App.tsx:77` "`Debounced so dragging the slider sends one request, not one per step.`"). |
| A4 | Change metric (radio buttons) | `App.tsx:153-157` | None (client-side re-rank). |
| A5 | Select a site (list button or map marker) | `App.tsx:175` "`onClick={() => setSelected(s.t)}`"; `SnowMap.tsx:87-90` "`m.on("click", "sites", (e) => {`" | SF5 (`series/<id>_<st>.json`). If the site is in the forecast index: SF6 (`forecast/<id>_<st>.json`) and, once per page session, SF7 (WASM engine, NB3-lazy). If the detail's `built` is over 6 h old: one NB2 (Open-Meteo) auto-refresh, `ForecastPanel.tsx:107` "`Date.now() - detail.built * 1000 > AUTO_REFRESH_MS`" with `ForecastPanel.tsx:30` "`const AUTO_REFRESH_MS = 6 * 3600_000;`". |
| A6 | Close site detail | `SiteDetail.tsx:54` "`onClick={onClose}`" | None. |
| A7 | Refresh / Retry (header button) | `App.tsx:128-132` "`if (busy) return;`" / "`loadLive(inRange);`" / "`setRefreshTick((n) => n + 1);`" | NB1 for **all** in-range stations (not just new ones). If a forecast-covered site is open: NB2 (one Open-Meteo call for that station) then WASM re-blend (`ForecastPanel.tsx:96-103`). Ignored while `busy` (`App.tsx:112` "`const busy = pending > 0 \|\| inRange.length === 0;`"). Label switches to "Retry" on failure (`App.tsx:134`). |
| A8 | Model chip toggle (leave a model out) | `ForecastPanel.tsx:154-155` "`setOff((o) => (o.includes(id) ? o.filter((x) => x !== id) : enabled.length > 1 ? [...o, id] : o));`" | None. Re-blends locally in WASM (`ForecastPanel.tsx:115-117`). Disabled when the engine failed: `ForecastPanel.tsx:301` "`disabled={engine === null}`". Cannot turn off the last enabled model. |
| A9 | "Use all models" | `ForecastPanel.tsx:316` "`onClick={() => setOff([])}`" | None. |
| A10 | Map pan/zoom, map controls | `SnowMap.tsx:39-40` (Attribution, Navigation controls) | NB4/NB5 tile fetches by MapLibre. |
| A11 | Chart hover/tap tooltips | `ForecastPanel.tsx:269`, `:284`; `SiteDetail.tsx:88` | None. |
| A12 | "How this forecast works" `<details>` | `ForecastPanel.tsx:361` | None. |
| A13 | External links (new tab, `rel="noreferrer"`) | avalanche.org (`ForecastPanel.tsx:128`, `:254`), open-meteo.com and CC BY (`App.tsx:194-195`, `ForecastPanel.tsx:382-383`), NRCS station page (`SiteDetail.tsx:98` "`href={`https://wcc.sc.egov.usda.gov/nwcc/site?sitenum=${site.t.split(":")[0]}`}`") | Navigation only. The NRCS link is built from snapshot data (triplet), not URL params. |
| A14 | Clock tick (not user) | `App.tsx:49` "`setInterval(() => setNow(Date.now()), 30_000)`"; `ForecastPanel.tsx:72` | None. Re-computes "X ago" labels and the forecast ranking hour (`App.tsx:85`). |

---

## 3. Outbound network calls

### 3a. Browser (NB)

| ID | Host / endpoint | When | Timeout | Retry | Concurrency / batching | Caching | On failure |
|---|---|---|---|---|---|---|---|
| NB1 | `https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data` (`live.ts:5` "`const API = "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data";`"), params `elements: "SNWD,WTEQ", duration: "HOURLY"` (`live.ts:120`), window today-4 d 00:00 to today+1 d 23:00 (`live.ts:112-113`) | A1, A2, A3 (new stations only), A7 (all in range) | 20 s per request: `live.ts:8` "`const TIMEOUT_MS = 20_000;`", `live.ts:122` "`signal: AbortSignal.timeout(TIMEOUT_MS)`" | None automatic. Failed triplets are removed from `requested` so the next range change or Retry refetches (`App.tsx:64` "`bad.forEach((t) => requested.current.delete(t)); // let a later range change or Retry try again`") | 40 stations per request (`live.ts:6` "`const BATCH = 40;`"), 4 in parallel (`live.ts:7` "`const PARALLEL = 4;`"), worker-queue (`live.ts:129-132`). Up to 345 stations in range (SLC at 8 h, from `pipeline/data/drive_times.json`) = 9 requests | In-memory only for the page session (`requested` set, `live` state). No HTTP cache control set. | Batch failure: its triplets listed in `failed`; header shows "Couldn't reach NRCS. Showing ..." (all failed) or "Live readings for X of Y sites" (partial), with Retry (`live.ts:167-176`). Snapshot values stay. **Malformed body** (e.g. array element `null`, element without `stationElement`, numeric value without `date`): the parse at `live.ts:135-138` runs outside the `try`, so `fetchLive` rejects despite `live.ts:110` "`Never rejects`"; `App.tsx:63` has no try/finally, so `pending` is never decremented and the header stays "Getting live readings…" with Refresh disabled until reload. |
| NB2 | `https://api.open-meteo.com/v1/forecast` (`forecast.ts:119` "`export const FORECAST_API = "https://api.open-meteo.com/v1/forecast";`"), 1 location, 5 hourly vars x 8 models, `past_days: "1"`, `forecast_days: "8"` (`forecast.ts:122-136`) | A7 with a covered site open; A5 auto-refresh when published forecast > 6 h old (once per site per panel mount, `ForecastPanel.tsx:105-111`) | 20 s: `forecast.ts:140` "`timeoutMs = 20_000`" | None | 1 request per action. Open-Meteo weight about 4 calls (40 variables / 10; 9 days < 14), counted against the user's IP, not the Action's | None | Rejects with Open-Meteo's `reason` or `HTTP <status>` (`forecast.ts:142-151`); panel shows "Couldn't get the latest run (<reason>). Showing the forecast from ..." and keeps the published blend (`ForecastPanel.tsx:187-189`). |
| NB3 | Same-origin `./engine/snow_engine.js` + `./engine/snow_engine_bg.wasm` (`engine.ts:37-39`) | First time a forecast-covered site opens (`ForecastPanel.tsx:67-69` "`if (covered) loadEngine().then(setEngine);`") or first Refresh | None | None: the promise is memoized including the failure (`engine.ts:35` "`loading ??= (async () => {`", `engine.ts:41-43` returns `null`), so a transient failure disables toggles for the rest of the session | 1 | Browser HTTP cache (GitHub Pages defaults; not hashed, served from `public/`) | `console.warn("Forecast engine unavailable; using the published forecast."`; chips disabled with title "The in-browser engine didn't load..." (`ForecastPanel.tsx:302`); Refresh shows "the in-browser engine didn't load" (`ForecastPanel.tsx:81`). |
| NB4 | `https://tiles.openfreemap.org/styles/positron` (`SnowMap.tsx:8`), plus the vector tiles, glyphs and sprites the style references | Map init (`SnowMap.tsx:32` "`new maplibregl.Map({ container: el.current!, style: STYLE,`") and pan/zoom | MapLibre defaults | MapLibre defaults | MapLibre-managed | MapLibre/browser cache | No `error` handler registered. Only the WebGL-construct failure is handled (`SnowMap.tsx:33-38`). If the style fails, `load` never fires, so the `sites` layer and markers are never added (`SnowMap.tsx:41-95`, `:121` "`else m.once("data-ready", update);`"); list still works. |
| NB5 | `https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png` (`SnowMap.tsx:10`) | After style `load` (`SnowMap.tsx:43-50`), per visible tile | MapLibre defaults | MapLibre defaults | MapLibre-managed | Browser cache | Unhandled; hillshade missing only. |
| NB6 | Same-origin static JSON: SF1-SF6 | See SF table | **None** (plain `fetch`, no `AbortSignal`): `App.tsx:33`, `SiteDetail.tsx:29`, `ForecastPanel.tsx:60` | None | SF1-SF3 in parallel | Browser cache, GitHub Pages headers | See SF table. |

No analytics, fonts, or other third-party scripts: `web/index.html` loads only `/src/main.tsx` (`web/index.html:12`). Consistent with PRODUCT.md:69 "Analytics are not wired in yet."

### 3b. Scheduled pipeline (NP)

Shared NRCS client: `pipeline/snotel_api.py:14-23` `get_json(url, timeout=120, tries=4)`, sleeping `3 * (i + 1)` s between tries (3, 6, 9 s), User-Agent `snow-within-reach/0.1` (`snotel_api.py:9`). Worst case per call: 4 x 120 s + 18 s = 498 s.

Shared Open-Meteo client: `pipeline/openmeteo.py:97-119` `get(url, query, budget, tries=4, backoff=5.0, timeout=120, ...)`; backoff `backoff * 3 ** i` (5, 15, 45 s); HTTP 429 sleeps an extra 60 s (`openmeteo.py:113-114`); 400/404 or a "daily" reason is not retried (`openmeteo.py:111` "`if "daily" in reason.lower() or e.code in (400, 404):`"); a "daily" error stops all later batches (`openmeteo.py:137-140`). Client-side rate budget 500 weighted calls per rolling minute (`build_forecast.py:172` "`budget = openmeteo.Budget(per_minute=500)`"). Weight formula `openmeteo.py:28` "`return locations * max(1.0, variables / 10) * max(1.0, days / 14)`". Worst case per batch: 4 x 120 s + 65 s backoff + 3 x 60 s (429) = 725 s. Batches run sequentially.

| ID | Host / endpoint | When | Calls per run | Timeout / retry | Concurrency | Caching | On failure |
|---|---|---|---|---|---|---|---|
| NP1 | NRCS `.../awdbRestApi/services/v1/stations?stationTriplets=*:<ST>:SNTL&activeOnly=true` (`snotel_api.py:26-31`) | `build_data.py:31` "`sts = [s for st in states for s in stations(st)]`" | 12 (one per state in `WESTERN_STATES`, `snotel_api.py:11`) | 120 s, 4 tries | Sequential | None | Exception propagates: `build_data.py` has no try, so the "Fetch SNOTEL data" step fails and the job stops (no deploy; last Pages deploy stays live). An empty list for a state is accepted silently. |
| NP2 | NRCS `.../v1/data` DAILY `WTEQ,SNWD,TMAX,TMIN` with `centralTendencyType=MEDIAN`, from Oct 1 of last water year to today (`build_data.py:30`, `:37-38`) | `build_data.py:36-39` | ~34 (about 840 stations / `BATCH = 25`, `build_data.py:24`) | 120 s, 4 tries | `ThreadPoolExecutor(4)` | None | Any batch exception propagates out of `ex.map` and fails the step. A station missing from a successful response gets all-null values and `stale: true` (`build_data.py:47` "`d = raw.get(t, {})`"; `metrics.py:42` "`return asof is None or`"). |
| NP3 | Open-Meteo Forecast `https://api.open-meteo.com/v1/forecast` (`openmeteo.py:14`), 5 hourly vars x 8 models, `past_days=1`, `forecast_days=8` (`openmeteo.py:65-70`) | `build_forecast.py:175-177` | 5 requests of 20 locations (`FORECAST_BATCH = 20`, `build_forecast.py:39`) for ~87 stations; weight ~4 per station = ~348 calls | See shared client | Sequential | None | All failed: `fallback()` (last good <= 24 h, else unavailable), `build_forecast.py:179-180`. Some failed: those stations go to the engine as `{"error": True, ...}` and end up in `index.failed` (`build_forecast.py:208`; `publish.rs:244-246`); status stays `ok`. |
| NP4 | Open-Meteo Previous Runs `https://previous-runs-api.open-meteo.com/v1/forecast` (`openmeteo.py:15`), `precipitation_previous_day1..5` + `temperature_2m_previous_day1` x 8 models, 62 days (`openmeteo.py:73-77`, `build_forecast.py:68-71`) | Only for stations missing from today's history cache (`build_forecast.py:183-191`): normally the first run of each UTC day | ~18 requests of 5 locations (`HISTORY_BATCH = 5`, `build_forecast.py:40`); weight 48/10 x 62/14 = ~21.3 per station = ~1,850 calls | See shared client | Sequential | `.cache/forecast/history-<UTC day>.json.gz` (`build_forecast.py:74-95`), persisted by `actions/cache` | Failed stations reuse the latest cache file (`build_forecast.py:195-198`); otherwise the engine uses regional/prior weights. See "Noticed in passing" N4: when any history batch succeeds, yesterday's file is deleted before the fallback reads it. |
| NP5 | NRCS `.../v1/data` DAILY `PREC,TMAX,TMIN`, last 62 days (`build_forecast.py:203-204`, `:98-111`) | Every run | ~4 (87 / 25) | 120 s, 4 tries | Sequential | None | Per-batch `except Exception` logs and skips (`build_forecast.py:105-107`); those stations are graded with no observations. |
| NP6 | Local subprocess `snow-engine models` (`build_forecast.py:63-65`) and `snow-engine build` (`build_forecast.py:217-218`) | Every run | 2 | `timeout=60` and `timeout=600` | n/a | n/a | `models` failing writes `unavailable` directly, without trying last-good (`build_forecast.py:162-166`). `build` non-zero exit falls back (`build_forecast.py:221-222`). `build` exceeding 600 s raises `subprocess.TimeoutExpired`, which is **not caught**, so the step and the deploy fail. |

**Open-Meteo call arithmetic (per day, Action IP), from the code:** forecast ~348 x 8 scheduled runs = ~2,784; history ~1,850 once per UTC day; total ~4,630 per day before retries, push-triggered runs (`deploy.yml:4-5`), and `workflow_dispatch` runs. If the history cache is not saved (job failed after the forecast step, or eviction), every run refetches history: 8 x (348 + 1,850) = ~17,600, over the 10,000/day free tier. Docs state "~2,800 a day for Idaho" (DECISIONS.md:146) and "About 3,000 calls a day" (DECISIONS.md:113); see specs.md Open questions.

### 3c. Manual / local tools (NM)

| ID | Tool | Host | Throttling | Notes |
|---|---|---|---|---|
| NM1 | `pipeline/build_drive_times.py` (by hand, not scheduled: `build_drive_times.py:3` "`Roads don't change often, so this runs by hand (not on the schedule) and the result is committed:`") | NRCS stations (NP1 x 12) + OSRM demo `https://router.project-osrm.org/table/v1/driving` (`snotel_api.py:8`) | 90 destinations per call, `time.sleep(1.5)` between (`snotel_api.py:52-57`); 120 s, 4 tries | Any failure raises before the single write at the end (`build_drive_times.py:52`), so the committed file is untouched. |
| NM2 | `.claude/skills/snotel-data/scripts/snotel.py` (`find`, `data`, `near`) | NRCS stations/data; OSRM table (`snotel.py:16-17`) | NRCS 50 stations per request; OSRM 90 per call, `time.sleep(1)` (`snotel.py:75`); 60 s, 3 tries (`snotel.py:21`) | `find` fetches every western station (`stations(a.state or "*")`). `dist/snotel-data.skill` is a zip whose 4 files are byte-identical to `.claude/skills/snotel-data/` (checked with `diff`). |
| NM3 | `engine/tests` | None (fixtures in `engine/tests/common/mod.rs`) | n/a | `SNOW_WRITE_FIXTURES=1` writes web fixtures (see W items in specs). |

### 3d. CI supply chain (NC)

Every Action run downloads: GitHub Actions (section 6), Python 3.12, Node 22 + npm packages (`npm ci`, lockfile `web/package-lock.json`), the stable Rust toolchain with `wasm32-unknown-unknown`, crates (`cargo ... --locked`), and the `wasm-bindgen` CLI binary via `taiki-e/install-action`.

---

## 4. Static files the site loads (SF)

Paths are relative to the Pages root (`vite.config.ts:5` "`base: "./"`").

| ID | File | Producer | Loaded when | Size | Failure handling |
|---|---|---|---|---|---|
| SF1 | `data/stations.json` | `build_data.py:77` | A1 | Not built. ~840 records x 17 fields (estimate only) | Any of SF1-SF3 failing: full-page "Couldn't load snow data. Try refreshing in a minute." (`App.tsx:36`, `App.tsx:114`) |
| SF2 | `data/hubs.json` (hubs + drive-time tables) | `build_data.py:78-82` from `pipeline/hubs.json` + `pipeline/data/drive_times.json` | A1 | Input `pipeline/data/drive_times.json` is 65,771 bytes (18 hubs, 67 to 345 stations each); output is roughly that plus hub metadata | as SF1 |
| SF3 | `data/meta.json` | `build_data.py:83-85` | A1 | Tiny | as SF1 |
| SF4 | `data/forecast.json` (index: status, models, skill, per-site hourly blend `s`) | engine `main.rs:39`, or `build_forecast.py:115` (unavailable), or `:133` (stale) | A1 | Not built | Optional: `App.tsx:38` "`get("forecast.json").then(setForecast).catch(() => setForecast(null));`" |
| SF5 | `data/series/<id>_<st>.json` | `build_data.py:74-75` | A5 | Not built; ~2 x 365 x 3 numbers | "Couldn't load the season history for this site." (`SiteDetail.tsx:79`) |
| SF6 | `data/forecast/<id>_<st>.json` (detail: hourly inputs, params, blend, board) | engine `main.rs:35-38` | A5 (covered sites) | Not built. Committed fixture `web/src/test/fixtures/490_ID.json` is a sample of the shape | "Couldn't load the forecast for this site." (`ForecastPanel.tsx:192`) |
| SF7 | `engine/snow_engine.js`, `engine/snow_engine_bg.wasm` | `engine/build-wasm.sh:7-9` | A5 (covered), once per session | Not built. Documented ~335 KB raw (DECISIONS.md:90) | Published forecast, see NB3 |
| SF8 | `index.html`, Vite JS/CSS bundle (React 18.3.1, maplibre-gl 4.7.1, recharts 2.13.3 per `web/package.json:14-17`) | `npm run build` | A1 | Not built. No code splitting: Recharts is imported statically by `SiteDetail.tsx` and `ForecastPanel.tsx`, so it ships in the initial bundle; the only dynamic `import()` is the engine (`engine.ts:38`) | n/a |
| SF9 | Basemap style, tiles, glyphs, sprites; terrain PNG tiles | Third-party (NB4, NB5) | A1, A10 | n/a | See NB4/NB5 |

Cache behavior: no cache-busting on `data/*` or `engine/*` (stable names); GitHub Pages default headers apply. A deploy can therefore mix an old `forecast.json` with new detail files (or old `snow_engine.js` with a new `.wasm`) within the cache lifetime. ASSUMED: GitHub Pages serves `Cache-Control: max-age=600`; Phase 5 should confirm.

---

## 5. Scheduled job (J): `.github/workflows/deploy.yml`

Triggers: `deploy.yml:4-5` push to `main`; `deploy.yml:7` "`- cron: "17 */3 * * *" # every 3 hours; SNOTEL reports hourly, daily values settle overnight`"; `deploy.yml:8` `workflow_dispatch`.

Permissions (workflow-level, so they apply to **both** jobs, including `build`, which runs third-party actions, `npm ci`, and processes upstream data): `deploy.yml:10-13` "`contents: read`", "`pages: write`", "`id-token: write`".

Concurrency: `deploy.yml:15-17` group `pages`, "`cancel-in-progress: false`".

Secrets: none referenced (no `secrets.` in the file). Only the implicit `GITHUB_TOKEN` and the Pages OIDC token.

| ID | Step | Line | Third-party action and pin | Notes |
|---|---|---|---|---|
| J1 | build job | `deploy.yml:20-22` "`timeout-minutes: 45`" | | Deploy job (`deploy.yml:93-101`) has no `timeout-minutes` (GitHub default 360). |
| J2 | Checkout | `deploy.yml:24` | `actions/checkout@v4` (major tag, not SHA) | |
| J3 | Python | `deploy.yml:26-28` | `actions/setup-python@v5` (tag) | `python-version: "3.12"` |
| J4 | Node + npm cache | `deploy.yml:30-34` | `actions/setup-node@v4` (tag) | `cache: npm`, keyed on `web/package-lock.json` |
| J5 | Rust | `deploy.yml:36-38` | `dtolnay/rust-toolchain@stable` (**branch ref**, mutable) | Toolchain is "stable" at run time, unpinned |
| J6 | Rust build cache | `deploy.yml:40-42` | `Swatinem/rust-cache@v2` (tag) | |
| J7 | Read wasm-bindgen version | `deploy.yml:45-47` | | grep/sed of `engine/Cargo.lock` |
| J8 | Install wasm-bindgen CLI | `deploy.yml:49-51` | `taiki-e/install-action@v2` (tag) | Downloads a prebuilt binary |
| J9 | Engine tests | `deploy.yml:53-55` "`run: cargo test --locked`" | | 74 `#[test]` functions in `engine/` |
| J10 | Build engine native + WASM | `deploy.yml:57-60` | | `sh engine/build-wasm.sh` writes `web/public/engine/` |
| J11 | Pipeline tests | `deploy.yml:62-63` "`run: python -m unittest discover -s pipeline/tests -v`" | | 31 `def test` in `pipeline/tests` |
| J12 | Front-end tests | `deploy.yml:65-69` "`npm ci`" / "`npm test`" | | 49 `it(`/`test(` in `web/src/*.test.ts`; `engine.node.test.ts` runs only if J10 produced the WASM (`describe.skipIf(!built)`) |
| J13 | Fetch SNOTEL data | `deploy.yml:71-72` "`run: python pipeline/build_data.py`" | | NP1, NP2. No `continue-on-error`: an NRCS failure fails the job |
| J14 | Forecast cache restore/save | `deploy.yml:76-80` "`key: forecast-${{ github.run_id }}`" / "`restore-keys: forecast-`" | `actions/cache@v4` (tag) | New cache entry every run (unique key); restores the most recent `forecast-*`. Saved in the post-step only if the job succeeds. Holds `history-<day>.json.gz` and `last-good/` |
| J15 | Build forecast | `deploy.yml:82-83` "`- name: Build forecast (never fails the deploy)`" | | NP3-NP6. `main()` never exits non-zero on its own (`build_forecast.py:235-236` prints `::warning::`), but uncaught exceptions still fail the step (see NP6, specs F-table) |
| J16 | Build site | `deploy.yml:85-87` "`run: npm run build`" | | `tsc -b && vite build` (`web/package.json:8`) copies `public/` into `dist/` |
| J17 | Upload Pages artifact | `deploy.yml:89-91` | `actions/upload-pages-artifact@v3` (tag) | `path: web/dist` |
| J18 | Deploy | `deploy.yml:100-101` | `actions/deploy-pages@v4` (tag) | `environment: github-pages` |

No data sanity gate exists between J13/J15 and J17 (for example a minimum station count, or a check that `forecast.json` parses).

---

## 6. Engine CLI commands and WASM exports (E)

CLI (`engine/src/main.rs:3-6`):

| ID | Command | Input | Output | Errors |
|---|---|---|---|---|
| E1 | `snow-engine models` | none | stdout: pretty JSON array of `{id, label, about}` for the 8 models (`main.rs:23-26`; `model.rs:20-49`; `prior` is `#[serde(skip)]`, `model.rs:14`) | n/a |
| E2 | `snow-engine build --input IN.json --out DIR` | `BuildInput` JSON (`publish.rs:47-57`: `built`, `window_days` default 60, `bias_correct` default false, `stations[]` with `t`, `name`, `offset_h`, raw Open-Meteo `forecast`/`history`, NRCS `obs`, `recent`) | Writes `DIR/forecast/<id>_<st>.json` for each built station first (`main.rs:33-38`), then `DIR/forecast.json` (`main.rs:39-40`); summary and per-station failures/warnings on stderr | Exit 1 with message on bad args, unreadable/invalid input, or `bad built time` (`publish.rs:231`). Per-station problems go to `index.failed`/`index.warnings`, never fatal (`publish.rs:226`). A Rust panic (e.g. allocation failure) aborts the whole build |
| E3 | (no subcommand / unknown) | | stderr usage `main.rs:15` | Exit 1 |

File names come from the station triplet: `publish.rs:335-338` "`format!("{}_{}.json", parts.next().unwrap_or(""), parts.next().unwrap_or(""))`" (no character validation).

WASM (`engine/src/wasm.rs`, built with `--features wasm`, `wasm-bindgen --target web`):

| ID | Export | Signature | Input | Output |
|---|---|---|---|---|
| E4 | `version` | `wasm.rs:16` "`pub fn version() -> String {`" | none | crate version (`0.1.0`, `Cargo.toml:3`) |
| E5 | `fromOpenMeteo` | `wasm.rs:22` "`pub fn from_open_meteo(raw: &str, offset_s: f64) -> Result<String, JsValue> {`" | Raw Open-Meteo response text (from NB2), station standard-time offset in seconds | `Hourly` JSON string; throws the parse error string (e.g. "Open-Meteo error: <reason>", "no hourly block") |
| E6 | `blend` | `wasm.rs:30` "`pub fn blend(hourly: &str, params: &str, ctx: &str, now_ms: f64, disabled: &str) -> Result<String, JsValue> {`" | `Hourly`, `Params`, `Context` JSON (from SF6 or E5), now in ms, comma-separated disabled model ids | `Blend` JSON string; throws on JSON errors |

JS wrapper: `web/src/engine.ts:22-29` (`wrap`) JSON-stringifies inputs and `JSON.parse`s outputs with type casts only (no runtime validation).

---

## 7. Trust boundaries (TB)

Where external data enters:

| ID | Source | Enters at | Validation present |
|---|---|---|---|
| TB1 | URL params | `App.tsx:10-24` | `metric` allowlisted; `from` lookup with fallback; `hours` none; `site` lookup only (section 1) |
| TB2 | NRCS station metadata (pipeline) | `snotel_api.py:31`, `build_data.py:31` | None. `name`, `stateCode`, `latitude`, `longitude`, `elevation`, `stationTriplet` copied as-is (`build_data.py:58-59`) |
| TB3 | NRCS daily values (pipeline) | `snotel_api.py:41-45` | Null handling only; no range checks. `pct_of_median` rejects median <= 0 (`metrics.py:36`). Gauge jumps > 6" dropped in the engine (`obs.rs:10` "`pub const MAX_DAILY_PRECIP: f64 = 6.0;`") |
| TB4 | NRCS hourly values (browser) | `live.ts:124` "`raw.push(...((await r.json()) as ApiStation[]));`" | `typeof p.value === "number"` filter (`live.ts:55`), 3-hour median smoothing (`live.ts:40-43`), 6-hour lag guard (`live.ts:62`), snapshot-newer guard (`live.ts:82`). No shape validation (see NB1), no plausibility bounds |
| TB5 | Open-Meteo responses (pipeline and browser) | `openmeteo.py:106`; `forecast.ts:142`; engine `hourly.rs:121-155` | Location count check (`openmeteo.py:129-130`); `error` flag (`hourly.rs:122`); finite numbers only (`hourly.rs:145`); known model ids only (`hourly.rs:138`); negative precip clamped (`slr.rs:47`); negative wind dropped (`daily.rs:159`). **Not bounded:** the hourly array length is derived from the first and last `time` values, `hourly.rs:135` "`let n = ((times.last().unwrap() - t0) / HOUR + 1) as usize;`", so out-of-order or far-apart times make a huge (or wrapped negative) allocation |
| TB6 | Open-Meteo error `reason` text | `openmeteo.py:92`, `forecast.ts:146` | Rendered as React text (escaped); not length-limited |
| TB7 | Actions cache contents | `build_forecast.py:74-95`, `:121-137` | Decompression/JSON errors caught (`:80-82`, `:127-128`); last-good age <= 24 h (`:129`); contents otherwise trusted and republished |
| TB8 | OpenFreeMap style JSON (incl. attribution HTML) | `SnowMap.tsx:32` | MapLibre renders source attribution strings as HTML in `AttributionControl` (`SnowMap.tsx:39`). The repo's own attribution string is a constant (`SnowMap.tsx:49`) |
| TB9 | OSRM (manual) | `snotel_api.py:55-56` | None; output committed by hand |
| TB10 | CI third-party actions, toolchains, npm, crates | `deploy.yml` | Lockfiles (`npm ci`, `cargo --locked`); actions pinned by tag/branch, not SHA |

Where it gets rendered or turned into paths/URLs:

| ID | Sink | Code | Escaping |
|---|---|---|---|
| R1 | Station name, state, elevation, numbers in list and detail | `App.tsx:178`, `SiteDetail.tsx:49-51` | React text nodes (escaped). No `innerHTML`/`dangerouslySetInnerHTML` anywhere in `web/src` (grep: zero hits) |
| R2 | MapLibre markers | `SnowMap.tsx:107-113` (GeoJSON properties `t`, `color`, `stale`, `sel` only) | No MapLibre `Popup` or HTML markers are used (grep: zero hits) |
| R3 | Open-Meteo error reason in status line | `ForecastPanel.tsx:188` | React text (escaped) |
| R4 | Model labels/`about` (from SF4, engine constants) | `ForecastPanel.tsx:302`, `:305`, `:336` | React text/attributes |
| R5 | NRCS station page link | `SiteDetail.tsx:98` | Fixed `https://` host; triplet id interpolated into the query string without `encodeURIComponent`; cannot change scheme or host |
| R6 | Fetch paths built from triplets (browser) | `SiteDetail.tsx:24` "`const file = `${site.t.split(":")[0]}_${site.t.split(":")[1]}.json`;`", `ForecastPanel.tsx:37` | Same-origin relative paths; triplet comes from snapshot data |
| R7 | File paths built from triplets (pipeline) | `build_data.py:74` "`(out_dir / "series" / f"{t.split(':')[0]}_{t.split(':')[1]}.json").write_text(`"; engine `publish.rs:335-338` | None. A triplet containing `/` or `..` would write outside `series/` or `forecast/` |
| R8 | Open-Meteo request URL from station data | `forecast.ts:122-136` (`URLSearchParams`), `openmeteo.py:99` (`urlencode`) | Encoded |
| R9 | NRCS request URL from triplets | `live.ts:120` (`URLSearchParams`), `snotel_api.py:41` (`urlencode`) | Encoded |
| R10 | CSV output of `snotel.py` (station names) | `snotel.py:79-86` | No formula-injection guard (CSV opened in a spreadsheet) |

---

## 8. Kill switches and fallbacks (K)

No feature flags or remote kill switches exist. What does exist:

| ID | Fallback / switch | Code | Behavior |
|---|---|---|---|
| K1 | Forecast optional on the page | `App.tsx:37-38` "`// The forecast is optional: if it's missing, the map works as before.`" | Missing/invalid `forecast.json` hides forecast; metric help adds "The forecast isn't available right now; check back after the next update." (`App.tsx:161`) |
| K2 | `usable()` gate | `forecast.ts:96-97` "`i != null && (i.status === "ok" \|\| i.status === "stale") && i.sites != null;`" | `unavailable` index disables the ranking and panel |
| K3 | Published-forecast fallback in browser | `ForecastPanel.tsx:115-122` "`console.warn("Re-blend failed; showing the published forecast.", e);`"; `engine.ts:41-43`; `ForecastPanel.tsx:89-91` | Engine missing, WASM throw, or Open-Meteo failure shows the published blend |
| K4 | Last-good forecast republish (<= 24 h, marked `stale`) | `build_forecast.py:121-137`, `:41` "`MAX_STALE_HOURS = 24`" | Used when all forecasts fail (`:179-180`) or the engine exits non-zero (`:221-222`). Not used when `snow-engine models` fails (`:162-166`) |
| K5 | Unavailable marker | `build_forecast.py:114-118` | Writes `{"status": "unavailable", ...}`; deploy continues |
| K6 | History cache fallback (yesterday's file) | `build_forecast.py:195-198` | See N4 |
| K7 | Prior / regional weights when no history | `publish.rs:174-178`; `weights.rs:12-15` | Station built with a warning |
| K8 | Previous Pages deploy stays live when the job fails | GitHub Pages behavior (ASSUMED) | Any failing step before J18 |
| K9 | Browser live data fills a late snapshot | `App.tsx:76-81`; `live.ts:80-102` | Snapshot shown if NRCS unreachable |
| K10 | No-WebGL fallback | `SnowMap.tsx:33-38`, `:136` | List and details still work |
| K11 | Scope setting | `build_forecast.py:37` "`FORECAST_STATES = ["ID"]`" | Code change + deploy to change |
| K12 | Bias correction switch (off) | `publish.rs:53-55`; `weights.rs:68` | Input flag, default off |
| K13 | Disable the workflow / `workflow_dispatch` | GitHub UI (ASSUMED) | Stops or forces scheduled refresh; there is no switch to stop browser calls to NRCS (NB1) or Open-Meteo (NB2) without a code deploy |

---

## 9. Counts

| Category | Count |
|---|---|
| URL params (U) | 4 |
| UI actions (A) | 14 (13 user, 1 timer) |
| Browser outbound calls (NB) | 6 (2 third-party data APIs, 2 third-party tile hosts, 2 same-origin groups) |
| Pipeline outbound calls (NP) | 6 (3 NRCS, 2 Open-Meteo, 1 local subprocess pair) |
| Manual tools (NM) | 3 |
| Static files (SF) | 9 groups |
| Workflow steps (J) | 18 (9 third-party actions, 0 SHA-pinned, 1 branch-pinned) |
| Engine entry points (E) | 6 (3 CLI, 3 WASM) |
| Trust boundaries (TB) / sinks (R) | 10 / 10 |
| Fallbacks (K) | 13 (0 feature flags) |
| **Total entry points (U + A + NB + NP + NM + J-triggers 3 + E)** | **42** |

---

## 10. Noticed in passing (for the reviewers; not yet verified by a test)

- **N1** Hubs: 18 in `pipeline/hubs.json` and `drive_times.json`, but README.md:45, README.md:56, DECISIONS.md:14, DECISIONS.md:17 and PRODUCT.md:39 say 15.
- **N2** Browser live fetch can hang the header forever on a malformed NRCS body (NB1 "On failure"): `live.ts:135-138` outside `try`; `App.tsx:63` no try/finally.
- **N3** `build_forecast.py` "never fails the deploy" (`build_forecast.py:14`, `deploy.yml:82`) is not guaranteed: `subprocess.TimeoutExpired` from `build_forecast.py:217-218`, a missing/invalid `stations.json` (`:168`), or any OSError writing the cache/output is uncaught.
- **N4** History fallback is defeated on partial failure: `build_forecast.py:193-194` saves today's file and `save_history_cache` deletes every other day (`:87-89`) before `latest_history_cache` (`:197`) reads, so it reads today's file, not yesterday's.
- **N5** A failed Idaho station is told it is "next on the list": `ForecastPanel.tsx:140-141` "`The multi-model forecast covers Idaho stations for now. ${site.st} is next on the list.`" is shown for any site not in `forecast.sites`, including Idaho stations listed in `forecast.failed`.
- **N6** `save_last_good` runs after any `ok` build (`build_forecast.py:223`), even one where most stations failed, so a mostly-failed build becomes the 24-hour fallback.
- **N7** `snow-engine models` failure writes `unavailable` without trying last-good (`build_forecast.py:162-166`), contrary to `build_forecast.py:14-15` "If Open-Meteo or the engine fails, it republishes the last good forecast".
- **N8** Wind loading on day 0 ignores yesterday's observed snow: `calls.rs:84` "`(p.tmax, rain, 0.0)`" sets `prev_snow` to 0 for today, while DECISIONS.md:139 says "at least 2" of new snow that day or the day before".
- **N9** Workflow-level `pages: write` and `id-token: write` also apply to the `build` job (`deploy.yml:10-13`); actions are tag/branch-pinned.
- **N10** Open-Meteo daily use from code arithmetic (~4,630/day) is above the documented ~2,800-3,000 (section 3b).
- **N11** `hours` URL param is unvalidated (U2).
- **N12** Worst-case retry time per NRCS call is 498 s and per Open-Meteo batch about 725 s, with no overall deadline; a slow upstream can push the build job past `timeout-minutes: 45`, and a timed-out job saves no cache.

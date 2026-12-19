# Decision log

Short records of product and technical decisions: what we chose, what we gave up, and when to revisit.

---

### 1. Static site + scheduled data job, no backend
**Context:** The data changes hourly at most, and every user sees the same data.
**Decision:** A GitHub Action fetches NRCS data every 3 hours and writes JSON files. The site is static (GitHub Pages).
**Trade-offs:** GitHub often runs scheduled jobs late, so the snapshot can be many hours old (the page tops it up with
live readings; see the note below), and per-user queries aren't possible. In exchange, hosting costs $0,
nothing needs to stay up, pages load fast, and the snapshot of all ~840 stations is fetched once every 3 hours, not
once per visitor.
**Note (Dec 2026):** the page now also tops up the snapshot with live hourly readings fetched in the browser (see #9).
Each visit sends NRCS one small request per 40 stations in range, on open, when the range takes in new stations,
and on Refresh (which skips stations fetched in the last minute).
**Revisit when:** we need per-user features (alerts, accounts).

### 2. Drive times from 18 hub cities instead of the user's location
**Context:** Real drive times need a routing engine. The free OSRM demo server is rate-limited and not meant for
production traffic, and paid routing APIs cost money per request.
**Decision:** Precompute drive times from 18 mountain-west hubs to every station within 8 hours, and commit the result.
**Trade-offs:** Users outside a hub are approximated (Eagle uses Boise). This covers most of the population
that skis in the region, at zero ongoing cost.
**Revisit when:** analytics show many users far from hubs, or users request it. Option: precomputed isochrone
grid, or a small paid routing tier.

### 3. Three metrics, not ten
*Superseded: the site now ranks by five metrics (adding new snow in 24 hours and forecast snow); see #9 and #10.*
**Context:** NRCS publishes dozens of elements (SWE, depth, density, precipitation, soil moisture…).
**Decision:** Offer only snow depth, 3-day depth change, and % of median SWE. They map directly to the three jobs to be done.
**Trade-offs:** Power users lose detail. They get a link to the NRCS station page.
**Revisit when:** users repeatedly ask for a specific metric.

### 4. "New snow" = 3-day depth change, labeled honestly
**Context:** Depth sensors jitter ±1–2" and snow settles. True new snow needs hourly data and smoothing.
**Decision:** V1 shows the 3-day depth change and says plainly in the UI that small changes are noise.
**Trade-offs:** It can show a negative value after settling, which is accurate but less satisfying.
**Revisit when:** building V1.1's 24-hour new snow from hourly data.

### 5. Show stale stations faded, don't hide them
**Context:** A few stations stop reporting at any given time.
**Decision:** Fade stations that haven't reported in more than 2 days, and label them "stale" in the list.
**Trade-offs:** Slight visual noise. But hiding them would make users think a site doesn't exist, and silently
showing old data would mislead them.

### 6. Season chart: this season vs. last season vs. median
**Context:** "Is this a good year?" needs a reference. Showing every past year is noisy and heavy to download.
**Decision:** Show three lines. Last season is the comparison people remember. The median is the objective baseline.
**Trade-offs:** No arbitrary year comparison yet (planned for V2, "this date in history").

### 7. Free, keyless map tiles (OpenFreeMap + MapLibre)
**Decision:** MapLibre GL with OpenFreeMap vector tiles. No API key, no billing, no usage caps.
**Trade-offs:** Less polished terrain styling than Mapbox. Shaded relief comes from the free AWS Terrain Tiles (terrarium DEM), drawn as a MapLibre hillshade layer under Positron's labels; markers use dark outlines and multi-hue ramps (viridis, RdYlBu) so they stand out from the gray basemap.

### 8. Avalanche danger: show the official forecast, never compute our own *(planned, Phase 3)*
**Context:** The long-term vision adds "that's safe to ski." Avalanche danger is life-safety information, issued by
trained forecasters for specific zones and dates.
**Decision:** When we add it, display the official avalanche center rating for the station's forecast zone,
link to the full forecast, and show the issue and expiration dates. Our own signals (new snow, wind, warming) appear only
as *context* beside the official rating. They are never combined into a score that looks like a danger rating.
**Trade-offs:** Less "magic" than a single safety score, and coverage is limited to forecast zones and forecast days.
In exchange, we don't put out a misleading safety claim, and we respect the forecasters' work.
**Revisit when:** never for the core principle. The presentation details get revisited after user testing
and conversations with avalanche centers.

### 9. Phase 1 adds hourly data to the pipeline
*Superseded: hourly depth and SWE shipped in the browser instead (`web/src/live.ts`), for the stations in range; the
freeze/thaw flag isn't built yet.*
**Context:** 72-hour new snow and the freeze/thaw flag both need hourly SNOTEL data. V1 fetches daily data only.
**Decision (planned):** Fetch the last 96 hours of hourly SNWD, WTEQ, and TOBS for all stations in the scheduled job,
and compute the metrics in `pipeline/metrics.py` with unit tests (sensor-jitter smoothing, missing hours).
**Trade-offs:** It adds roughly a few minutes to each scheduled run and makes the pipeline more complex. It's still well
within GitHub Actions limits.

### 10. Forecast: a verified multi-model blend from Open-Meteo, not the NWS point forecast
**Context:** The Phase 1 plan was the National Weather Service gridpoint forecast per site. That is one product (the
NWS's own blend), so it can't say how confident it is or which model to trust at a given station. Mountain snow
forecasts differ a lot between models, and the differences are the useful part.
**Decision:** Pull hourly precipitation and temperature from eight models (HRRR, RRFS, NBM, ECMWF IFS, ECMWF AIFS, GFS,
ICON, GEM) through Open-Meteo, which serves them all with one free, keyless API, downscaled to the station's elevation.
Blend them with weights earned by each model's record at that station, and show the spread between models as the range.
**Trade-offs:** More moving parts than one NWS call, and we own the snow-ratio and blending math (so we test it). Open-Meteo
is a free tier with rate limits and a CC BY 4.0 attribution requirement, which the UI and README carry. We lose the NWS's
human forecaster edits. In exchange: model spread is a real confidence signal, every model is graded where it matters,
and the same request works for any station in the West.
**Call budget (as built):** Open-Meteo counts a request with many variables or days as several calls. For Idaho's 87
stations the forecast is about 350 calls a run, 8 runs a day (~2,800), and the verification history about 1,850 calls
once a day (#12), so a normal day is about 4,600 calls, under the free tier's 10,000. The Action's forecast cache keeps
a ledger of the day's calls, and runs stop at 8,000 a day. The cache is saved right after the forecast step, even
when a later step fails.
**When the cache fails:** the ledger lives in the cache, so a cache that comes back empty, or one a failing save left
behind, can't say what today has spent. A ledger from an earlier UTC day is trusted only if it was saved in the last 30
hours (the previous run's, at the day's first run: GitHub drops and delays scheduled runs, which came a median 10 h
and at most 26 h apart from Nov 22 to Dec 19 2026); otherwise today's spend is unknown, not zero. A run with unknown
spend fetches no history that day (it grades with the newest history the cache has, or prior weights), sends only the
forecast (about 350 calls), and may send at most 1,200 calls with every retry: even 8 such runs stay under 10,000. The
ledger it leaves blocks history fetches for the rest of the day and counts the cap as spent, except what the day's
remaining scheduled runs need. A run that the cap would cut short republishes the last good forecast rather than a
partial one. The tests replay the bad days: the cache lost three times, the cache down all day with pushes and manual
runs, and 30 pushes with one lost cache. All stay under 10,000 (the busiest about 9,500).
Known limits: if the cache save fails all day while restore works, every run restores yesterday's ledger, under 30
hours old, takes it for a new day, and fetches the full history, about 17,600 calls that day. A shorter trust window
kept that day cheap but made the first run of nearly every day cold, so history was never refetched and model grading
froze (review finding OR-2); a failing save is rare and shows as a warning on the run. Also, a day that had already
spent the full 8,000 early (about 17 pushes or manual runs before 09:00 UTC) and then lost its cache could pass 10,000,
because the runs after the loss may still send the forecast calls of the day's remaining scheduled runs (at most
8 × ~350). And with no cache all day, every run costs about 350, so more than about 28
runs that day (the 8 scheduled plus 20 pushes or manual runs) would pass it too.
**Time limits:** every request has a hard wall-clock limit. The step sends no new request after 10 minutes, and a daily
or hourly limit from Open-Meteo stops the run's requests at once. The step stops itself at 14 minutes (or when it gets
SIGTERM) and falls back; the workflow runs it under a 15-minute `timeout`, and a step that always runs, `--ensure`,
makes sure forecast.json exists before the site builds. If no forecasts came back, the last good forecast (under a day
old) is republished, or the forecast is marked unavailable. Either way the site still deploys.
**Revisit when:** Open-Meteo's free tier no longer fits (paid API, or self-hosting its open-source server), or users ask
for NWS text forecasts and hazards alongside.

### 11. One Rust engine, run natively in the pipeline and as WebAssembly in the browser
**Context:** The blend runs in two places: the scheduled job (all stations, with verification) and the browser (re-blend
the latest model run on Refresh, and let people turn models off). Two implementations, one in Python and one in
TypeScript, would drift.
**Decision:** Write the forecast math once in Rust (`engine/`). The Action runs it as a CLI; the site loads the same
code compiled to WebAssembly, lazily, only when a forecast panel opens. A test checks that the WASM build reproduces the
native output exactly.
**Trade-offs:** A third toolchain (Rust, wasm-bindgen) in a repo that was Python and TypeScript, and a slower first CI build
(cached after). The WASM file is about 233 KB before compression (about 88 KB gzipped), fetched only when a forecast
panel opens. If it fails to load, the page shows the published forecast. Python stays the fetcher, standard library
only.
**Revisit when:** the browser side needs nothing beyond what the published JSON holds, at which point the WASM build could
go and the engine stays a CLI.

### 12. Stateless, rolling-window verification against SNOTEL
**Context:** Grading models needs their past forecasts and what fell. Storing forecasts daily would mean a
database or committing data to the repo, which breaks decision #1.
**Decision:** Every run recomputes skill from scratch over the last 60 days: past forecasts by lead day come from
Open-Meteo's Previous Runs API, observed precipitation from each station's gauge (`PREC` tomorrow minus `PREC` today).
Only wet days count. The history request is the expensive one (about 21 Open-Meteo calls per station), so it is fetched
once per day and kept in the Action's cache, which is a rate-limit memo, not state: delete it and the runs left that UTC
day, which can't tell what the day has spent, grade with prior weights; the next day's first run fetches the history
again and rebuilds the same result.
**Trade-offs:** We are limited to what the Previous Runs API keeps, and a 60-day window forgets last season. Gauges under-catch
blowing snow, so every model can look wet or dry at a windy site; the blend still ranks models correctly relative to
the gauge. In exchange: no database, no commits, $0, and a bad day of data can't corrupt anything permanently.
**Revisit when:** we want season-over-season skill or per-storm-type weights. That needs a small store of graded results.

### 13. Idaho first
**Context:** About 840 SNOTEL stations in the West. Grading eight models at each one costs Open-Meteo calls, and the free
tier is about 10,000 a day.
**Decision:** Forecast the ~85 Idaho stations first, where I ski and can check the output against what I see. The state
list is one setting (`FORECAST_STATES` in `pipeline/build_forecast.py`).
**Trade-offs:** The "Forecast snow" ranking is blank outside Idaho, and the UI says so. About 4,600 calls a day (see
#10) leaves room to grow, at about 53 calls a day per added station.
**Revisit when:** the forecast holds up through a few Idaho storms. Next: Oregon, Montana, Wyoming, Utah, then the rest,
checking the call budget at each step.

### 14. Blend weights chosen by walk-forward evidence: pooled across stations, sharp, no bias correction
**Context:** The first version weighted models by inverse squared error at each station, shrunk toward hand-set
priors, with a capped bias correction. On 60 days of real Idaho data (87 stations, 3,246 graded station-days) it scored
a typical next-day miss of 0.259", behind the best single model picked in hindsight (ECMWF AIFS, 0.234"). Model errors at
a gauge are highly correlated (the models miss the same storms), so near-equal weights only reproduce the average model.
**Decision:** The engine scores weighting variants side by side, walk-forward, on the same station-days, and publishes
the table (`skill.tuning` in `forecast.json`). The default became: shrink each station toward the regional record
(partial pooling) instead of the hand priors, sharpen the weights (error to the 16th power, so the best model gets about
half the weight), and turn off the bias correction, which raised the error under this metric. Result: 0.245", better than
picking each station's best model so far (0.247").
**Trade-offs:** Picking the regionally best model outright still scores better over this window (0.234"), but that bets
everything on one model from two months of data, loses the range, and fails if that model goes missing. We keep a real
blend and say plainly, in the UI, how it compares. Tuning on the same window we report is a mild form of fitting; the
grid is small and the walk-forward keeps each day out of sample.
**Revisit when:** a full season of history is in hand. Check whether one model keeps winning, whether pooling should be
by region (panhandle vs. central mountains), and whether the target should include total-storm error, not just daily.

### 15. Wind in the forecast, and a "Wind loading" badge that is context only
**Context:** New snow plus strong wind builds drifts on lee slopes, which matters to backcountry skiers. The models
already forecast wind, and Open-Meteo serves it in the same request.
**Decision:** Blend each day's peak sustained wind, peak gust, and prevailing direction with the same weights as the
snow. Flag "Wind loading" when a day has at least 2" of new snow that day or the day before, and a peak sustained
wind of at least 15 mph or gusts of at least 30 mph (10 m model wind). Per decision #8, the badge is weather context:
it sits beside the ski call, the copy says "likely drifting on lee slopes, check your avalanche center," and it
links there. It never combines into anything that looks like a danger rating.
**Trade-offs:** Model wind 10 m above a 3-25 km grid point under-reads ridgetops and misses terrain channeling, so the
thresholds are modest and the UI says so. Wind isn't verified: the SNOTEL station sits in a sheltered clearing, and
most don't measure wind, so there is no fair gauge to grade against. It makes the forecast request cost about 2.5x
the calls of a precipitation-only one (~2,800 a day for Idaho, out of ~4,600 in all; see #10), still inside the free
tier.
**Revisit when:** a ridgetop wind source (RAWS or avalanche-center weather stations) can grade the models, or users
say the badge fires too often or too rarely.

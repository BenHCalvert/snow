# ❄️ Snow Within Reach

**Where's the best snow I can drive to, and how does it compare to normal?**

*Long-term vision: "Where's the best snow, **that's safe to ski**, within X hours of me, and how does it compare to normal?"
(see the [roadmap](docs/PRODUCT.md#roadmap)).*

A map of every SNOTEL snow station in the western US, filtered by how far you're willing to drive and
ranked by snow depth, new snow, percent of normal, or **forecast snow**. A daily snapshot is rebuilt every few hours, and
the page tops it up with live hourly readings from the NRCS when you open it or tap Refresh, so storm totals are current
to the hour.

The forecast blends eight weather models and grades itself: every model's past forecasts are checked against each
station's own precipitation gauge, and the models that have been right lately get more say. It covers Idaho for now.

**Live site:** https://benhcalvert.github.io/snow/ · **Examples:** [4 hours from Boise, ranked by forecast snow](https://benhcalvert.github.io/snow/?from=boise&hours=4&metric=fcst3) ·
[ranked by % of normal](https://benhcalvert.github.io/snow/?from=boise&hours=4&metric=pctMed)

![Map of SNOTEL sites within 4 hours of Boise, ranked by snow depth](docs/img/map.png)

<p align="center">
  <img src="docs/img/detail.png" width="68%" alt="Site detail with season chart: this season vs last season vs median" />
  <img src="docs/img/mobile.png" width="22%" alt="Mobile layout" />
</p>

## Why I built this

I ski in the backcountry around Boise. Every Thursday I'd open the NRCS map, click through station pages, check Google
Maps for drive times, and try to remember whether 20 inches is good for November. The data is all public, but it's built
for hydrologists, not for someone deciding where to drive on Saturday.

This project is a case study in going from a personal pain point to a scoped, shipped product:

| | |
|---|---|
| 📄 [Product brief](docs/PRODUCT.md) | Problem, personas, jobs to be done, V1 scope and cuts, success metrics, roadmap |
| 🧭 [Decision log](docs/DECISIONS.md) | Each key trade-off: what I chose, what I gave up, when to revisit |
| 🎙️ [User research plan](docs/USER_RESEARCH.md) | Assumptions to test and the interview guide |

## How it works

```
NRCS AWDB API ──(every 3 h, GitHub Actions)──▶ pipeline/build_data.py ──▶ static JSON ──▶ React + MapLibre site (GitHub Pages)
NRCS AWDB API ──(hourly values, fetched in the browser on open and on Refresh)──────────────▲
OSRM router ──(one-time)──▶ pipeline/build_drive_times.py ──▶ drive times from 18 hub cities (committed)

Open-Meteo (8 models: forecast + past runs) ─┐
NRCS AWDB (observed precip, temps) ──────────┴─(every 3 h)─▶ pipeline/build_forecast.py ─▶ snow-engine (Rust CLI) ─▶ forecast JSON
Open-Meteo (latest run, on Refresh) ─▶ snow-engine (same Rust code, compiled to WebAssembly, in the browser) ─▶ detail view
```

- **No backend, $0 to run.** A scheduled GitHub Action fetches data for ~840 stations, writes JSON, and deploys.
  GitHub often runs scheduled jobs late, so the snapshot can be many hours old; the browser fills the gap by pulling
  hourly depth and SWE for the stations in range straight from the NRCS API (which allows cross-origin requests).
  That is also where the "New snow (24 hr)" metric comes from.
- **Drive times are precomputed** from 18 mountain-west cities, so the live site never depends on a routing service.
- **Data quality is handled explicitly:** stale stations fade out, sensor noise is explained in the UI, and the metric
  logic is unit-tested (`pipeline/tests`).

### The forecast

`engine/` is a small Rust crate that does all the forecast math, with one tested implementation used in two places:
natively in the scheduled job, and as WebAssembly in the browser.

![Ranked by forecast snow; Galena Summit's 7-day blended forecast with model spread; which models have verified best there](docs/img/forecast.png)

1. **Eight models, one station at a time.** Hourly precipitation, temperature, and 10 m wind from HRRR, RRFS, NBM,
   ECMWF IFS, ECMWF AIFS, GFS, ICON, and GEM via [Open-Meteo](https://open-meteo.com/), downscaled to each station's
   elevation.
2. **Snow from water.** Each hour's precipitation is all snow at or below 32°F, all rain at or above 35°F, and a mix
   in between. The snow gets a temperature-based snow ratio: 8:1 near freezing, rising to 13:1 when cold (12°F and
   below). The ratio is deliberately conservative: SNOTEL measures settled snow.
3. **Grade every model against the gauge.** The Previous Runs API gives what each model forecast 1 to 5 days ahead;
   SNOTEL's precipitation gauge gives what fell. Over a rolling 60 days the engine computes, per station, model, and
   lead day, the typical miss on wet days and the wet/dry bias.
4. **Weight by skill, pooled across stations.** Smaller misses earn much more weight. A station with a short record
   leans on the record of every Idaho station combined; with no record anywhere, on lead-time defaults (short-range US
   models for days 0-1, ECMWF and AIFS from day 3). The weighting was chosen by the walk-forward test below
   ([decision #14](docs/DECISIONS.md)).
5. **Blend with a range.** The forecast is the weighted mean; the range is the models' weighted 20th-80th percentile,
   so a wide range means low confidence. A model that doesn't cover a day (HRRR past about two days, RRFS past three,
   GFS while it copies HRRR) gets no weight that day, and the page says "not used" rather than showing a share. Each
   day gets a plain call: Powder, Dense, Rain risk, Crust risk, Stayed cold, Light snow, or No new snow. Powder means
   4" or more of new snow that day with a high at or below 31°F, before rounding (the page shows the high in whole
   degrees, so a 31° day can still be Dense). None of it is an avalanche rating ([decision #8](docs/DECISIONS.md)).
6. **Wind.** Peak sustained wind, peak gust, and a prevailing direction (a circular mean, so 350° and 10° average to
   north) are blended with the same weights and models as the snow. A day with at least 2" of new snow (that day or
   the day before) and a peak sustained wind of at least 15 mph or gusts of at least 30 mph, before rounding, gets a
   "Wind loading" badge: context that drifting is likely on lee slopes, shown beside a link to the avalanche center,
   never a rating ([decision #15](docs/DECISIONS.md)). Model wind 10 m above a grid point is a rough stand-in for
   ridgetop wind, and wind isn't graded against observations yet.
7. **Honest scorecard.** A walk-forward test re-blends each past day using only what was known before it, and compares
   the blend's next-day miss with each single model's and with weighting variants (`skill` in `forecast.json`). First
   result, 87 Idaho stations, Oct-Dec 2026: the blend's typical next-day miss was 0.245", vs 0.247" for picking each
   station's best model so far and 0.234" for ECMWF AIFS picked in hindsight. Close, not yet better than the best model.

In the browser, Refresh pulls the latest model run for the open station from Open-Meteo and re-blends it with the
published weights in WebAssembly, so the detail view is current even when the scheduled job runs late. You can also
turn models off to see how the blend moves. If the engine or Open-Meteo is unavailable, the page shows the published
forecast, and a failed fetch in the scheduled job republishes the last good forecast (under a day old) or marks the
forecast unavailable without failing the deploy. Every request has a hard time limit, the forecast step sends no new
request after 10 minutes, and it stops itself at 14 minutes and falls back the same way; the workflow stops it at 15,
and a final step makes sure a forecast file exists before the site builds. It also caps its Open-Meteo calls per day,
and a run that can't tell what the day has already spent (the cache came back missing or too old) skips the costly
history fetch and sends only the forecast, so a slow or rate-limited upstream can't hold up the site
([decision #10](docs/DECISIONS.md)).

## Run it locally

```bash
python3 pipeline/build_data.py                 # ~5 min; writes web/public/data/
# (optional, slow) python3 pipeline/build_drive_times.py   # rebuild drive times
cd web && npm install && npm run dev           # http://localhost:5173
python3 -m unittest discover -s pipeline/tests # pipeline tests
cd web && npm test                             # front-end tests (live hourly data, forecast helpers)
```

The forecast engine (Rust 1.80+ for the native engine and its tests; the WebAssembly build needs 1.81, because
wasm-bindgen 0.2.130 does):

```bash
cd engine && cargo test                         # engine unit + end-to-end tests
cargo build --release --manifest-path engine/Cargo.toml
python3 pipeline/build_forecast.py              # after build_data.py; writes forecast.json + forecast/
# WebAssembly for the browser (optional locally; the page falls back to the published forecast without it):
rustup target add wasm32-unknown-unknown
cargo install wasm-bindgen-cli --version "$(grep -A1 '^name = "wasm-bindgen"$' engine/Cargo.lock | sed -n 's/^version = "\(.*\)"/\1/p')"
cd web && npm run build:engine                  # writes web/public/engine/
```

`SNOW_WRITE_FIXTURES=1 cargo test` (in `engine/`) regenerates the front end's test fixtures from real engine output.

Tip: `python3 pipeline/build_data.py --states ID,OR` builds a smaller dataset in under a minute.

## Deploys and rollback

Every push to `main` and every scheduled run rebuilds the data and deploys the site. To roll back a bad change,
revert it on `main`: the push runs the workflow and redeploys. You can also run the workflow by hand from the Actions
tab. There's no faster path today: a rollback takes as long as a normal run, because each deploy rebuilds the data.

## Repo layout

| Path | What |
|---|---|
| `web/` | React + TypeScript + MapLibre GL + Recharts front end (Vite) |
| `pipeline/` | Python (standard library only) data pipeline and tests |
| `engine/` | Rust forecast engine: snow ratio, model verification, weights, blend. CLI for the pipeline, WASM for the browser |
| `.github/workflows/deploy.yml` | Scheduled refresh + GitHub Pages deploy |
| `docs/` | Product brief, decision log, research plan, screenshots |
| `.claude/skills/snotel-data/` | A Claude skill + CLI (`snotel.py`) for ad-hoc SNOTEL queries (see below) |

## Data sources and credits

- Snow data: [USDA NRCS SNOTEL](https://www.nrcs.usda.gov/wps/portal/wcc/home/) via the AWDB REST API (public domain)
- Weather models: [Weather data by Open-Meteo.com](https://open-meteo.com/), licensed
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Model output comes from NOAA (HRRR, RRFS, NBM, GFS),
  ECMWF (IFS, AIFS), DWD (ICON), and Environment and Climate Change Canada (GEM); the blend and verification are ours
- Drive times: [OSRM](https://project-osrm.org/) on OpenStreetMap data, summer road network (check winter closures!)
- Basemap: [OpenFreeMap](https://openfreemap.org/) / [OpenMapTiles](https://openmaptiles.org/) © OpenStreetMap contributors
- Shaded relief: [AWS Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) (USGS 3DEP, SRTM, and other public elevation data)

*SNOTEL stations measure snow at a single point, usually a sheltered clearing. Use this to decide where to look,
not as a statement about avalanche or slope conditions. Always check your local avalanche center.*

---

## Bonus: SNOTEL command-line tool

`.claude/skills/snotel-data/scripts/snotel.py` is a standalone, standard-library tool for ad-hoc queries.
It's also packaged as a Claude skill (`dist/snotel-data.skill`).

```bash
S=.claude/skills/snotel-data/scripts/snotel.py
python3 $S find "mores"                                                  # station ID lookup
python3 $S data 637:ID:SNTL --start 2020-11-25 --end 2020-11-29 --median # history vs. median
python3 $S near --lat 43.615 --lon -116.202 --hours 4 --conditions      # sites within a drive
```

API notes, element codes, and gotchas: [`references/api.md`](.claude/skills/snotel-data/references/api.md).

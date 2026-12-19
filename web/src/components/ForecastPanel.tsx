import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Bar, CartesianGrid, ComposedChart, ErrorBar, ResponsiveContainer, Scatter, Tooltip, XAxis, YAxis } from "recharts";
import { loadEngine, type Engine } from "../engine";
import {
  addDays,
  AGREE_WORDS,
  biasWords,
  boardSummary,
  clip,
  dayLabel,
  fetchOpenMeteo,
  hasRegionalRecord,
  inches,
  labelOf,
  NOT_USED,
  OpenMeteoError,
  openMeteoUrl,
  range,
  readRun,
  shortDay,
  siteOf,
  stationToday,
  staleWhy,
  usable,
  weightOn,
  windText,
  WIND_LOADING,
  type Blend,
  type Day,
  type Detail,
  type ForecastIndex,
  type Hourly,
} from "../forecast";
import { ago } from "../live";
import { getJson } from "../data";
import type { Reachable } from "../types";

/** Re-fetch the latest model run on open when the published forecast is older than this. */
const AUTO_REFRESH_MS = 6 * 3600_000;
/** A run fetched this recently is reused when the site is opened again, instead of asking Open-Meteo again (U7). */
const REUSE_ON_OPEN_MS = 3600_000;
/** A Refresh within this long of the last fetched run reuses it; Open-Meteo's models update hourly at most (U5). */
const REFRESH_COOLDOWN_MS = 60_000;
/** After a request to Open-Meteo fails, none is sent from this tab for this long, or for as long as its Retry-After
 *  asks if that is longer (UGC2-4). Open-Meteo limits by IP, so the pause covers every station. */
const FAILURE_COOLDOWN_MS = 60_000;
const ACCENT = "#1565c0";
const MODEL_DOT = "#7d858e";

/** `openTick` is what `refreshTick` was when this site was opened: a Refresh tapped since then is applied once the
 *  panel and the forecast have loaded, never dropped (CC2-2). Without it, only taps after the panel mounts count. */
type Props = { site: Reachable; forecast: ForecastIndex | null; refreshTick: number; openTick?: number };
/** A model run fetched in the browser, for station `t`. */
type Fresh = { t: string; hourly: Hourly; at: number };

/** Runs fetched this session, by station, so closing and reopening a site doesn't refetch (U7). */
const runs = new Map<string, Fresh>();
/** The last failed request's reason, and until when no new request is sent (UGC2-4). */
let hold: { until: number; why: string } | null = null;

const fileFor = (t: string) => `${t.split(":")[0]}_${t.split(":")[1]}.json`;
const WIND_BAR = "#90a4ae";
const GUST_DOT = "#37474f";

export default function ForecastPanel({ site, forecast, refreshTick, openTick }: Props) {
  const covered = siteOf(forecast, site.t) != null; // a record the page can't read counts as no forecast (H2-1)
  const models = forecast?.models;
  const [detail, setDetail] = useState<Detail | null>(null);
  const [loadErr, setLoadErr] = useState(false);
  const [engine, setEngine] = useState<Engine | null | undefined>(undefined); // undefined while loading
  const [fresh, setFresh] = useState<Fresh | null>(null);
  const [fetching, setFetching] = useState<"idle" | "loading" | "error">("idle");
  const [fetchErr, setFetchErr] = useState("");
  const [off, setOff] = useState<string[]>([]);
  const [broken, setBroken] = useState(false); // a re-blend threw here, so the toggles are off (CC2-3)
  const [now, setNow] = useState(Date.now());
  // The station on screen now. Answers that arrive for another one are dropped (CC-1, CC-2).
  const current = useRef(site.t);
  current.current = site.t;
  const inFlight = useRef<{ t: string; ctl: AbortController } | null>(null);
  const lastTick = useRef(refreshTick);

  useEffect(() => {
    setDetail(null);
    setLoadErr(false);
    setFresh(null);
    setOff([]);
    setBroken(false);
    setFetching("idle");
    // A Refresh tapped for the previous station isn't carried over; one tapped since this one opened is (CC2-2).
    lastTick.current = openTick ?? refreshTick;
    if (!covered) return;
    const ctl = new AbortController();
    getJson<Detail>(`./data/forecast/${fileFor(site.t)}`, ctl.signal)
      .then((d) => {
        if (!d?.hourly || !d.blend || !d.ctx) throw new Error("forecast detail has the wrong shape");
        if (!ctl.signal.aborted) setDetail(d);
      })
      .catch(() => {
        if (!ctl.signal.aborted) setLoadErr(true);
      });
    return () => {
      ctl.abort();
      inFlight.current?.ctl.abort(); // a model run for the previous station is no longer wanted
      inFlight.current = null;
    };
    // refreshTick and openTick are read only to reset the tick on a site change, not to rerun this.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [site.t, covered]);

  // The engine is only needed for toggles and refreshes, so it loads after the panel opens.
  useEffect(() => {
    if (covered) loadEngine().then(setEngine);
  }, [covered]);

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(id);
  }, []);

  /** Pull the latest model run for the open station. A run fetched within `reuseMs` is reused instead, and only one
   *  request is in flight at a time, so repeated taps don't stack up calls to Open-Meteo (U5, P15). */
  const refresh = useCallback(
    async (reuseMs: number) => {
      if (!detail || !Array.isArray(models)) return;
      const t = site.t;
      const had = runs.get(t);
      if (had && Date.now() - had.at < reuseMs) {
        setFresh(had);
        setFetching("idle");
        return;
      }
      if (inFlight.current?.t === t) return;
      // Right after a failure, don't send another request into an outage or a rate limit (UGC2-4).
      if (hold && Date.now() < hold.until) {
        setFetchErr(hold.why);
        setFetching("error");
        setNow(Date.now());
        return;
      }
      const ctl = new AbortController();
      inFlight.current = { t, ctl };
      setFetching("loading");
      let sent = false;
      try {
        const eng = await loadEngine();
        if (!eng) throw new Error("the in-browser engine didn't load");
        // A panel closed while the engine loaded has aborted `ctl`, so nothing is sent for it (CC2-5).
        sent = !ctl.signal.aborted;
        const raw = await fetchOpenMeteo(openMeteoUrl(site, models.map((m) => m.id)), undefined, ctl.signal);
        // An answer for another place is a failed response (ruling L5).
        const run = { t, hourly: readRun(eng, raw, site, detail.ctx.offset), at: Date.now() };
        hold = null;
        runs.set(t, run);
        if (ctl.signal.aborted || current.current !== t) return;
        setFresh(run);
        setFetching("idle");
      } catch (e) {
        const why = clip((e instanceof Error ? e.message : String(e)).replace(/\.\s*$/, ""));
        if (sent && !ctl.signal.aborted) {
          const asked = e instanceof OpenMeteoError ? (e.retryAfterMs ?? 0) : 0;
          hold = { until: Date.now() + Math.max(FAILURE_COOLDOWN_MS, asked), why };
        }
        if (ctl.signal.aborted || current.current !== t) return;
        setFetchErr(why);
        setFetching("error");
      } finally {
        if (inFlight.current?.ctl === ctl) inFlight.current = null;
        setNow(Date.now());
      }
    },
    [detail, models, site],
  );

  // Refresh when the header's Refresh is tapped (not on mount). A tap while this station's forecast is still
  // loading waits for it instead of being dropped (CC-7)...
  useEffect(() => {
    if (refreshTick !== lastTick.current && detail) {
      lastTick.current = refreshTick;
      refresh(REFRESH_COOLDOWN_MS);
    }
  }, [refreshTick, refresh, detail]);
  // ...and once on open if the scheduled build is running late.
  const autoDone = useRef<string | null>(null);
  useEffect(() => {
    if (detail && autoDone.current !== detail.t && Date.now() - detail.built * 1000 > AUTO_REFRESH_MS) {
      autoDone.current = detail.t;
      refresh(REUSE_ON_OPEN_MS);
    }
  }, [detail, refresh]);

  // Only a run fetched for this station is ever blended with its parameters (CC-2, C27).
  const run = fresh?.t === site.t ? fresh : null;
  const reblend: { blend: Blend | null; failed: boolean } = useMemo(() => {
    if (!detail) return { blend: null, failed: false };
    if (engine && (run || off.length)) {
      try {
        return { blend: engine.blend(run?.hourly ?? detail.hourly, detail.params, detail.ctx, run?.at ?? detail.built * 1000, off), failed: false };
      } catch (e) {
        console.warn("Re-blend failed; showing the published forecast.", e);
        return { blend: detail.blend, failed: true };
      }
    }
    return { blend: detail.blend, failed: false };
  }, [detail, engine, run, off]);
  const blend = reblend.blend;
  // The published forecast blends every model, so after a failed re-blend the chips say so and stay put (CC2-3).
  useEffect(() => {
    if (reblend.failed) {
      setBroken(true);
      setOff([]);
    }
  }, [reblend.failed]);

  const avy = (
    <p className="avy small">
      A snow forecast is not an avalanche forecast. Before you go, read your{" "}
      <a href="https://avalanche.org/" target="_blank" rel="noreferrer">
        local avalanche center's forecast
      </a>
      .
    </p>
  );

  if (!covered) {
    // A station in a state the forecast covers, but missing from it (its build failed), is told the forecast is
    // unavailable, never that its state is "next on the list" (F10, C43).
    const coveredState = usable(forecast) && Object.keys(forecast.sites).some((t) => t.split(":")[1] === site.st);
    const failedHere = usable(forecast) && forecast.failed?.[site.t] != null;
    return (
      <section className="forecast" aria-label="Snow forecast">
        <h3>Snow forecast</h3>
        <p className="muted small">
          {usable(forecast)
            ? failedHere || coveredState
              ? "The forecast isn't available for this station right now. It may come back with the next scheduled update."
              : `The multi-model forecast covers Idaho stations for now. ${site.st} is next on the list.`
            : forecast?.status === "unavailable"
              ? "The forecast isn't available right now. It comes back with the next scheduled update."
              : "Loading the forecast…"}
        </p>
        {avy}
      </section>
    );
  }

  const inModels = (id: string) => detail?.hourly.m[id] != null;
  const shown = (models ?? []).filter((m) => inModels(m.id));
  const enabled = shown.filter((m) => !off.includes(m.id));
  // Toggles work only once the engine is in and re-blending works, so a chip never says "off" for a model the numbers
  // shown still include (CC2-3, F21).
  const canToggle = engine != null && !broken;
  const toggle = (id: string) =>
    canToggle && setOff((o) => (o.includes(id) ? o.filter((x) => x !== id) : enabled.length > 1 ? [...o, id] : o));
  const chipTitle = (about: string) =>
    engine === undefined
      ? "Loading the in-browser engine…"
      : engine === null
        ? "The in-browser engine didn't load, so the blend can't be changed here."
        : broken
          ? "The blend couldn't be recomputed in this browser, so it shows every model."
          : about;
  const waitMin = fetching === "error" && hold && hold.until > now ? Math.ceil((hold.until - now) / 60_000) : 0;
  const status =
    fetching === "loading"
      ? "Getting the latest model run…"
      : run
        ? `Re-blended in your browser from the latest model run · ${ago(run.at, now)}`
        : detail
          ? `Updated ${ago(detail.built * 1000, now)}${forecast?.status === "stale" ? ` (${staleWhy(forecast.staleReason)})` : ""}`
          : "";

  const rows = (blend?.days ?? []).map((d) => ({
    day: shortDay(d.date),
    blend: d.snow,
    err: d.snow != null && d.lo != null && d.hi != null ? [d.snow - d.lo, d.hi - d.snow] : [0, 0],
    // Only models used that day get a dot; the tooltip lists the rest as not used.
    ...Object.fromEntries(enabled.map((m) => [m.id, weightOn(d, m.id) != null ? (d.m[m.id]?.snow ?? null) : null])),
    _day: d,
  }));
  const windRows = (blend?.days ?? []).map((d) => ({
    day: shortDay(d.date),
    sustained: d.wind?.max ?? null,
    gust: d.wind?.gust ?? null,
    _day: d,
  }));
  // Days are named from the station's date now, not the build's, so "Today" is right after midnight (SA-1).
  const today = Number.isFinite(detail?.ctx?.offset) ? stationToday(now, detail!.ctx.offset) : undefined;
  const label = (d: Day) => dayLabel(d.date, d.lead, today);
  const tomorrow = today ? blend?.days.find((d) => d.date === addDays(today, 1)) : blend?.days[1];
  const loadingDays = (blend?.days ?? []).filter((d) => d.tags.includes(WIND_LOADING));
  // Days the models left on don't cover, though the full blend does (CC2-4).
  const uncovered = off.length ? (blend?.days ?? []).filter((d) => d.snow == null && detail?.blend.days.find((p) => p.date === d.date)?.snow != null) : [];
  const skill = forecast?.skill?.blend;

  return (
    <section className="forecast" aria-label="Snow forecast">
      <h3>Snow forecast · next 7 days</h3>
      <p className={`small ${fetching === "error" ? "warn" : "muted"}`} role="status">
        {fetching === "error"
          ? `Couldn't get the latest run (${fetchErr}). Showing the forecast from ${detail ? ago(detail.built * 1000, now) : "the last update"}.${waitMin > 0 ? ` Try again in ${waitMin === 1 ? "a minute" : `${waitMin} min`}.` : ""}`
          : status}
      </p>
      {avy}
      {loadErr && <p className="muted">Couldn't load the forecast for this site.</p>}
      {!detail && !loadErr && <p className="muted">Loading…</p>}

      {detail && blend && (
        <>
          {blend.next72 && (
            <div className="fc-head">
              <div>
                <span className="muted small">Next 72 hours</span>
                <strong>{inches(blend.next72.snow)}</strong>
                <span className="muted small">likely {range(blend.next72.lo, blend.next72.hi)}</span>
              </div>
              <p className="small muted">
                Blend of {blend.used.length} models at {site.elev.toLocaleString()} ft. The range is the spread between
                models: a wide range means less confidence.
              </p>
            </div>
          )}

          <table className="fc-days">
            <thead>
              <tr>
                <th scope="col">Day</th>
                <th scope="col">Snow</th>
                <th scope="col">Temp · wind</th>
                <th scope="col">Skiing</th>
              </tr>
            </thead>
            <tbody>
              {blend.days.map((d) => (
                <tr key={d.date}>
                  <th scope="row">{label(d)}</th>
                  <td>
                    <strong>{inches(d.snow)}</strong>{" "}
                    <span className="muted small nowrap" title={d.agree ? AGREE_WORDS[d.agree] : undefined}>
                      {range(d.lo, d.hi)}
                    </span>
                  </td>
                  <td className="num">
                    {d.tmax == null ? "–" : `${d.tmax}° / ${d.tmin}°`}
                    {d.wind && <div className="muted small" title="Peak sustained wind and peak gust, mph">{windText(d.wind)}</div>}
                  </td>
                  <td>
                    {d.call ? <span className={`call call-${d.call.split(" ")[0].toLowerCase()}`}>{d.call}</span> : "–"}
                    {d.tags.includes(WIND_LOADING) && (
                      <span className="call call-wind" title="New snow plus strong wind. Weather context, not an avalanche rating.">
                        {WIND_LOADING}
                      </span>
                    )}
                    {d.tags.filter((t) => t !== d.call && t !== WIND_LOADING).length > 0 && (
                      <span className="muted small"> {d.tags.filter((t) => t !== d.call && t !== WIND_LOADING).join(", ")}</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {uncovered.length > 0 && (
            <p className="muted small">
              No model left on covers {uncovered.map(label).join(", ")}.{" "}
              <button className="linkish" onClick={() => setOff([])}>Use all models</button>
            </p>
          )}

          {loadingDays.length > 0 && (
            <p className="avy small">
              <strong>{WIND_LOADING}</strong> ({loadingDays.map(label).join(", ")}): new snow plus
              strong wind, so likely drifting on lee slopes. This is weather context, not a danger rating. Check your{" "}
              <a href="https://avalanche.org/" target="_blank" rel="noreferrer">local avalanche center's forecast</a>.
            </p>
          )}

          <h3>Wind</h3>
          <p className="muted small">
            Bars are the peak sustained wind, dots the peak gust (mph, blended like the snow). Model wind 10 m above a grid
            point is a rough stand-in for ridgetop wind, and the station itself sits in a sheltered clearing.
          </p>
          <div className="chart">
            <ResponsiveContainer width="100%" height={120}>
              <ComposedChart data={windRows} margin={{ top: 8, right: 12, bottom: 0, left: -18 }}>
                <CartesianGrid stroke="#eee" vertical={false} />
                <XAxis dataKey="day" fontSize={11} tickLine={false} interval={0} />
                <YAxis fontSize={11} allowDecimals={false} />
                <Tooltip content={<WindTooltip />} cursor={{ fill: "rgba(21,101,192,.06)" }} />
                <Bar dataKey="sustained" name="Sustained" fill={WIND_BAR} radius={[4, 4, 0, 0]} maxBarSize={26} isAnimationActive={false} />
                <Scatter dataKey="gust" name="Gust" fill={GUST_DOT} stroke="#fff" strokeWidth={1.5} isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>

          <h3>How the models compare</h3>
          <p className="muted small">Bars are the blend with its range; dots are single models. Hover or tap a day for names.</p>
          <div className="chart">
            <ResponsiveContainer width="100%" height={190}>
              <ComposedChart data={rows} margin={{ top: 8, right: 12, bottom: 0, left: -18 }}>
                <CartesianGrid stroke="#eee" vertical={false} />
                <XAxis dataKey="day" fontSize={11} tickLine={false} interval={0} />
                <YAxis unit='"' fontSize={11} allowDecimals={false} />
                <Tooltip content={<SpreadTooltip models={enabled} />} cursor={{ fill: "rgba(21,101,192,.06)" }} />
                <Bar dataKey="blend" name="Blend" fill={ACCENT} fillOpacity={0.85} radius={[4, 4, 0, 0]} maxBarSize={26} isAnimationActive={false}>
                  <ErrorBar dataKey="err" width={6} strokeWidth={1.5} stroke="#1d2329" direction="y" />
                </Bar>
                {enabled.map((m) => (
                  <Scatter key={m.id} dataKey={m.id} name={m.label} fill={MODEL_DOT} stroke="#fff" strokeWidth={1.5} isAnimationActive={false} />
                ))}
              </ComposedChart>
            </ResponsiveContainer>
          </div>

          <div className="chips" role="group" aria-label="Models in the blend">
            {shown.map((m) => (
              <button
                key={m.id}
                className="chip"
                aria-pressed={!off.includes(m.id)}
                disabled={!canToggle}
                title={chipTitle(m.about)}
                onClick={() => toggle(m.id)}
              >
                {m.label}{" "}
                <span className="muted">{off.includes(m.id) ? "off" : (weightOn(tomorrow, m.id) ?? `${NOT_USED} tomorrow`)}</span>
              </button>
            ))}
          </div>
          <p className="muted small">
            Tap a model to leave it out and re-blend. Percentages are each model's weight for tomorrow. A model is not used
            on a day it doesn't fully cover (HRRR past about two days, RRFS past three, GFS while it copies HRRR).
            {off.length > 0 && (
              <>
                {" "}
                <button className="linkish" onClick={() => setOff([])}>Use all models</button>
              </>
            )}
          </p>

          <h3>Which models have been right here</h3>
          <p className="small">{boardSummary(detail.board, models, detail.graded, hasRegionalRecord(forecast))}</p>
          <table className="fc-board">
            <thead>
              <tr>
                <th scope="col">Model</th>
                <th scope="col" title="Blend weight for tomorrow">Weight</th>
                <th scope="col" title="Typical miss on a wet day, forecast made the day before">Typical miss</th>
                <th scope="col">Wet / dry</th>
                <th scope="col" title="Wet days graded">Days</th>
              </tr>
            </thead>
            <tbody>
              {detail.board.map((r) => (
                <tr key={r.id}>
                  <th scope="row" title={models?.find((m) => m.id === r.id)?.about}>{labelOf(models, r.id)}</th>
                  <td className="num">
                    {weightOn(tomorrow, r.id) ?? <span className="muted" title="This model doesn't cover tomorrow, or it's turned off">{NOT_USED}</span>}
                  </td>
                  <td className="num">{r.mae == null ? "–" : `${r.mae.toFixed(2)}"`}</td>
                  <td>{r.n > 0 ? biasWords(r.bias) : <span className="muted">no record</span>}</td>
                  <td className="num">{r.n}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">
            Graded on next-day precipitation against this station's gauge
            {detail.graded ? `, ${detail.graded.from} to ${detail.graded.to}` : ""}. GFS uses HRRR's numbers for the first two
            days in the US, so it has no next-day record of its own; its day-2 record stands in when weighting it.
            {skill?.best && skill.best_mae != null && (
              <>
                {" "}
                Tested day by day using only what was known beforehand, across {forecast?.skill?.stations} Idaho stations the
                blend's typical next-day miss was {skill.mae.toFixed(3)}" vs {skill.best_mae.toFixed(3)}" for the best single model
                picked in hindsight ({labelOf(models, skill.best)}).
              </>
            )}
          </p>

          <details className="small">
            <summary>How this forecast works</summary>
            <p>
              Eight weather models each forecast precipitation, temperature, and wind at this station's elevation. Precipitation turns
              into snow with a temperature-based snow ratio: about 8:1 near freezing, up to 13:1 when it's cold. It's all snow at
              or below 32°F, all rain at or above 35°F, and a mix in between. Every run, each model's past forecasts are graded against what this station's gauge caught. Models with
              smaller misses get much more weight. A station with a short record leans on what has worked across all Idaho
              stations, and with no record anywhere, on each model's usual strengths (HRRR, RRFS, and NBM for the next two
              days, ECMWF and AIFS further out).
            </p>
            <p>
              Ski calls describe snow at the sensor: Powder is 4" or more with highs at or below 31°F; Dense is heavier, warmer
              snow; Crust risk follows a warm day or rain and a refreeze. Thresholds use the unrounded values, so a day shown as 4"
              and 31° can still read Dense. They say nothing about avalanche danger.
            </p>
            <p>
              Wind loading marks days with at least 2" of new snow that day or the day before, and a peak sustained wind of at
              least 15 mph or gusts of at least 30 mph, before rounding. It is context for reading your avalanche center's forecast, never a
              rating. Wind isn't graded against observations yet, because the station sits in a sheltered clearing.
            </p>
          </details>
          <p className="muted small">
            <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">Weather data by Open-Meteo.com</a> (
            <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a>), blended and
            graded by Snow Within Reach{engine ? ` · engine ${engine.version}` : ""}.
          </p>
        </>
      )}
    </section>
  );
}

type TipProps = {
  active?: boolean;
  label?: string;
  payload?: { payload?: Record<string, unknown> }[];
  models?: { id: string; label: string }[];
};

function SpreadTooltip({ active, label, payload, models }: TipProps) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload ?? {};
  const day = row._day as Day | undefined;
  const used = (models ?? []).filter((m) => weightOn(day, m.id) != null);
  const unused = (models ?? []).filter((m) => weightOn(day, m.id) == null);
  const vals = used
    .map((m) => ({ m, v: day?.m[m.id]?.snow }))
    .filter((x): x is { m: { id: string; label: string }; v: number } => x.v != null)
    .sort((a, b) => b.v - a.v);
  return (
    <div className="tip">
      <strong>{label}</strong>
      <div>Blend {inches(row.blend as number | null)}</div>
      {vals.map(({ m, v }) => (
        <div key={m.id} className="muted">
          {m.label} {inches(v)} · {weightOn(day, m.id)}
        </div>
      ))}
      {unused.length > 0 && <div className="muted">Not used this day: {unused.map((m) => m.label).join(", ")}</div>}
    </div>
  );
}

function WindTooltip({ active, label, payload }: TipProps) {
  if (!active || !payload?.length) return null;
  const day = payload[0].payload?._day as Day | undefined;
  return (
    <div className="tip">
      <strong>{label}</strong>
      <div>{windText(day?.wind)}</div>
      {day?.wind && <div className="muted">Average {Math.round(day.wind.mean)} mph</div>}
    </div>
  );
}

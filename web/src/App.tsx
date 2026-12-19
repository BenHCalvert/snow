import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import SnowMap from "./components/SnowMap";
import ErrorBoundary from "./components/ErrorBoundary";
import type { Props as SiteDetailProps } from "./components/SiteDetail";
import { METRICS, colorFor, rankValue } from "./metrics";
import { applyLive, fetchLive, freshness, stationDay, stdOffsetHours, type Live } from "./live";
import { next72, siteOf, usable, type ForecastIndex } from "./forecast";
import { checkSnapshot, getJson, HOURS, parseHours } from "./data";
import type { Hub, Meta, MetricKey, Reachable, Station } from "./types";

// State lives in the URL so any view can be shared: ?from=boise&hours=3&metric=pctMed&site=637:ID:SNTL
const params = new URLSearchParams(location.search);
const isMetric = (m: string | null): m is MetricKey => m != null && Object.prototype.hasOwnProperty.call(METRICS, m);

/** A Refresh within this long of the last good live fetch skips those stations: NRCS readings are hourly (U5). */
const REFRESH_COOLDOWN_MS = 60_000;
/** Stations whose fetch failed are retried on a range change only after this long (U8). */
const FAILED_BACKOFF_MS = 60_000;
/** Retry asks again at once after a first failure, then waits longer after each failure in a row (10 s, 20 s, 40 s,
 *  then a minute), so tapping Retry during an NRCS outage doesn't hammer it (UGC2-5). */
const retryWaitMs = (failures: number) => (failures <= 1 ? 0 : Math.min(FAILED_BACKOFF_MS, 10_000 * 2 ** (failures - 2)));
/** Shown in place of the forecast when forecast.json can't be loaded, so the page says so instead of loading forever. */
const NO_FORECAST: ForecastIndex = { status: "unavailable", reason: "forecast.json didn't load", built: "", attribution: "" };

/** Whether hub `h` reaches station `t` within `hours`. */
const within = (h: Hub, t: string, hours: number) => typeof h.drive[t] === "number" && h.drive[t] <= hours;

// The detail view (and Recharts with it) loads on demand, so the first map doesn't wait for it (P2, P3).
const loadSiteDetail = () => import("./components/SiteDetail");
const LazySiteDetail = lazy(loadSiteDetail);
function SiteDetail(props: SiteDetailProps) {
  return (
    <ErrorBoundary
      fallback={
        <section className="detail">
          <p className="muted">Couldn't show this site's details.</p>
          <button className="linkish" onClick={props.onClose}>Back to the list</button>
        </section>
      }
    >
      <Suspense fallback={<p className="muted">Loading…</p>}>
        <LazySiteDetail {...props} />
      </Suspense>
    </ErrorBoundary>
  );
}

export default function App() {
  const [stations, setStations] = useState<Station[]>([]);
  const [hubs, setHubs] = useState<Hub[]>([]);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [forecast, setForecast] = useState<ForecastIndex | null>(null);
  const [error, setError] = useState(false);
  const [hubId, setHubId] = useState(params.get("from") ?? "boise");
  const [hours, setHours] = useState(() => parseHours(params.get("hours")));
  const [metric, setMetric] = useState<MetricKey>(isMetric(params.get("metric")) ? (params.get("metric") as MetricKey) : "depth");
  const [selected, setSelected] = useState<string | null>(params.get("site"));
  const [live, setLive] = useState<Record<string, Live>>({});
  const [failed, setFailed] = useState<Set<string>>(new Set()); // triplets whose last fetch failed
  const [pending, setPending] = useState(0); // live requests in flight
  const [now, setNow] = useState(Date.now());
  const [refreshTick, setRefreshTick] = useState(0); // bumps on Refresh so the open site re-fetches its forecast
  const requested = useRef(new Set<string>()); // triplets fetched or in flight, so range changes only fetch new ones
  const failedAt = useRef(new Map<string, number>()); // when each triplet's last fetch failed
  const failures = useRef(new Map<string, number>()); // failed fetches in a row, per triplet

  useEffect(() => {
    const get = (f: string) => getJson(`./data/${f}`);
    Promise.all([get("stations.json"), get("hubs.json"), get("meta.json")])
      .then(([s, h, m]) => {
        const snap = checkSnapshot(s, h, m);
        setStations(snap.stations);
        setHubs(snap.hubs);
        setMeta(snap.meta);
      })
      .catch((e) => {
        console.warn("Couldn't load the snapshot.", e);
        setError(true);
      });
    // The forecast is optional: if it's missing, the map works as before and the forecast says it's unavailable.
    get("forecast.json")
      .then((f) => setForecast(typeof f === "object" && f != null && typeof (f as ForecastIndex).status === "string" ? (f as ForecastIndex) : NO_FORECAST))
      .catch(() => setForecast(NO_FORECAST));
  }, []);

  // Fetch the detail view's code once the page is up, so opening a site doesn't wait for it.
  const loaded = hubs.length > 0;
  useEffect(() => {
    if (!loaded) return;
    const id = setTimeout(() => void loadSiteDetail().catch(() => {}), 2000);
    return () => clearTimeout(id);
  }, [loaded]);

  // Keep the "updated X ago" label current.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(id);
  }, []);

  // An unknown `from` shows the default hub, and the URL names the hub actually shown (T1).
  const hub = hubs.find((h) => h.id === hubId) ?? hubs[0];
  const inRange = useMemo(() => (hub ? stations.filter((s) => within(hub, s.t, hours)).map((s) => s.t) : []), [stations, hub, hours]);

  const loadLive = useCallback(async (triplets: string[]) => {
    if (!triplets.length) return;
    triplets.forEach((t) => requested.current.add(t));
    setPending((n) => n + 1);
    try {
      const { data, failed: bad } = await fetchLive(triplets);
      const at = Date.now();
      triplets.forEach((t) => failedAt.current.delete(t));
      const badSet = new Set(bad);
      triplets.forEach((t) => (badSet.has(t) ? failures.current.set(t, (failures.current.get(t) ?? 0) + 1) : failures.current.delete(t)));
      bad.forEach((t) => {
        requested.current.delete(t); // let a later range change or Retry try again
        failedAt.current.set(t, at);
      });
      setLive((prev) => ({ ...prev, ...data }));
      setFailed((prev) => {
        const next = new Set(prev);
        triplets.forEach((t) => next.delete(t));
        bad.forEach((t) => next.add(t));
        return next;
      });
    } catch (e) {
      // fetchLive doesn't reject, but if it ever does the header must not stick on "Getting live readings…".
      console.warn("Live readings failed.", e);
      const at = Date.now();
      triplets.forEach((t) => {
        requested.current.delete(t);
        failedAt.current.set(t, at);
        failures.current.set(t, (failures.current.get(t) ?? 0) + 1);
      });
      setFailed((prev) => new Set([...prev, ...triplets]));
    } finally {
      setPending((n) => n - 1);
      setNow(Date.now());
    }
  }, []);

  // Pull live hourly readings for stations that come into range (on open, and when the hub or drive time changes).
  // Debounced so dragging the slider sends one request, not one per step. Stations that just failed wait for
  // FAILED_BACKOFF_MS or a Retry, so nudging the slider during an NRCS outage doesn't resend them every time.
  useEffect(() => {
    const id = setTimeout(() => {
      const now = Date.now();
      loadLive(inRange.filter((t) => !requested.current.has(t) && !(now - (failedAt.current.get(t) ?? -Infinity) < FAILED_BACKOFF_MS)));
    }, 400);
    return () => clearTimeout(id);
  }, [inRange, loadLive]);

  // "Stale" counts the station's own days, as the pipeline does (C37): stations keep Pacific or Mountain standard
  // time, so these two dates advance past each midnight with the label's clock.
  const pacificDay = stationDay(now, -8);
  const mountainDay = stationDay(now, -7);
  // The forecast window starts at the next whole hour, so the ranking only needs to change hourly.
  const fcHour = Math.ceil(now / 3_600_000);
  const merged = useMemo(
    () =>
      stations.map((s) => {
        const today = stdOffsetHours(s.st, s.lat, s.lon) === -8 ? pacificDay : mountainDay;
        const site = siteOf(forecast, s.t); // a record the page can't read means no forecast for that station (H2-1)
        return { ...applyLive(s, live[s.t], today), fcst3: site ? next72(site, fcHour * 3_600_000) : null };
      }),
    [stations, live, pacificDay, mountainDay, forecast, fcHour],
  );

  const reachable: Reachable[] = useMemo(() => {
    if (!hub) return [];
    return merged
      .filter((s) => within(hub, s.t, hours))
      .map((s) => ({ ...s, hrs: hub.drive[s.t] }))
      .sort((a, b) => rankValue(metric, b) - rankValue(metric, a) || a.hrs - b.hrs);
  }, [merged, hub, hours, metric]);
  const sel = reachable.find((s) => s.t === selected) ?? null;
  // The Refresh count when the open site was chosen: a tap after that, even while the detail view's code or the
  // forecast is still loading, re-fetches its forecast once they're in (CC2-2).
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const openTick = useMemo(() => refreshTick, [selected]);

  // A `site` that isn't reachable shows no detail; drop it, so it can't reopen on its own when the range widens or
  // ride along hidden in a shared link (CC-8, T4).
  useEffect(() => {
    if (hub && selected && !sel) setSelected(null);
  }, [hub, selected, sel]);

  // The URL always describes what is shown, once the data is in (T1-T4).
  useEffect(() => {
    if (!hub) return;
    const p = new URLSearchParams({ from: hub.id, hours: String(hours), metric });
    if (sel) p.set("site", sel.t);
    history.replaceState(null, "", `?${p}`);
  }, [hub, hours, metric, sel]);

  // The oldest live fetch among stations in range is what the label can honestly claim.
  const liveTimes = inRange.map((t) => live[t]?.fetched).filter((v): v is number => v != null);
  const liveAt = liveTimes.length ? Math.min(...liveTimes) : null;
  const built = meta ? Date.parse(meta.built) : NaN;
  const snapAt = Number.isFinite(built) ? built : null;
  const fresh = freshness({
    loading: pending > 0, inRange: inRange.length, failedInRange: inRange.filter((t) => failed.has(t)).length,
    liveAt, snapAt, now,
  });
  const busy = pending > 0 || inRange.length === 0;

  if (error) return <div className="empty">Couldn't load snow data. Try refreshing in a minute.</div>;
  if (!hub) return <div className="empty">Loading snow data…</div>;

  return (
    <div className="app">
      <aside className="panel">
        <header className="brand">
          <h1>❄️ Snow Within Reach</h1>
          <div className="freshness">
            <span className={fresh.tone}>{fresh.text}</span>
            {/* aria-disabled, not disabled, so keyboard focus isn't dropped while loading */}
            <button
              className="refresh"
              aria-disabled={busy}
              onClick={() => {
                if (busy) return;
                // Readings fetched in the last minute are still current (NRCS updates hourly), so only those older
                // or failed are asked for again; stations that keep failing wait a little longer each time.
                const now = Date.now();
                const retryable = (t: string) => now - (failedAt.current.get(t) ?? -Infinity) >= retryWaitMs(failures.current.get(t) ?? 0);
                loadLive(
                  inRange.filter((t) => (failed.has(t) ? retryable(t) : !(now - (live[t]?.fetched ?? -Infinity) < REFRESH_COOLDOWN_MS))),
                );
                setRefreshTick((n) => n + 1);
              }}
            >
              {fresh.retry ? "Retry" : "Refresh"}
            </button>
          </div>
          {/* Announce state changes only; the visible label ticks every minute. */}
          <p className="sr-only" role="status">{fresh.status}</p>
        </header>

        <div className="controls">
          <label>
            Starting from
            <select value={hub.id} onChange={(e) => { setHubId(e.target.value); setSelected(null); }}>
              {hubs.map((h) => <option key={h.id} value={h.id}>{h.name}</option>)}
            </select>
          </label>
          <label>
            Max drive: <strong>{hours} hr</strong>
            <input
              type="range"
              min={HOURS.min}
              max={HOURS.max}
              step={HOURS.step}
              value={hours}
              onChange={(e) => setHours(parseHours(e.target.value))}
            />
          </label>
          <div className="seg" role="radiogroup" aria-label="Color sites by">
            {(Object.keys(METRICS) as MetricKey[]).map((k) => (
              <button key={k} role="radio" aria-checked={metric === k} className={metric === k ? "on" : ""} onClick={() => setMetric(k)}>
                {METRICS[k].label}
              </button>
            ))}
          </div>
          <p className="muted small">
            {METRICS[metric].help}
            {metric === "fcst3" && forecast === null && " Loading the forecast…"}
            {metric === "fcst3" && forecast !== null && !usable(forecast) && " The forecast isn't available right now; check back after the next update."}
          </p>
        </div>

        {sel ? (
          <SiteDetail key={sel.t} site={sel} forecast={forecast} refreshTick={refreshTick} openTick={openTick} onClose={() => setSelected(null)} />
        ) : (
          <>
            <p className="count">
              <strong>{reachable.length}</strong> SNOTEL sites within {hours} hr of {hub.name}, ranked by {METRICS[metric].label.toLowerCase()}
            </p>
            <ol className="list">
              {reachable.map((s) => (
                <li key={s.t}>
                  <button onClick={() => setSelected(s.t)}>
                    <span className="dot" style={{ background: colorFor(metric, s) }} />
                    <span className="name">
                      {s.name} <span className="muted">{s.st} · {s.elev.toLocaleString()}'</span>
                      {s.stale && <span className="warn"> · stale</span>}
                    </span>
                    <span className="val">{METRICS[metric].format(s)}</span>
                    <span className="hrs muted">{s.hrs.toFixed(1)}h</span>
                  </button>
                </li>
              ))}
            </ol>
          </>
        )}

        <footer className="muted small">
          Data: NRCS SNOTEL. Daily snapshot built {meta ? new Date(meta.built).toLocaleString() : "–"}, topped up with
          live hourly readings when you open the page or tap Refresh. Drive times assume summer roads, so check
          closures before you go. Faded dots haven't reported in more than 2 days. Forecast:{" "}
          <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">Weather data by Open-Meteo.com</a>{" "}
          (<a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a>), blended
          and verified here.
        </footer>
      </aside>

      <main>
        <ErrorBoundary fallback={<p className="map-off muted">The map couldn't be drawn. The list still works.</p>}>
          <SnowMap hub={hub} sites={reachable} metric={metric} selected={selected} onSelect={setSelected} />
        </ErrorBoundary>
      </main>
    </div>
  );
}

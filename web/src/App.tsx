import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import SnowMap from "./components/SnowMap";
import SiteDetail from "./components/SiteDetail";
import { METRICS, colorFor, rankValue } from "./metrics";
import { applyLive, fetchLive, freshness, type Live } from "./live";
import { next72, usable, type ForecastIndex } from "./forecast";
import type { Hub, Meta, MetricKey, Reachable, Station } from "./types";

// State lives in the URL so any view can be shared: ?from=boise&hours=3&metric=pctMed&site=637:ID:SNTL
const params = new URLSearchParams(location.search);
const isMetric = (m: string | null): m is MetricKey => m != null && Object.prototype.hasOwnProperty.call(METRICS, m);
const localDate = (d = new Date()) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

export default function App() {
  const [stations, setStations] = useState<Station[]>([]);
  const [hubs, setHubs] = useState<Hub[]>([]);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [forecast, setForecast] = useState<ForecastIndex | null>(null);
  const [error, setError] = useState(false);
  const [hubId, setHubId] = useState(params.get("from") ?? "boise");
  const [hours, setHours] = useState(Number(params.get("hours") ?? 4));
  const [metric, setMetric] = useState<MetricKey>(isMetric(params.get("metric")) ? (params.get("metric") as MetricKey) : "depth");
  const [selected, setSelected] = useState<string | null>(params.get("site"));
  const [live, setLive] = useState<Record<string, Live>>({});
  const [failed, setFailed] = useState<Set<string>>(new Set()); // triplets whose last fetch failed
  const [pending, setPending] = useState(0); // live requests in flight
  const [now, setNow] = useState(Date.now());
  const [refreshTick, setRefreshTick] = useState(0); // bumps on Refresh so the open site re-fetches its forecast
  const requested = useRef(new Set<string>()); // triplets fetched or in flight, so range changes only fetch new ones

  useEffect(() => {
    const get = (f: string) => fetch(`./data/${f}`).then((r) => (r.ok ? r.json() : Promise.reject(f)));
    Promise.all([get("stations.json"), get("hubs.json"), get("meta.json")])
      .then(([s, h, m]) => { setStations(s); setHubs(h); setMeta(m); })
      .catch(() => setError(true));
    // The forecast is optional: if it's missing, the map works as before.
    get("forecast.json").then(setForecast).catch(() => setForecast(null));
  }, []);

  useEffect(() => {
    const p = new URLSearchParams({ from: hubId, hours: String(hours), metric });
    if (selected) p.set("site", selected);
    history.replaceState(null, "", `?${p}`);
  }, [hubId, hours, metric, selected]);

  // Keep the "updated X ago" label current.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(id);
  }, []);

  const hub = hubs.find((h) => h.id === hubId) ?? hubs[0];
  const inRange = useMemo(
    () => (hub ? stations.filter((s) => hub.drive[s.t] != null && hub.drive[s.t] <= hours).map((s) => s.t) : []),
    [stations, hub, hours],
  );

  const loadLive = useCallback(async (triplets: string[]) => {
    if (!triplets.length) return;
    triplets.forEach((t) => requested.current.add(t));
    setPending((n) => n + 1);
    const { data, failed: bad } = await fetchLive(triplets);
    bad.forEach((t) => requested.current.delete(t)); // let a later range change or Retry try again
    setLive((prev) => ({ ...prev, ...data }));
    setFailed((prev) => {
      const next = new Set(prev);
      triplets.forEach((t) => next.delete(t));
      bad.forEach((t) => next.add(t));
      return next;
    });
    setPending((n) => n - 1);
    setNow(Date.now());
  }, []);

  // Pull live hourly readings for stations that come into range (on open, and when the hub or drive time changes).
  // Debounced so dragging the slider sends one request, not one per step.
  useEffect(() => {
    const id = setTimeout(() => loadLive(inRange.filter((t) => !requested.current.has(t))), 400);
    return () => clearTimeout(id);
  }, [inRange, loadLive]);

  const today = localDate(new Date(now)); // advances past midnight with the label's clock
  // The forecast window starts at the next whole hour, so the ranking only needs to change hourly.
  const fcHour = Math.ceil(now / 3_600_000);
  const merged = useMemo(
    () =>
      stations.map((s) => {
        const site = usable(forecast) ? forecast.sites[s.t] : undefined;
        return { ...applyLive(s, live[s.t], today), fcst3: site ? next72(site, fcHour * 3_600_000) : null };
      }),
    [stations, live, today, forecast, fcHour],
  );

  const reachable: Reachable[] = useMemo(() => {
    if (!hub) return [];
    return merged
      .filter((s) => hub.drive[s.t] != null && hub.drive[s.t] <= hours)
      .map((s) => ({ ...s, hrs: hub.drive[s.t] }))
      .sort((a, b) => rankValue(metric, b) - rankValue(metric, a) || a.hrs - b.hrs);
  }, [merged, hub, hours, metric]);
  const sel = reachable.find((s) => s.t === selected) ?? null;

  // The oldest live fetch among stations in range is what the label can honestly claim.
  const liveTimes = inRange.map((t) => live[t]?.fetched).filter((v): v is number => v != null);
  const liveAt = liveTimes.length ? Math.min(...liveTimes) : null;
  const snapAt = meta ? Date.parse(meta.built) : null;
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
                loadLive(inRange);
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
            <select value={hubId} onChange={(e) => { setHubId(e.target.value); setSelected(null); }}>
              {hubs.map((h) => <option key={h.id} value={h.id}>{h.name}</option>)}
            </select>
          </label>
          <label>
            Max drive: <strong>{hours} hr</strong>
            <input type="range" min={1} max={8} step={0.5} value={hours} onChange={(e) => setHours(Number(e.target.value))} />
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
            {metric === "fcst3" && !usable(forecast) && " The forecast isn't available right now; check back after the next update."}
          </p>
        </div>

        {sel ? (
          <SiteDetail site={sel} forecast={forecast} refreshTick={refreshTick} onClose={() => setSelected(null)} />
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
          closures before you go. Faded dots haven't reported in 2+ days. Forecast:{" "}
          <a href="https://open-meteo.com/" target="_blank" rel="noreferrer">Weather data by Open-Meteo.com</a>{" "}
          (<a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer">CC BY 4.0</a>), blended
          and verified here.
        </footer>
      </aside>

      <main>
        <SnowMap hub={hub} sites={reachable} metric={metric} selected={selected} onSelect={setSelected} />
      </main>
    </div>
  );
}

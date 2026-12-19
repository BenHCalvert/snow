// Confused-client review: deterministic fixtures for every network route the page uses, so browser runs against
// `vite preview` never touch NRCS, Open-Meteo, OpenFreeMap or AWS.
import { readFileSync } from "node:fs";

const root = new URL("../../", import.meta.url);
const read = (p) => JSON.parse(readFileSync(new URL(p, root), "utf8"));

const hubsRaw = read("pipeline/hubs.json");
const drive = read("pipeline/data/drive_times.json");
// A station the forecast lists as failed (fixture forecast.json `failed`), placed in range of Boise.
drive.boise["999:ID:SNTL"] = 2.0;

const hash = (s) => [...s].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7);
const triplets = [...new Set(Object.values(drive).flatMap((d) => Object.keys(d)))].sort();
export const STATIONS = triplets.map((t) => {
  const h = hash(t);
  const [num, st] = t.split(":");
  const known = { "490:ID:SNTL": [43.87, -114.71, "Galena Summit"], "978:ID:SNTL": [44.3, -115.9, "Bogus-ish Basin"] }[t];
  return {
    t,
    name: known?.[2] ?? `Station ${num} ${st}`,
    st,
    elev: 5000 + (h % 4000),
    lat: known?.[0] ?? 38 + (h % 1000) / 100,
    lon: known?.[1] ?? -120 + ((h >> 10) % 1400) / 100,
    depth: 20 + (h % 60),
    dDepth3: (h % 9) - 2,
    dDepth7: (h % 13) - 3,
    swe: 5 + (h % 20),
    dSwe7: 1,
    pctMed: 60 + (h % 80),
    tmax3: 30,
    tmin3: 10,
    asof: "2026-12-18",
    stale: false,
  };
});
export const HUBS = hubsRaw.map((h) => ({ ...h, drive: drive[h.id] ?? {} }));
export const META = (built) => ({ built, wy: 2027, stations: STATIONS.length, reporting: STATIONS.length });
export const SERIES = (t) => ({
  t,
  name: t,
  wy: 2027,
  cur: { swe: Array.from({ length: 80 }, (_, i) => i / 10), depth: Array.from({ length: 80 }, (_, i) => i / 3) },
  prev: { swe: Array.from({ length: 365 }, (_, i) => i / 12), depth: Array.from({ length: 365 }, () => 10) },
  median: { swe: Array.from({ length: 365 }, (_, i) => i / 11) },
});
export const FORECAST = read("web/src/test/fixtures/forecast.json");
const D490 = read("web/src/test/fixtures/490_ID.json");
export const DETAIL = (t) => ({ ...D490, t });

const pad = (n) => String(n).padStart(2, "0");
const stamp = (ms) => {
  const d = new Date(ms);
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:00`;
};

/** NRCS AWDB hourly response for the triplets in `url`; readings end at `nowMs` (station clock = UTC here).
 *  `depthFor(t)` lets a test give one station a recognizable depth. */
export function nrcsBody(url, nowMs, depthFor = (t) => 40 + (hash(t) % 30)) {
  const q = new URL(url).searchParams;
  const ts = (q.get("stationTriplets") ?? "").split(",").filter(Boolean);
  const end = Math.floor(nowMs / 3600_000) * 3600_000;
  const hours = Array.from({ length: 96 }, (_, i) => end - (95 - i) * 3600_000);
  return ts.map((t) => ({
    stationTriplet: t,
    data: [
      { stationElement: { elementCode: "SNWD" }, values: hours.map((h, i) => ({ date: stamp(h), value: depthFor(t) + Math.floor(i / 24) })) },
      { stationElement: { elementCode: "WTEQ" }, values: hours.map((h) => ({ date: stamp(h), value: 10.2 })) },
    ],
  }));
}

/** An Open-Meteo forecast response for the models named in `url`, 9 days hourly from yesterday 00Z. */
export function openMeteoBody(url, nowMs, snowy = 0.05) {
  const q = new URL(url).searchParams;
  const models = (q.get("models") ?? "").split(",").filter(Boolean);
  const day0 = Math.floor(nowMs / 86_400_000) * 86_400_000 - 86_400_000;
  const n = 9 * 24;
  const time = Array.from({ length: n }, (_, i) => new Date(day0 + i * 3600_000).toISOString().slice(0, 16));
  const hourly = { time };
  for (const m of models) {
    const cover = m === "ncep_hrrr_conus" ? 72 : m === "ncep_rrfs_conus" ? 96 : n;
    const v = (x) => Array.from({ length: n }, (_, i) => (i < cover ? x : null));
    hourly[`precipitation_${m}`] = v(snowy);
    hourly[`temperature_2m_${m}`] = v(22);
    hourly[`wind_speed_10m_${m}`] = v(12);
    hourly[`wind_gusts_10m_${m}`] = v(25);
    hourly[`wind_direction_10m_${m}`] = v(270);
  }
  return { latitude: Number(q.get("latitude")), longitude: Number(q.get("longitude")), utc_offset_seconds: 0, hourly };
}

export const STYLE = { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#eef" } }] };

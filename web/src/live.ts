import type { Station } from "./types";

// Live hourly readings straight from the NRCS AWDB API, which allows cross-origin requests.
// The 3-hourly snapshot only has daily values, so during a storm it lags by up to a day.
const API = "https://wcc.sc.egov.usda.gov/awdbRestApi/services/v1/data";
const BATCH = 40; // stations per request, keeps the URL short
const PARALLEL = 4;
const TIMEOUT_MS = 20_000;
const HOUR = 3600_000;
/** Each end of a change is the median of the valid readings in this window, to damp single-hour sensor spikes. */
const SMOOTH_HOURS = 3;
/** A station whose last reading is this far behind the newest one in the response gets no 24-hr/3-day change,
 *  so an old storm can't rank as new snow. Covers the 1-2 hour spread between western time zones. */
const MAX_LAG_HOURS = 6;

export type Live = {
  depth: number | null;
  swe: number | null;
  dDepth24: number | null;
  dDepth3: number | null;
  /** Latest reading, in the station's local standard time: "2026-12-12 18:00". */
  at: string | null;
  /** When the browser fetched it (ms since epoch). */
  fetched: number;
};

type Point = { date: string; value?: number | null };
type ApiStation = { stationTriplet: string; data?: { stationElement: { elementCode: string }; values?: Point[] }[] };

const stamps = new Map<string, number>();
/** NRCS hourly timestamps carry no time zone; treat them as naive and do arithmetic in UTC. Every station in a
 *  response shares the same few hundred stamps, so each is parsed once (perf O11). */
export const parseStamp = (s: string) => {
  let t = stamps.get(s);
  if (t === undefined) {
    if (stamps.size > 10_000) stamps.clear();
    t = Date.parse(`${s.replace(" ", "T")}:00Z`);
    stamps.set(s, t);
  }
  return t;
};

const median = (xs: number[]) => {
  const a = [...xs].sort((p, q) => p - q);
  const m = a.length >> 1;
  return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2;
};

/** Smoothed value ending at `t`: median of valid readings in (t - SMOOTH_HOURS, t]. */
export function valueAt(series: [number, number][], t: number): number | null {
  const win = series.filter(([ts]) => ts <= t && ts > t - SMOOTH_HOURS * HOUR).map(([, v]) => v);
  return win.length ? median(win) : null;
}

const round1 = (v: number) => Math.round(v * 10) / 10;
const lastStamp = (pts: Point[]) =>
  pts.reduce((m, p) => (typeof p.value === "number" ? Math.max(m, parseStamp(p.date)) : m), -Infinity);

/**
 * Turn one station's hourly values into the numbers the app shows. Pure, so it's unit-tested.
 * `newest` is the latest reading time across all stations fetched; changes are dropped for stations lagging it.
 */
export function summarize(depthPts: Point[], swePts: Point[], fetched: number, newest = -Infinity): Live {
  // Depth and SWE can't be below zero: a negative reading is a sensor fault and counts as missing, as in the
  // pipeline's snapshot (ruling M7).
  const clean = (pts: Point[]) =>
    pts.filter((p) => typeof p.value === "number" && Number.isFinite(p.value) && p.value >= 0).map((p) => [parseStamp(p.date), p.value as number] as [number, number])
      .sort((a, b) => a[0] - b[0]);
  const dep = clean(depthPts);
  const swe = clean(swePts);
  const lastD = dep.length ? dep[dep.length - 1][0] : undefined;
  const lastS = swe.length ? swe[swe.length - 1][0] : undefined;
  const now = lastD == null ? null : valueAt(dep, lastD);
  const current = lastD != null && lastD >= newest - MAX_LAG_HOURS * HOUR;
  const change = (hrs: number) => {
    if (lastD == null || now == null || !current) return null;
    const past = valueAt(dep, lastD - hrs * HOUR);
    return past == null ? null : round1(now - past);
  };
  const latest = Math.max(lastD ?? -Infinity, lastS ?? -Infinity);
  return {
    depth: now == null ? null : Math.round(now),
    swe: lastS == null ? null : round1(valueAt(swe, lastS)!),
    dDepth24: change(24),
    dDepth3: change(72),
    at: Number.isFinite(latest) ? new Date(latest).toISOString().slice(0, 16).replace("T", " ") : null,
    fetched,
  };
}

/** Overlay live readings on a snapshot station, unless the snapshot is newer. Missing live values keep snapshot ones.
 *  `today` is the station's own date (see stationDay). A snapshot dated more than a day past it can't be right: it
 *  never holds back live readings and is never shown as current (H2-6). */
export function applyLive(s: Station, l: Live | undefined, today: string): Station {
  const future = s.asof != null && daysBetween(today, s.asof) > 1;
  const snap = future ? { ...s, stale: true } : s;
  const day = l?.at?.slice(0, 10);
  if (!l || !day || (!future && s.asof != null && day < s.asof)) return snap;
  // % of normal: the snapshot gives today's median implicitly (swe / pctMed), so rescale it.
  // Without a usable median, a changed SWE makes the old percentage wrong, so drop it.
  let pctMed = s.pctMed;
  if (l.swe != null && s.swe != null && s.swe > 0 && s.pctMed != null && s.pctMed > 0) {
    pctMed = Math.round((100 * l.swe) / ((100 * s.swe) / s.pctMed));
  } else if (l.swe != null && l.swe !== s.swe) {
    pctMed = null;
  }
  return {
    ...s,
    depth: l.depth ?? s.depth,
    swe: l.swe ?? s.swe,
    pctMed,
    dDepth3: l.dDepth3 ?? s.dDepth3,
    dDepth24: l.dDepth24,
    at: l.at,
    asof: day,
    stale: daysBetween(day, today) > 2,
  };
}

const daysBetween = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / (24 * HOUR));

/** A station's standard-time UTC offset in hours, as the pipeline works it out (pipeline/metrics.py std_offset_hours).
 *  SNOTEL reports in local standard time all year. */
export function stdOffsetHours(st: string, lat: number, lon: number): number {
  if (st === "ID") return lat >= 45.5 ? -8 : -7; // north of the Salmon River keeps Pacific time (approximate line)
  if (st === "OR" && lon > -117.6 && lat < 44.6) return -7; // Malheur County is on Mountain time
  return ["WA", "OR", "CA", "NV"].includes(st) ? -8 : -7;
}

/** The date at `nowMs` in a station's own standard time ("2026-12-12"), so "more than 2 days" is counted in the
 *  station's days, as the pipeline counts it (C37, SA2-4). */
export const stationDay = (nowMs: number, offsetHours: number) => new Date(nowMs + offsetHours * HOUR).toISOString().slice(0, 10);

const ymd = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

export type LiveResult = { data: Record<string, Live>; failed: string[] };

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v != null;

/** The response shape `fetchLive` relies on (T8). Anything else is treated as a failed batch. */
function isStations(body: unknown): body is ApiStation[] {
  return (
    Array.isArray(body) &&
    body.every(
      (st) =>
        isObj(st) &&
        typeof st.stationTriplet === "string" &&
        (st.data == null ||
          (Array.isArray(st.data) &&
            st.data.every(
              (d) =>
                isObj(d) &&
                isObj(d.stationElement) &&
                typeof d.stationElement.elementCode === "string" &&
                (d.values == null || (Array.isArray(d.values) && d.values.every((p) => isObj(p) && typeof p.date === "string")))
            )))
    )
  );
}

/** Fetch the last ~4 days of hourly depth and SWE for these stations. Never rejects: failed stations are listed. */
export async function fetchLive(triplets: string[], now = new Date()): Promise<LiveResult> {
  const begin = `${ymd(new Date(now.getTime() - 4 * 24 * HOUR))} 00:00`;
  const end = `${ymd(new Date(now.getTime() + 24 * HOUR))} 23:00`; // station clocks may be ahead of ours
  const batches: string[][] = [];
  for (let i = 0; i < triplets.length; i += BATCH) batches.push(triplets.slice(i, i + BATCH));

  const raw: ApiStation[] = [];
  const failed: string[] = [];
  const run = async (b: string[]) => {
    const q = new URLSearchParams({ stationTriplets: b.join(","), elements: "SNWD,WTEQ", duration: "HOURLY", beginDate: begin, endDate: end });
    try {
      const r = await fetch(`${API}?${q}`, { signal: AbortSignal.timeout(TIMEOUT_MS) });
      if (!r.ok) throw new Error(String(r.status));
      const body: unknown = await r.json();
      if (!isStations(body)) throw new Error("unexpected response shape");
      raw.push(...body);
    } catch {
      failed.push(...b);
    }
  };
  const queue = [...batches];
  await Promise.all(Array.from({ length: Math.min(PARALLEL, queue.length) }, async () => {
    while (queue.length) await run(queue.shift()!);
  }));

  const fetched = Date.now();
  // Only readings inside the window asked for count: an unparseable or far-future stamp from one station must not
  // become the "newest" reading that every other station is judged lagging against.
  const last = parseStamp(end);
  const el = (st: ApiStation, code: string) =>
    (st.data?.find((d) => d.stationElement.elementCode === code)?.values ?? []).filter((p) => {
      const ts = parseStamp(p.date);
      return Number.isFinite(ts) && ts <= last;
    });
  const pts = raw.map((st) => ({ t: st.stationTriplet, dep: el(st, "SNWD"), swe: el(st, "WTEQ") }));
  const newest = pts.reduce((m, p) => Math.max(m, lastStamp(p.dep)), -Infinity);
  const data: Record<string, Live> = {};
  for (const p of pts) data[p.t] = summarize(p.dep, p.swe, fetched, newest);
  return { data, failed };
}

/** "just now", "12 min ago", "3 hr ago", "2 days ago". */
export function ago(ms: number, now = Date.now()): string {
  const min = Math.floor((now - ms) / 60_000);
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  const hr = Math.floor(min / 60);
  if (hr < 48) return `${hr} hr ago`;
  return `${Math.floor(hr / 24)} days ago`;
}

export type Freshness = {
  /** Visible label; includes the ticking "X ago". */
  text: string;
  tone: "live" | "muted" | "warn";
  /** Short status for screen readers; changes only when the state does, not every minute. */
  status: string;
  retry: boolean;
};

/** What the header says about how current the data is. Pure, so it's unit-tested. */
export function freshness(o: {
  loading: boolean; inRange: number; failedInRange: number; liveAt: number | null; snapAt: number | null; now: number;
}): Freshness {
  const snap = o.snapAt == null ? "" : `snapshot from ${ago(o.snapAt, o.now)}`;
  if (o.loading) return { text: "Getting live readings…", tone: "muted", status: "Getting live readings", retry: false };
  if (o.failedInRange > 0 && o.failedInRange >= o.inRange) {
    const showing = o.liveAt != null ? `readings from ${ago(o.liveAt, o.now)}` : snap || "the snapshot";
    return { text: `Couldn't reach NRCS. Showing ${showing}.`, tone: "warn", status: "Couldn't reach NRCS for live readings", retry: true };
  }
  if (o.failedInRange > 0) {
    const ok = o.inRange - o.failedInRange;
    return {
      text: `Live readings for ${ok} of ${o.inRange} sites · NRCS didn't answer for the rest`,
      tone: "warn", status: `Live readings loaded for ${ok} of ${o.inRange} sites`, retry: true,
    };
  }
  if (o.liveAt != null) {
    return { text: `Live hourly readings · updated ${ago(o.liveAt, o.now)}`, tone: "live", status: "Live readings loaded", retry: false };
  }
  return { text: snap ? `Snapshot · updated ${ago(o.snapAt!, o.now)}` : "", tone: "muted", status: "", retry: false };
}

export type Station = {
  t: string; // triplet, e.g. "637:ID:SNTL"
  name: string;
  st: string;
  elev: number;
  lat: number;
  lon: number;
  depth: number | null;
  dDepth3: number | null;
  dDepth7: number | null;
  swe: number | null;
  dSwe7: number | null;
  pctMed: number | null;
  tmax3: number | null;
  tmin3: number | null;
  asof: string | null;
  stale: boolean;
  /** Only present after live hourly readings load. */
  dDepth24?: number | null;
  /** Latest hourly reading, station local time ("2026-12-12 18:00"). Only present after live readings load. */
  at?: string | null;
  /** Forecast new snow over the next 72 hours (multi-model blend). Only for stations the forecast covers. */
  fcst3?: number | null;
};

export type Hub = { id: string; name: string; lat: number; lon: number; drive: Record<string, number> };

export type Meta = { built: string; wy: number; stations: number; reporting: number };

export type Series = {
  t: string;
  name: string;
  wy: number;
  cur: { swe: (number | null)[]; depth: (number | null)[] };
  prev: { swe: (number | null)[]; depth: (number | null)[] };
  median: { swe: (number | null)[] };
};

export type MetricKey = "depth" | "dDepth24" | "dDepth3" | "pctMed" | "fcst3";

/** A station plus its drive time from the selected hub. */
export type Reachable = Station & { hrs: number };

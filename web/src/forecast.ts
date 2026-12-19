// The multi-model snow forecast: types for the engine's JSON, and the small pure helpers the UI needs.
// The blending itself lives in the Rust engine (engine/), run here as WebAssembly (see engine.ts).
import type { Engine } from "./engine";

export type ModelMeta = { id: string; label: string; about: string };
export type Graded = { from: string; to: string; days: number };
export type Agreement = "high" | "medium" | "low";
export type Call = "Rain risk" | "Powder" | "Dense" | "Crust risk" | "Stayed cold" | "Light snow" | "No new snow";

export type IndexSite = {
  f3: number | null;
  lo3: number | null;
  hi3: number | null;
  /** Epoch seconds: `s[i]` is the blended snow (inches) in the hour ending at h0 + i hours. */
  h0: number;
  s: (number | null)[];
  top: string | null;
};
export type PooledRow = { id: string; n: number; mae: number | null; bias: number | null; n3: number; mae3: number | null; top_at: number };
export type BlendScore = {
  n: number;
  mae: number;
  models: { id: string; n: number; mae: number; coverage: number }[];
  best: string | null;
  best_mae: number | null;
  gain: number | null;
};
export type ForecastIndex = {
  status: "ok" | "stale" | "unavailable";
  reason?: string;
  staleReason?: string;
  built: string;
  attribution: string;
  models?: ModelMeta[];
  window?: Graded | null;
  skill?: { stations: number; models: PooledRow[]; blend: BlendScore | null };
  sites?: Record<string, IndexSite>;
  failed?: Record<string, string>;
  warnings?: Record<string, string>;
};

export type ModelDay = { snow: number; precip: number; tmax?: number; tmin?: number; wind?: number; gust?: number };
/** Blended wind for a day: mph; `dir` is where it blows from, in degrees. */
export type WindDay = { mean: number; max: number; gust: number | null; dir: number | null };
export type Day = {
  date: string;
  lead: number;
  snow: number | null;
  lo: number | null;
  hi: number | null;
  precip: number | null;
  rain: number | null;
  tmax: number | null;
  tmin: number | null;
  ratio: number | null;
  agree: Agreement | null;
  call: Call | null;
  tags: string[];
  wind?: WindDay | null;
  m: Record<string, ModelDay>;
  /** Effective weight of each model used this day (sums to 1). A model missing here isn't used this day. */
  w?: Record<string, number>;
};
export type Window = { from: number; hours: number; snow: number; lo: number; hi: number };
export type Blend = { at: number; days: Day[]; next72: Window | null; h0: number; hourly: (number | null)[]; used: string[] };
export type Hourly = { t0: number; m: Record<string, { p: (number | null)[]; t: (number | null)[] }> };
export type Params = { w: Record<string, number>[]; k: Record<string, number>[]; dt: Record<string, number> };
export type Context = { offset: number; prev?: { precip: number | null; tmax: number | null; tmin: number | null } | null; recent?: number | null };
export type BoardRow = {
  id: string;
  n: number;
  mae: number | null;
  bias: number | null;
  tmax_bias: number | null;
  tmin_bias: number | null;
  n3: number;
  mae3: number | null;
  /** Effective weight tomorrow / on day 3; null when the model isn't used that day. */
  w1: number | null;
  w3: number | null;
};
export type Detail = {
  t: string;
  name: string;
  built: number;
  ctx: Context;
  params: Params;
  hourly: Hourly;
  blend: Blend;
  board: BoardRow[];
  graded: Graded | null;
};

const HOUR = 3600;

/** A usable forecast index: fresh, or a recent one republished because Open-Meteo was down. */
export const usable = (i: ForecastIndex | null): i is ForecastIndex & { sites: Record<string, IndexSite> } =>
  i != null && (i.status === "ok" || i.status === "stale") && i.sites != null;

/** A site record the page can read: an hourly array and a start time. Anything else (an older schema, a corrupted
 *  last-good file) means the station has no forecast, so one bad record can't take the page down (H2-1, T12). */
export const siteUsable = (site: unknown): site is IndexSite =>
  typeof site === "object" && site != null && Array.isArray((site as IndexSite).s) && Number.isFinite((site as IndexSite).h0);

/** The station's record in a usable index, or undefined when it has none or the record can't be read. */
export const siteOf = (i: ForecastIndex | null, t: string): IndexSite | undefined => {
  const site = usable(i) && Object.prototype.hasOwnProperty.call(i.sites, t) ? i.sites[t] : undefined;
  return siteUsable(site) ? site : undefined;
};

/**
 * New snow over the next 72 hours from `nowMs`, from a station's hourly blend. The page sums from its own
 * clock, so the ranking stays right when the scheduled build is hours old. Null if over 10% of the hours are
 * missing (the build is too old, or no model covers them).
 */
export function next72(site: IndexSite, nowMs: number): number | null {
  if (!siteUsable(site)) return null;
  const now = Math.ceil(nowMs / 1000 / HOUR) * HOUR; // next whole hour, like the engine
  let sum = 0;
  let have = 0;
  for (let h = 0; h < 72; h++) {
    const i = Math.round((now + h * HOUR - (site.h0 - HOUR)) / HOUR);
    const v = i >= 0 ? site.s[i] : undefined;
    if (typeof v === "number" && Number.isFinite(v)) {
      sum += v;
      have++;
    }
  }
  return have >= 65 ? Math.round(sum * 10) / 10 : null;
}

export const FORECAST_API = "https://api.open-meteo.com/v1/forecast";

/** The same request the scheduled job makes, for one station. Elevation in meters downscales temperature. */
export function openMeteoUrl(s: { lat: number; lon: number; elev: number }, models: string[]): string {
  const q = new URLSearchParams({
    latitude: s.lat.toFixed(4),
    longitude: s.lon.toFixed(4),
    elevation: String(Math.round(s.elev * 0.3048)),
    hourly: "precipitation,temperature_2m,wind_speed_10m,wind_gusts_10m,wind_direction_10m",
    wind_speed_unit: "mph",
    models: models.join(","),
    past_days: "1",
    forecast_days: "8",
    temperature_unit: "fahrenheit",
    precipitation_unit: "inch",
    timezone: "GMT",
  });
  return `${FORECAST_API}?${q}`;
}

/** Longest upstream error text shown to the user (T11). */
export const MAX_REASON = 200;

/** A failed Open-Meteo request. `retryAfterMs` is the wait the server asked for, when it said so (and CORS lets the
 *  page read the header). */
export class OpenMeteoError extends Error {
  constructor(message: string, readonly retryAfterMs: number | null = null) {
    super(message);
  }
}

/** Longest wait a Retry-After header is honored for, so a bogus header can't switch Refresh off for the session. */
const MAX_RETRY_AFTER_MS = 3600_000;

/** Retry-After as milliseconds (seconds, or an HTTP date), or null when missing or unreadable. */
export function retryAfterMs(header: string | null, nowMs = Date.now()): number | null {
  if (!header?.trim()) return null;
  const secs = Number(header);
  const ms = Number.isFinite(secs) ? secs * 1000 : Date.parse(header) - nowMs;
  return Number.isFinite(ms) && ms > 0 ? Math.min(ms, MAX_RETRY_AFTER_MS) : null;
}

const abortError = () => new DOMException("The request was cancelled.", "AbortError");

/** Fetch the latest run as raw JSON text (the engine parses it). Rejects with a readable reason of at most
 *  MAX_REASON characters (an OpenMeteoError for an HTTP error), after `timeoutMs`, or when `signal` aborts. A
 *  signal that is already aborted sends nothing (CC2-5). */
export async function fetchOpenMeteo(url: string, timeoutMs = 20_000, signal?: AbortSignal): Promise<string> {
  if (signal?.aborted) throw abortError();
  const ctl = new AbortController();
  const abort = () => ctl.abort();
  signal?.addEventListener("abort", abort);
  const timer = setTimeout(abort, timeoutMs);
  try {
    const r = await fetch(url, { signal: ctl.signal });
    const text = await r.text();
    if (!r.ok) {
      let reason = `HTTP ${r.status}`;
      try {
        const given = (JSON.parse(text) as { reason?: unknown } | null)?.reason;
        if (typeof given === "string" && given.trim()) reason = given;
      } catch {
        /* not JSON */
      }
      throw new OpenMeteoError(clip(reason), retryAfterMs(r.headers.get("Retry-After")));
    }
    return text;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}

/** How far Open-Meteo's grid point may be from the station before the answer counts as another place's (ruling L5). */
export const PLACE_TOLERANCE_DEG = 0.5;

/** Whether an Open-Meteo answer is for this station. Open-Meteo echoes the grid point it used; like the pipeline
 *  (openmeteo.same_place), an answer without coordinates can't be checked and passes, and text that isn't JSON is
 *  left for the engine to reject. */
export function samePlace(raw: string, s: { lat: number; lon: number }): boolean {
  let body: unknown;
  try {
    body = JSON.parse(raw);
  } catch {
    return true;
  }
  if (typeof body !== "object" || body == null || Array.isArray(body)) return true;
  const { latitude: lat, longitude: lon } = body as { latitude?: unknown; longitude?: unknown };
  if (typeof lat !== "number" || typeof lon !== "number") return true;
  return Math.abs(lat - s.lat) <= PLACE_TOLERANCE_DEG && Math.abs(lon - s.lon) <= PLACE_TOLERANCE_DEG;
}

/** The engine's hourly input from a raw Open-Meteo answer for station `s`; throws when the answer is for another
 *  place (ruling L5, T10) or the engine can't read it. */
export function readRun(eng: Pick<Engine, "fromOpenMeteo">, raw: string, s: { lat: number; lon: number }, offsetSeconds: number): Hourly {
  if (!samePlace(raw, s)) throw new Error("Open-Meteo answered for another location");
  return eng.fromOpenMeteo(raw, offsetSeconds);
}

/** Upstream text cut to MAX_REASON characters for display. */
export const clip = (s: string) => (s.length > MAX_REASON ? `${s.slice(0, MAX_REASON - 1)}…` : s);

const WD = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/** The station's local date ("2026-12-18") at `nowMs`, from its UTC offset in seconds. */
export const stationToday = (nowMs: number, offsetSeconds: number) => new Date(nowMs + offsetSeconds * 1000).toISOString().slice(0, 10);

/** `date` plus `n` days, as "YYYY-MM-DD". */
export const addDays = (date: string, n: number) => new Date(Date.parse(`${date}T00:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);

/** "Today", "Tomorrow", "Sat 19". With `today` (the station's date now), days are named from it, so the labels stay
 *  right after midnight when the forecast was built the day before; without it, from the build's `lead`. */
export function dayLabel(date: string, lead: number, today?: string): string {
  const ahead = today ? Math.round((Date.parse(`${date}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86_400_000) : lead;
  if (ahead === 0) return "Today";
  if (ahead === 1) return "Tomorrow";
  return shortDay(date);
}

export const shortDay = (date: string) => {
  const [y, m, d] = date.split("-").map(Number);
  return `${WD[new Date(Date.UTC(y, m - 1, d)).getUTCDay()]} ${d}`;
};

/** Inches for display: "0" under half an inch, one decimal under 10, whole above. */
export function inches(v: number | null | undefined): string {
  if (v == null) return "–";
  if (v < 0.5) return '0"';
  return v < 10 ? `${Math.round(v * 10) / 10}"` : `${Math.round(v)}"`;
}

export function range(lo: number | null, hi: number | null): string {
  if (lo == null || hi == null) return "";
  const a = lo < 0.5 ? "0" : inches(lo).replace('"', "");
  return `${a}–${inches(hi)}`;
}

/** "22% wet", "41% dry", "on target". */
export function biasWords(bias: number | null): string {
  if (bias == null) return "–";
  const pct = Math.round((bias - 1) * 100);
  if (Math.abs(pct) < 8) return "on target";
  return pct > 0 ? `${pct}% wet` : `${-pct}% dry`;
}

export const AGREE_WORDS: Record<Agreement, string> = {
  high: "Models agree",
  medium: "Some spread",
  low: "Models disagree",
};

const COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];

/** 8-point compass for a direction in degrees (where the wind blows from). 350° and 10° are both N. */
export function compass(deg: number | null | undefined): string {
  if (deg == null || !Number.isFinite(deg)) return "";
  return COMPASS[Math.round((((deg % 360) + 360) % 360) / 45) % 8];
}

/** "SW 15, gusts 30" (peak sustained and peak gust, mph). */
export function windText(w: WindDay | null | undefined): string {
  if (!w) return "–";
  const dir = compass(w.dir);
  const base = `${dir ? `${dir} ` : ""}${Math.round(w.max)}`;
  return w.gust != null ? `${base}, gusts ${Math.round(w.gust)}` : base;
}

export const NOT_USED = "not used";

/** A model's weight on a day as "35%", or null when it isn't used that day (it doesn't cover the day). */
export function weightOn(day: Day | undefined, id: string): string | null {
  const w = day?.w?.[id];
  return w == null ? null : `${Math.round(w * 100)}%`;
}

export const WIND_LOADING = "Wind loading";

export const labelOf = (models: ModelMeta[] | undefined, id: string) => models?.find((m) => m.id === id)?.label ?? id;

/** Why a "stale" index is stale, in a few words, from the reason the scheduled job published (W5, ruling Q6). The
 *  job republishes the last good build when Open-Meteo fails, but also when the engine fails, the day's call cap is
 *  reached, or the step runs out of time. */
export function staleWhy(reason: string | undefined): string {
  const r = (reason ?? "").toLowerCase();
  if (!r) return "the last update didn't finish";
  if (/^(engine|no station list|forecast step error)/.test(r)) return "the last update couldn't build the forecast";
  if (/call cap/.test(r)) return "the last update reached its daily cap on weather-model calls";
  if (/request limit/.test(r)) return "Open-Meteo's request limit was reached on the last update";
  if (/out of time/.test(r)) return "the last update ran out of time";
  return "Open-Meteo didn't answer the last update";
}

/** Whether the index carries a regional record (stations pooled), which stations without their own record are
 *  weighted by (DECISIONS #14, C11). */
export const hasRegionalRecord = (i: ForecastIndex | null) =>
  Array.isArray(i?.skill?.models) && i.skill.models.some((m) => m.n > 0 && m.mae != null);

/** One plain sentence about which models have verified best at this station. With `regional`, stations with little
 *  or no record of their own are weighted by the record of every station combined, not the hand-set defaults. */
export function boardSummary(board: BoardRow[], models: ModelMeta[] | undefined, graded: Graded | null, regional = false): string {
  const scored = board.filter((r) => r.n > 0 && r.mae != null);
  if (!graded || scored.length < 2) {
    return regional
      ? "No graded history yet at this station, so models are weighted by how they've done across all Idaho stations."
      : "No graded history yet, so models are weighted by their usual strengths.";
  }
  const best = [...scored].sort((a, b) => a.mae! - b.mae!).slice(0, 2).map((r) => labelOf(models, r.id));
  const thin = scored.reduce((n, r) => Math.max(n, r.n), 0) < 12;
  const skewed = scored
    .filter((r) => r.bias != null && Math.abs(r.bias - 1) >= 0.2 && r.n >= 5)
    .sort((a, b) => Math.abs(b.bias! - 1) - Math.abs(a.bias! - 1))
    .slice(0, 2)
    .map((r) => `${labelOf(models, r.id)} runs ${biasWords(r.bias)}`);
  const parts = [`Closest to this gauge lately: ${best.join(" and ")}.`];
  if (skewed.length) parts.push(`${skewed.join(", ")}.`);
  if (thin) parts.push(regional ? "Few wet days so far, so weights lean on the record across all Idaho stations." : "Few wet days so far, so weights stay near the defaults.");
  return parts.join(" ");
}

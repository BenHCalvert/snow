// Loading and checking the site's own published JSON (stations.json, hubs.json, meta.json, forecast files).
// It comes from our pipeline, but one bad upstream record must not blank the page, and a hung request must not
// leave it loading forever.
import type { Hub, Meta, Station } from "./types";

/** Same-origin data files are small; past this the request is given up and the page says so. */
export const DATA_TIMEOUT_MS = 30_000;

/** Fetch JSON, rejecting on an HTTP error, a parse error, an abort through `signal`, or `timeoutMs` elapsing. A signal
 *  that is already aborted sends nothing (CC2-5). */
export function getJson<T = unknown>(url: string, signal?: AbortSignal, timeoutMs = DATA_TIMEOUT_MS): Promise<T> {
  if (signal?.aborted) return Promise.reject(new DOMException("The request was cancelled.", "AbortError"));
  const ctl = new AbortController();
  const abort = () => ctl.abort();
  signal?.addEventListener("abort", abort);
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      ctl.abort();
      reject(new Error(`${url} timed out`));
    }, timeoutMs);
  });
  const load = fetch(url, { signal: ctl.signal }).then((r) => (r.ok ? (r.json() as Promise<T>) : Promise.reject(new Error(`${url}: HTTP ${r.status}`))));
  return Promise.race([load, timeout]).finally(() => {
    clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  });
}

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v != null && !Array.isArray(v);
const inRange = (v: unknown, lim: number): v is number => typeof v === "number" && Number.isFinite(v) && Math.abs(v) <= lim;
const hasPlace = (v: Record<string, unknown>) => inRange(v.lat, 90) && inRange(v.lon, 180);

/** Stations the page can list and MapLibre can place; any other record is skipped, so one bad station can't take
 *  the map or the list down. */
export function validStations(list: unknown[]): Station[] {
  return list.filter(
    (s): s is Station =>
      isObj(s) && typeof s.t === "string" && typeof s.name === "string" && typeof s.st === "string" && inRange(s.elev, 30_000) && hasPlace(s),
  );
}

/** Hubs with a name, a place and a drive-time table. */
export function validHubs(list: unknown[]): Hub[] {
  return list.filter((h): h is Hub => isObj(h) && typeof h.id === "string" && typeof h.name === "string" && hasPlace(h) && isObj(h.drive));
}

export type Snapshot = { stations: Station[]; hubs: Hub[]; meta: Meta };

/** Check the snapshot's top-level shape; throws when it can't be used at all (the page shows its error screen). */
export function checkSnapshot(stations: unknown, hubs: unknown, meta: unknown): Snapshot {
  if (!Array.isArray(stations) || !Array.isArray(hubs) || !isObj(meta)) throw new Error("snapshot has the wrong shape");
  const s = validStations(stations);
  const h = validHubs(hubs);
  if (s.length < stations.length) console.warn(`Skipped ${stations.length - s.length} station(s) with unusable data.`);
  if (!h.length) throw new Error("no usable hubs");
  return { stations: s, hubs: h, meta: meta as Meta };
}

/** Drive-time limits the slider offers. */
export const HOURS = { min: 1, max: 8, step: 0.5, default: 4 };

/** `hours` from the URL: a non-number falls back to the default; a number is clamped to the slider's range and step. */
export function parseHours(raw: string | null): number {
  const n = raw == null || raw.trim() === "" ? NaN : Number(raw);
  if (!Number.isFinite(n)) return HOURS.default;
  const clamped = Math.min(HOURS.max, Math.max(HOURS.min, n));
  return Math.round(clamped / HOURS.step) * HOURS.step;
}

// Upstream good citizen: count the NRCS requests fetchLive sends and how many run at once.
// Stubs global fetch; no real service is called.
import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchLive } from "./live";
import { openMeteoUrl } from "./forecast";

const triplets = (n: number) => Array.from({ length: n }, (_, i) => `${1000 + i}:ID:SNTL`);

function countingFetch(opts: { delayMs?: number; status?: number } = {}) {
  const urls: string[] = [];
  let inflight = 0;
  let maxInflight = 0;
  const f = vi.fn(async (url: string) => {
    urls.push(url);
    inflight++;
    maxInflight = Math.max(maxInflight, inflight);
    await new Promise((r) => setTimeout(r, opts.delayMs ?? 5));
    inflight--;
    const ids = new URL(url).searchParams.get("stationTriplets")!.split(",");
    const status = opts.status ?? 200;
    return new Response(JSON.stringify(ids.map((t) => ({ stationTriplet: t, data: [] }))), { status });
  });
  vi.stubGlobal("fetch", f);
  return { urls, max: () => maxInflight };
}

afterEach(() => vi.unstubAllGlobals());

describe("fetchLive fan-out (P5, P17)", () => {
  it.each([
    [45, 2], // Boise 4 h (default view)
    [105, 3], // Salt Lake City 4 h
    [345, 9], // Salt Lake City 8 h, the largest hub table
  ])("%i stations -> %i requests, at most 4 at once", async (n, want) => {
    const c = countingFetch();
    await fetchLive(triplets(n));
    console.log(`fetchLive(${n}): ${c.urls.length} requests, max ${c.max()} in flight, longest URL ${Math.max(...c.urls.map((u) => u.length))} chars`);
    expect(c.urls.length).toBe(want);
    expect(c.max()).toBeLessThanOrEqual(4);
  });

  it("does not retry by itself when NRCS fails (no retry storm)", async () => {
    const c = countingFetch({ status: 503 });
    const r = await fetchLive(triplets(345));
    expect(c.urls.length).toBe(9);
    expect(r.failed.length).toBe(345);
  });

  it("asks for the same URL all day, so a shared HTTP cache could serve it (if NRCS sent cache headers)", async () => {
    const c = countingFetch();
    await fetchLive(triplets(40), new Date("2026-12-19T08:05:00"));
    await fetchLive(triplets(40), new Date("2026-12-19T20:55:00"));
    expect(c.urls[0]).toBe(c.urls[1]);
  });
});

describe("browser Open-Meteo request weight", () => {
  it("one Refresh with a site open costs 4 Open-Meteo calls (5 variables x 8 models / 10)", () => {
    const models = ["ncep_hrrr_conus", "ncep_rrfs_conus", "ncep_nbm_conus", "ecmwf_ifs025", "ecmwf_aifs025_single",
      "gfs_seamless", "icon_seamless", "gem_seamless"];
    const q = new URL(openMeteoUrl({ lat: 43.87, lon: -114.71, elev: 8790 }, models)).searchParams;
    const vars = q.get("hourly")!.split(",").length * q.get("models")!.split(",").length;
    const days = Number(q.get("past_days")) + Number(q.get("forecast_days"));
    const weight = Math.max(1, vars / 10) * Math.max(1, days / 14);
    console.log(`browser Open-Meteo request weight: ${weight}`);
    expect(weight).toBe(4);
  });
});

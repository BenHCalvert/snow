// Perf review only (not run by `npm test`): main-thread cost of the browser's hot paths on realistic sizes.
//   BENCH_HOURLY=<one real NRCS hourly response, 40 stations> BENCH_STATIONS=<built stations.json>
//   BENCH_FORECAST=<built forecast.json> npx vitest bench --run bench/client.bench.ts
import { readFileSync } from "node:fs";
import { bench, describe } from "vitest";
import { applyLive, fetchLive, type Live } from "../src/live";
import { next72, type ForecastIndex } from "../src/forecast";
import { rankValue } from "../src/metrics";
import type { Station } from "../src/types";

const hourly = JSON.parse(readFileSync(process.env.BENCH_HOURLY!, "utf8")) as { stationTriplet: string }[];
const stations = JSON.parse(readFileSync(process.env.BENCH_STATIONS!, "utf8")) as Station[];
const forecast = JSON.parse(readFileSync(process.env.BENCH_FORECAST!, "utf8")) as ForecastIndex;

// fetch() answers every batch with the real 40-station body, re-keyed to the batch's triplets.
const body = (triplets: string[]) =>
  JSON.stringify(triplets.map((t, i) => ({ ...hourly[i % hourly.length], stationTriplet: t })));
globalThis.fetch = (async (url: string) => {
  const t = new URL(url).searchParams.get("stationTriplets")!.split(",");
  return new Response(body(t), { status: 200 });
}) as typeof fetch;

const slc8 = stations.slice(0, 345).map((s) => s.t); // the largest in-range set (SLC, 8 h)
const boise4 = stations.slice(0, 45).map((s) => s.t); // the default view
const now = new Date("2026-12-19T06:00:00Z");

describe("live readings (fetch mocked; JSON parse + summarize)", () => {
  bench("fetchLive, 45 stations (Boise 4 h)", async () => {
    await fetchLive(boise4, now);
  });
  bench("fetchLive, 345 stations (SLC 8 h)", async () => {
    await fetchLive(slc8, now);
  });
});

describe("App re-render work per live/forecast update (841 stations)", async () => {
  const { data } = await fetchLive(stations.map((s) => s.t), now);
  const live: Record<string, Live> = data;
  // Real sites are keyed by Idaho triplets; reuse the index's hourly series for the first stations.
  const sites = Object.values(forecast.sites ?? {});
  const fc = Object.fromEntries(stations.map((s, i) => [s.t, sites[i % sites.length]]));
  bench("merged + reachable (App.tsx:86-101)", () => {
    const merged = stations.map((s) => ({
      ...applyLive(s, live[s.t], "2026-12-19"),
      fcst3: fc[s.t] ? next72(fc[s.t], now.getTime()) : null,
    }));
    merged
      .map((s) => ({ ...s, hrs: 1 }))
      .sort((a, b) => rankValue("fcst3", b) - rankValue("fcst3", a) || a.hrs - b.hrs);
  });
});

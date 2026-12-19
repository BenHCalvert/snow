// Hostile NRCS and forecast data in the browser (loop-2 review findings H2-1, H2-2, H2-6). No network: fetch is
// stubbed.
import { afterEach, describe, expect, it, vi } from "vitest";
import { applyLive, fetchLive, summarize } from "./live";
import { next72, siteOf, type ForecastIndex, type IndexSite } from "./forecast";
import type { Station } from "./types";

const snap: Station = {
  t: "490:ID:SNTL", name: "Galena Summit", st: "ID", elev: 8790, lat: 43.87, lon: -114.71,
  depth: 40, dDepth3: 1, dDepth7: 2, swe: 10, dSwe7: 0.5, pctMed: 100, tmax3: 30, tmin3: 10,
  asof: "2026-12-18", stale: false,
};
const hours = (from: string, n: number, value: (i: number) => number) =>
  Array.from({ length: n }, (_, i) => {
    const d = new Date(Date.parse(`${from}:00Z`) + i * 3600_000).toISOString().slice(0, 16).replace("T", " ");
    return { date: d, value: value(i) };
  });

afterEach(() => vi.unstubAllGlobals());

describe("Live NRCS values in the browser (ruling M7: negative depth/SWE treated as missing)", () => {
  it("negative live depth and SWE count as missing, so the snapshot's values stay (H2-2)", () => {
    const l = summarize(hours("2026-12-18T00:00", 12, () => -2), hours("2026-12-18T00:00", 12, () => -1), 0);
    const s = applyLive(snap, l, "2026-12-18");
    expect(s.depth).toBe(40);
    expect(s.swe).toBe(10);
    expect(s.pctMed).toBe(100);
  });

  it("negative readings a day ago don't rank a station first for 'New snow (24 hr)' (H2-2)", async () => {
    // 24 hours of a sensor reporting -40" (fault), then real 40" readings: a +80" "new snow" on the map and list.
    const dep = [...hours("2026-12-17T00:00", 24, () => -40), ...hours("2026-12-18T00:00", 12, () => 40)];
    vi.stubGlobal("fetch", vi.fn(async () =>
      new Response(JSON.stringify([{
        stationTriplet: snap.t,
        data: [{ stationElement: { elementCode: "SNWD" }, values: dep }, { stationElement: { elementCode: "WTEQ" }, values: hours("2026-12-18T00:00", 12, () => 10) }],
      }])),
    ));
    const { data } = await fetchLive([snap.t], new Date("2026-12-18T12:00:00Z"));
    const s = applyLive(snap, data[snap.t], "2026-12-18");
    expect(s.depth).toBe(40);
    expect(s.dDepth24, "no 24-hr change from a day of faulted readings").toBeNull();
  });
});

describe("Snapshot dated in the future (T6, F28)", () => {
  it("a far-future asof from NRCS doesn't block live readings (H2-6)", () => {
    const l = summarize(hours("2026-12-18T00:00", 12, () => 55), [], 0);
    const s = applyLive({ ...snap, asof: "2099-01-01", depth: 500 }, l, "2026-12-18");
    expect(s.depth).toBe(55);
    expect(s.asof).toBe("2026-12-18");
    expect(s.stale).toBe(false);
  });

  it("without live readings, a far-future snapshot isn't shown as current (H2-6)", () => {
    expect(applyLive({ ...snap, asof: "2099-01-01" }, undefined, "2026-12-18").stale).toBe(true);
    // A station a day ahead of the viewer (time zones, clocks) is still current.
    expect(applyLive({ ...snap, asof: "2026-12-19" }, undefined, "2026-12-18").stale).toBe(false);
  });
});

describe("forecast.json site records (T12: SF4 bad -> forecast hidden with a message, page keeps working)", () => {
  it("a site record without a usable hourly array has no forecast instead of throwing (H2-1)", () => {
    // next72 runs inside App's `merged` useMemo for every station on every render.
    for (const bad of [{ f3: 1, h0: 1797000000 }, { h0: 0, s: null }, { s: [1, 2] }, null, "x"]) {
      expect(next72(bad as unknown as IndexSite, Date.parse("2026-12-18T12:00:00Z"))).toBeNull();
    }
  });

  it("siteOf skips records the page can't read and keys that aren't stations (H2-1)", () => {
    const h0 = Date.parse("2026-12-18T13:00:00Z") / 1000;
    const good: IndexSite = { f3: 1, lo3: 0, hi3: 2, h0, s: Array(80).fill(0.1), top: null };
    const index = { status: "stale", built: "", attribution: "", sites: { a: good, b: { f3: 3, h0 } } } as unknown as ForecastIndex;
    expect(siteOf(index, "a")).toBe(good);
    expect(siteOf(index, "b")).toBeUndefined();
    expect(siteOf(index, "constructor")).toBeUndefined();
    expect(next72(good, Date.parse("2026-12-18T12:30:00Z"))).toBe(7.2);
    // Strings in the hourly array are not added up as text.
    expect(next72({ ...good, s: Array(80).fill("1") as unknown as number[] }, Date.parse("2026-12-18T12:30:00Z"))).toBeNull();
  });
});

// Loop-2 adversarial review (hostile data source). Each test asserts what the spec asks for, so a failure is a
// confirmed finding. No network: fetch is stubbed.
import { afterEach, describe, expect, it, vi } from "vitest";
import { applyLive, fetchLive, summarize } from "./live";
import { next72, type IndexSite } from "./forecast";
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
  it("a negative live depth or SWE is not shown as the station's reading", () => {
    const l = summarize(hours("2026-12-18T00:00", 12, () => -2), hours("2026-12-18T00:00", 12, () => -1), 0);
    const s = applyLive(snap, l, "2026-12-18");
    expect(s.depth, "negative live depth replaced the snapshot's 40\"").not.toBeLessThan(0);
    expect(s.swe, "negative live SWE replaced the snapshot's 10\"").not.toBeLessThan(0);
    expect(s.pctMed, "negative % of normal").not.toBeLessThan(0);
  });

  it("negative readings a day ago don't rank a station first for 'New snow (24 hr)'", async () => {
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
    expect(s.dDepth24, `published ${s.dDepth24}" of new snow from a sensor fault`).not.toBeGreaterThan(12);
  });
});

describe("Snapshot dated in the future (T6, F28)", () => {
  it("a far-future asof from NRCS doesn't block live readings forever", () => {
    const l = summarize(hours("2026-12-18T00:00", 12, () => 55), [], 0);
    const s = applyLive({ ...snap, asof: "2099-01-01", depth: 500 }, l, "2026-12-18");
    expect(s.depth, "the 2099-dated 500\" snapshot value outranks today's live reading").toBe(55);
  });
});

describe("forecast.json site records (T12: SF4 bad -> forecast hidden with a message, page keeps working)", () => {
  it("a site record without an hourly array doesn't throw", () => {
    // next72 runs inside App's `merged` useMemo for every station on every render (App.tsx:150).
    for (const bad of [{ f3: 1, h0: 1797000000 }, { h0: 0, s: null }]) {
      expect(() => next72(bad as unknown as IndexSite, Date.parse("2026-12-18T12:00:00Z"))).not.toThrow();
    }
  });
});

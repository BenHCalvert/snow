// Review-packet gates for the browser's live NRCS fetch (docs/review-packet/whole-app/packet/gates.md).
import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchLive } from "./live";

afterEach(() => vi.unstubAllGlobals());

const ok = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body)));

describe("fetchLive trust boundary (T8, F26)", () => {
  // G-W13  T8, F26: `fetchLive` "Never rejects" (live.ts:110). A malformed body is a failed batch, not a rejection.
  it.each([
    ["a null station", [null]],
    ["a station without data elements' stationElement", [{ stationTriplet: "1:ID:SNTL", data: [{ values: [] }] }]],
    ["a reading without a date", [{ stationTriplet: "1:ID:SNTL", data: [{ stationElement: { elementCode: "SNWD" }, values: [{ value: 5 }] }] }]],
    ["an object instead of an array", { error: "maintenance" }],
  ])("T8: %s resolves with the batch listed as failed", async (_, body) => {
    vi.stubGlobal("fetch", vi.fn(() => ok(body)));
    const r = await fetchLive(["1:ID:SNTL"]).then((v) => ({ resolved: v }), (e: unknown) => ({ rejected: String(e) }));
    expect(r).toEqual({ resolved: { data: {}, failed: ["1:ID:SNTL"] } });
  });
});

describe("fetchLive load on NRCS (P5)", () => {
  // G-W14  P5: requests = ceil(stations / 40), at most 4 in flight, each with a 20 s timeout signal.
  it("P5: 345 stations (Salt Lake City at 8 h) are 9 requests, never more than 4 at once, each with a timeout", async () => {
    let inFlight = 0;
    let peak = 0;
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      expect(init?.signal).toBeInstanceOf(AbortSignal);
      inFlight++;
      peak = Math.max(peak, inFlight);
      await new Promise((r) => setTimeout(r, 5));
      inFlight--;
      const ts = new URL(url).searchParams.get("stationTriplets")!.split(",");
      return new Response(JSON.stringify(ts.map((t) => ({ stationTriplet: t, data: [] }))));
    });
    vi.stubGlobal("fetch", fetchMock);
    const triplets = Array.from({ length: 345 }, (_, i) => `${i}:UT:SNTL`);
    const { failed } = await fetchLive(triplets);
    expect(failed).toEqual([]);
    expect(fetchMock).toHaveBeenCalledTimes(Math.ceil(345 / 40));
    expect(peak).toBeLessThanOrEqual(4);
  });
});

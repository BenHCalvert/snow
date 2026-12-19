// Pins for thresholds mutation testing showed no test noticed (future-maintainer review M-9; specs P5, F27, T2, T8).
// Each test sits on the boundary, so moving the number either way fails it. The forecast panel's 6-hour auto-refresh
// (P15) is pinned in panel.gates.test.tsx.
import { afterEach, describe, expect, it, vi } from "vitest";
import { HOURS, parseHours } from "./data";
import { fetchLive, parseStamp, summarize } from "./live";
import { METRICS, colorFor } from "./metrics";
import type { Station } from "./types";

const HOUR = 3600_000;

/** Hourly points from `start` ("YYYY-MM-DD HH:00"), one per value. */
function hourly(start: string, values: number[]) {
  const t0 = parseStamp(start);
  return values.map((value, i) => ({ date: new Date(t0 + i * HOUR).toISOString().slice(0, 16).replace("T", " "), value }));
}

describe("Live NRCS readings (P5, F27, T8)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  // F27: "A station whose last reading is this far behind the newest one in the response gets no 24-hr/3-day change".
  it("keeps a station's changes up to 6 hours behind the newest reading, not 7", () => {
    const depth = hourly("2026-12-09 00:00", Array.from({ length: 73 }, (_, i) => 10 + i / 8)); // ends 12-12 00:00
    const last = parseStamp("2026-12-12 00:00");
    expect(summarize(depth, [], 0, last + 6 * HOUR).dDepth24).toBe(3);
    expect(summarize(depth, [], 0, last + 7 * HOUR).dDepth24).toBeNull();
    expect(summarize(depth, [], 0, last + 7 * HOUR).depth).toBe(19); // the reading itself is still shown
  });

  // P5: "20 s timeout each".
  it("gives each NRCS request 20 seconds", async () => {
    const timeout = vi.spyOn(AbortSignal, "timeout");
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("[]"))));
    await fetchLive(["1:ID:SNTL"]);
    expect(timeout).toHaveBeenCalledTimes(1);
    expect(timeout).toHaveBeenCalledWith(20_000);
  });

  // T8: a record without a text triplet fails the batch's shape check, so nothing is filed under a bad key.
  it("rejects a response whose station has no text triplet", async () => {
    for (const stationTriplet of [5, null, undefined]) {
      vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify([{ stationTriplet, data: [] }])))));
      expect(await fetchLive(["1:ID:SNTL"])).toEqual({ data: {}, failed: ["1:ID:SNTL"] });
    }
  });
});

describe("Hours from the URL (T2, ruling Q11)", () => {
  it("rounds to the nearest half hour, not down", () => {
    expect(parseHours("2.8")).toBe(3);
    expect(parseHours("2.7")).toBe(2.5);
    expect(parseHours("2.75")).toBe(3);
    expect(HOURS.step).toBe(0.5);
  });
});

describe("Map colors", () => {
  it("a value on a color stop takes that stop's color", () => {
    const st = (pctMed: number) => ({ pctMed }) as unknown as Station;
    for (const [t, col] of METRICS.pctMed.stops) expect(colorFor("pctMed", st(t)), `${t}%`).toBe(col);
    expect(colorFor("pctMed", st(89))).toBe("#fc8d59");
  });
});

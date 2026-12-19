// Future-maintainer review, loop 2: rules the pipeline applies to NRCS data that the browser's live path doesn't.
// Each test states the pipeline's rule (pipeline/build_data.py) and checks the browser applies the same one.
// They FAIL at 0e1bc12: the browser copy of the validation rules has drifted from the pipeline's.
import { describe, expect, it } from "vitest";
import { applyLive, parseStamp, summarize } from "./live";
import type { Station } from "./types";

const hourly = (start: string, values: number[]) => {
  const t0 = parseStamp(start);
  return values.map((value, i) => ({ date: new Date(t0 + i * 3600_000).toISOString().slice(0, 16).replace("T", " "), value }));
};
const station = (over: Partial<Station> = {}): Station => ({
  t: "1:ID:SNTL", name: "Test", st: "ID", elev: 7000, lat: 44, lon: -115,
  depth: 20, dDepth3: 1, dDepth7: 2, swe: 4, dSwe7: 0.5, pctMed: 80, tmax3: 30, tmin3: 10,
  asof: "2026-12-11", stale: false, ...over,
});

describe("NRCS negative depth/SWE (ruling M7; pipeline/build_data.py NON_NEGATIVE)", () => {
  // build_data.py:107 `NON_NEGATIVE = ("WTEQ", "SNWD")  # ... a negative reading is a sensor fault` -> missing.
  it("a negative live depth is treated as missing, as the snapshot does", () => {
    const l = summarize(hourly("2026-12-12 00:00", Array(10).fill(-4)), hourly("2026-12-12 00:00", Array(10).fill(-1)), 1);
    expect(l.depth).toBeNull();
    expect(l.swe).toBeNull();
  });
  it("so the page never shows a negative depth or % of normal over a good snapshot", () => {
    const l = summarize(hourly("2026-12-12 00:00", Array(10).fill(-4)), hourly("2026-12-12 00:00", Array(10).fill(-1)), 1);
    const s = applyLive(station(), l, "2026-12-12");
    expect(s.depth).toBeGreaterThanOrEqual(0);
    expect(s.pctMed == null || s.pctMed >= 0).toBe(true);
  });
});

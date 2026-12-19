// Spec audit, loop 2: pure helpers. A failing test reproduces a contradiction with the spec item it names.
import { describe, expect, it } from "vitest";
import { parseStamp, summarize } from "./live";

function hourly(start: string, values: number[]) {
  const t0 = parseStamp(start);
  return values.map((value, i) => ({ date: new Date(t0 + i * 3600_000).toISOString().slice(0, 16).replace("T", " "), value }));
}

describe("Ruling M7 (hostile data): NRCS negative depth/SWE is treated as missing", () => {
  // specs.md, rulings: "Same idea for NRCS (negative depth/SWE treated as missing)". build_data.py does this for the
  // daily snapshot (NON_NEGATIVE); the browser's hourly overlay (T8, live.ts) does not.
  it("a sensor reading below zero never becomes the shown depth", () => {
    const depth = hourly("2026-12-10 00:00", [...Array(46).fill(30), -2, -2, -2]);
    const l = summarize(depth, [], 1);
    expect(l.depth).not.toBe(-2);
    expect(l.depth == null || l.depth >= 0).toBe(true);
  });

  it("a below-zero stretch a day ago doesn't become 24-hour new snow", () => {
    // 25 hours of a faulted sensor reading -10", then back to a steady 30". Nothing fell.
    const depth = hourly("2026-12-10 00:00", [...Array(25).fill(-10), ...Array(24).fill(30)]);
    const l = summarize(depth, [], 1);
    expect(l.dDepth24).not.toBe(40);
  });

  it("negative SWE never becomes the shown SWE", () => {
    const swe = hourly("2026-12-10 00:00", [...Array(46).fill(4), -0.5, -0.5, -0.5]);
    const l = summarize(hourly("2026-12-10 00:00", Array(49).fill(30)), swe, 1);
    expect(l.swe == null || l.swe >= 0).toBe(true);
  });
});

// Spec audit items for the page (docs/review-packet/whole-app/adversarial/spec-auditor.md, specs.md).
import { describe, expect, it } from "vitest";
import { applyLive, parseStamp, summarize } from "./live";
import { dayLabel, next72, stationToday, type Detail, type IndexSite } from "./forecast";
import detailFixture from "./test/fixtures/490_ID.json";
import type { Station } from "./types";

const station = (over: Partial<Station> = {}): Station => ({
  t: "1:ID:SNTL", name: "Test", st: "ID", elev: 7000, lat: 44, lon: -115,
  depth: 20, dDepth3: 1, dDepth7: 2, swe: 4, dSwe7: 0.5, pctMed: 80, tmax3: 30, tmin3: 10,
  asof: "2026-12-11", stale: false, ...over,
});

function hourly(start: string, values: number[]) {
  const t0 = parseStamp(start);
  return values.map((value, i) => ({ date: new Date(t0 + i * 3600_000).toISOString().slice(0, 16).replace("T", " "), value }));
}

describe("F27: a station lagging the others gets no new-snow change", () => {
  it("summarize drops both changes", () => {
    const depth = hourly("2026-12-10 00:00", Array.from({ length: 49 }, (_, i) => 10 + i / 4)); // ends 12-12 00:00
    const lagging = summarize(depth, [], 1, parseStamp("2026-12-12 18:00"));
    expect(lagging.dDepth24).toBeNull();
    expect(lagging.dDepth3).toBeNull();
  });
});

describe("C37: stale threshold (code: more than 2 calendar days, ruling Q4)", () => {
  const live = { depth: 20, swe: 4, dDepth24: 0, dDepth3: 0, fetched: 1 };
  it("fades a station last seen 3 days ago, not 2", () => {
    expect(applyLive(station({ asof: "2026-12-01" }), { ...live, at: "2026-12-09 10:00" }, "2026-12-12").stale).toBe(true);
    expect(applyLive(station({ asof: "2026-12-01" }), { ...live, at: "2026-12-10 10:00" }, "2026-12-12").stale).toBe(false);
  });
});

describe("C61: the page's 72-hour window matches the engine's", () => {
  const h0 = Date.UTC(2026, 11, 18, 7) / 1000; // s[0] is the hour 06:00-07:00 UTC
  const site: IndexSite = { f3: null, lo3: null, hi3: null, h0, s: Array.from({ length: 100 }, (_, i) => i), top: null };
  const sum = (from: number) => Array.from({ length: 72 }, (_, k) => from + k).reduce((a, b) => a + b, 0);

  it("mid-hour: starts at the next whole hour", () => {
    expect(next72(site, Date.UTC(2026, 11, 18, 6, 30))).toBe(sum(1));
  });
  it("exactly on the hour: starts at that hour, like the engine", () => {
    expect(next72(site, Date.UTC(2026, 11, 18, 6, 0))).toBe(sum(0));
  });
  it("blank when more than 10% of the 72 hours are missing", () => {
    expect(next72({ ...site, s: site.s.slice(0, 64) }, Date.UTC(2026, 11, 18, 6, 0))).toBeNull();
    expect(next72({ ...site, s: site.s.slice(0, 65) }, Date.UTC(2026, 11, 18, 6, 0))).not.toBeNull();
  });
  it("NaN or far-early clocks give null, not NaN", () => {
    expect(next72(site, NaN)).toBeNull();
    expect(next72(site, 0)).toBeNull();
  });
});

describe("C60: live % of normal rescales by the snapshot's implied median", () => {
  it("rescales, or drops when it can't", () => {
    const l = { depth: 20, swe: 6, dDepth24: 0, dDepth3: 0, at: "2026-12-12 10:00", fetched: 1 };
    expect(applyLive(station({ swe: 4, pctMed: 80 }), l, "2026-12-12").pctMed).toBe(120);
    expect(applyLive(station({ swe: 4, pctMed: null }), l, "2026-12-12").pctMed).toBeNull();
  });
});

describe("SA-1: day labels follow the station's today, not the build's", () => {
  // Fixture built 05:30 UTC Dec 18 = 10:30 PM MST Dec 17. Opened at 1:00 AM MST Dec 18 (no auto-refresh yet), the
  // station's today is Dec 18 (README: "so the detail view is current even when the scheduled job runs late").
  const detail = detailFixture as unknown as Detail;
  const now = Date.UTC(2026, 11, 18, 8, 0);
  const today = stationToday(now, detail.ctx.offset);

  it("the station's today is Dec 18", () => {
    expect(today).toBe("2026-12-18");
  });
  it("the day labeled Today is the station's today", () => {
    expect(detail.blend.days.find((d) => dayLabel(d.date, d.lead, today) === "Today")?.date).toBe("2026-12-18");
  });
  it("Tomorrow is the day after the station's today", () => {
    expect(detail.blend.days.find((d) => dayLabel(d.date, d.lead, today) === "Tomorrow")?.date).toBe("2026-12-19");
  });
  it("the build's own day is labeled by its weekday once it has passed", () => {
    expect(dayLabel("2026-12-17", 0, today)).toBe("Thu 17");
  });
  it("before midnight the build's labels are unchanged", () => {
    const evening = stationToday(Date.UTC(2026, 11, 18, 6, 0), detail.ctx.offset); // 11 PM MST Dec 17
    expect(evening).toBe("2026-12-17");
    expect(detail.blend.days.map((d) => dayLabel(d.date, d.lead, evening))).toEqual(detail.blend.days.map((d) => dayLabel(d.date, d.lead)));
  });
});

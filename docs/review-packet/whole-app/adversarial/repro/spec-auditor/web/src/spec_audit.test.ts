// Spec audit (docs/review-packet/whole-app/specs.md). Tests whose name starts with "contradiction" encode a spec item
// the code at 46ea647 does not meet, so they FAIL there; the rest encode items that held up.
import { describe, expect, it } from "vitest";
import { applyLive, parseStamp, summarize } from "./live";
import { dayLabel, next72, type Detail, type IndexSite } from "./forecast";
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
  // live.ts:12-13 "A station whose last reading is this far behind the newest one in the response gets no
  // 24-hr/3-day change, so an old storm can't rank as new snow."
  const depth = hourly("2026-12-10 00:00", Array.from({ length: 49 }, (_, i) => 10 + i / 4)); // ends 12-12 00:00
  const lagging = summarize(depth, [], 1, parseStamp("2026-12-12 18:00"));

  it("summarize drops both changes", () => {
    expect(lagging.dDepth24).toBeNull();
    expect(lagging.dDepth3).toBeNull();
  });

  it("contradiction: applyLive puts the snapshot's 3-day change back", () => {
    // live.ts:96 `dDepth3: l.dDepth3 ?? s.dDepth3` — the lagging station still ranks on "New snow (3 days)".
    const s = applyLive(station({ asof: "2026-12-10", dDepth3: 14 }), lagging, "2026-12-12");
    expect(s.dDepth3).toBeNull();
  });
});

describe("C37: stale threshold", () => {
  const live = { depth: 20, swe: 4, dDepth24: 0, dDepth3: 0, fetched: 1 };
  it("code: more than 2 calendar days", () => {
    expect(applyLive(station({ asof: "2026-12-01" }), { ...live, at: "2026-12-09 10:00" }, "2026-12-12").stale).toBe(true);
    expect(applyLive(station({ asof: "2026-12-01" }), { ...live, at: "2026-12-10 10:00" }, "2026-12-12").stale).toBe(false);
  });
  it("contradiction: docs and footer say faded after 2+ days", () => {
    // DECISIONS.md:37, PRODUCT.md:43, App.tsx:193 "Faded dots haven't reported in 2+ days." Ruling Q4: doc fix.
    expect(applyLive(station({ asof: "2026-12-01" }), { ...live, at: "2026-12-10 10:00" }, "2026-12-12").stale).toBe(true);
  });
});

describe("C61: the page's 72-hour window matches the engine's", () => {
  // Engine (blend.rs:366-371): hours whose start is at or after `now`, i.e. from the next whole hour.
  const h0 = Date.UTC(2026, 11, 18, 7) / 1000; // s[0] is the hour 06:00-07:00 UTC
  const site: IndexSite = { f3: null, lo3: null, hi3: null, h0, s: Array.from({ length: 100 }, (_, i) => i), top: null };
  const sum = (from: number) => Array.from({ length: 72 }, (_, k) => from + k).reduce((a, b) => a + b, 0);

  it("mid-hour: starts at the next whole hour", () => {
    // 06:30 UTC: next whole hour is 07:00, the hour ending 08:00 is s[1].
    expect(next72(site, Date.UTC(2026, 11, 18, 6, 30))).toBe(sum(1));
  });
  it("exactly on the hour: starts at that hour, like the engine (stamp - 1h >= now)", () => {
    expect(next72(site, Date.UTC(2026, 11, 18, 6, 0))).toBe(sum(0));
  });
  it("blank when more than 10% of the 72 hours are missing", () => {
    const short: IndexSite = { ...site, s: site.s.slice(0, 64) };
    expect(next72(short, Date.UTC(2026, 11, 18, 6, 0))).toBeNull();
    expect(next72({ ...site, s: site.s.slice(0, 65) }, Date.UTC(2026, 11, 18, 6, 0))).not.toBeNull();
  });
});

describe("C60: live % of normal rescales by the snapshot's implied median", () => {
  it("rescales, or drops when it can't", () => {
    const l = { depth: 20, swe: 6, dDepth24: 0, dDepth3: 0, at: "2026-12-12 10:00", fetched: 1 };
    expect(applyLive(station({ swe: 4, pctMed: 80 }), l, "2026-12-12").pctMed).toBe(120);
    expect(applyLive(station({ swe: 4, pctMed: null }), l, "2026-12-12").pctMed).toBeNull();
  });
});

describe("Day boundaries in the forecast panel", () => {
  // The panel shows the published blend until it is 6 h old (ForecastPanel.tsx:30, :105-111) and labels its days by
  // the BUILD's lead (forecast.ts:363-365), not the viewer's date. Fixture: built 05:30 UTC Dec 18 = 10:30 PM MST
  // Dec 17. Opened at 1:00 AM MST Dec 18 (2.5 h later, no auto-refresh), the station's today is Dec 18.
  const detail = detailFixture as unknown as Detail;
  const viewerDate = "2026-12-18";
  it("contradiction: the day labeled Today is the viewer's (station's) today", () => {
    const today = detail.blend.days.find((d) => dayLabel(d.date, d.lead) === "Today")!;
    expect(today.date).toBe(viewerDate);
  });
  it("contradiction: Tomorrow is the day after the viewer's today", () => {
    const tomorrow = detail.blend.days.find((d) => dayLabel(d.date, d.lead) === "Tomorrow")!;
    expect(tomorrow.date).toBe("2026-12-19");
  });
});

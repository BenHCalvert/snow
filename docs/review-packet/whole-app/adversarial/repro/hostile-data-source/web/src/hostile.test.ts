// Adversarial review (hostile data source): malformed NRCS / Open-Meteo responses reaching the browser.
// Each test asserts what docs/review-packet/whole-app/specs.md requires; a failing test is a confirmed finding.
import maplibregl from "maplibre-gl";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchOpenMeteo } from "./forecast";
import { fetchLive } from "./live";

const json = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));

/** 73 hourly depth readings ending at `end` (a +10" storm over the last 24 h). */
function storm(end: string) {
  const t1 = Date.parse(`${end.replace(" ", "T")}:00Z`);
  return Array.from({ length: 73 }, (_, i) => ({
    date: new Date(t1 - (72 - i) * 3600_000).toISOString().slice(0, 16).replace("T", " "),
    value: i < 49 ? 30 : 30 + (i - 48) * (10 / 24),
  }));
}
const station = (t: string, depth: { date: string; value?: number }[]) => ({
  stationTriplet: t,
  data: [{ stationElement: { elementCode: "SNWD" }, values: depth }],
});

describe("NRCS live readings from a hostile upstream", () => {
  afterEach(() => vi.unstubAllGlobals());

  // F26 / T8: "Treated as failed batch; never stuck loading". fetchLive's contract (live.ts:110): "Never rejects".
  // App.tsx:63 awaits it with no try/finally, so a rejection leaves `pending` > 0: the header says
  // "Getting live readings…" and Refresh stays disabled until a reload.
  for (const [label, body] of [
    ["[null]", [null]],
    ["element without stationElement", [{ stationTriplet: "1:ID:SNTL", data: [{ values: [] }] }]],
    ["numeric value without a date", [station("1:ID:SNTL", [{ value: 5 } as { date: string; value: number }])]],
  ] as const) {
    it(`never rejects on a malformed body: ${label}`, async () => {
      vi.stubGlobal("fetch", vi.fn(() => json(body)));
      await expect(fetchLive(["1:ID:SNTL"])).resolves.toMatchObject({ failed: ["1:ID:SNTL"] });
    });
  }

  // F27: the lag guard is meant to drop the 24-hr change for *a* lagging station. It compares every station
  // with the newest reading in the whole response, so one station with an unparseable or far-future stamp
  // blanks "New snow (24 hr)" for every site fetched with it.
  it("one bad timestamp does not blank the 24-hour change for every other station", async () => {
    const good = station("1:ID:SNTL", storm("2026-12-12 18:00"));
    vi.stubGlobal("fetch", vi.fn(() => json([good])));
    const alone = (await fetchLive(["1:ID:SNTL"], new Date(2026, 11, 12, 20))).data["1:ID:SNTL"].dDepth24;
    expect(alone).toBeGreaterThan(9); // the storm is seen when the station is fetched on its own
    for (const bad of [
      station("2:ID:SNTL", [{ date: "2026-13-45 99:00", value: 40 }]),
      station("2:ID:SNTL", [{ date: "2099-01-01 00:00", value: 40 }]),
    ]) {
      vi.stubGlobal("fetch", vi.fn(() => json([good, bad])));
      const { data } = await fetchLive(["1:ID:SNTL", "2:ID:SNTL"], new Date(2026, 11, 12, 20));
      expect(data["1:ID:SNTL"].dDepth24, `with ${bad.data[0].values[0].date}`).toBe(alone);
    }
  });
});

describe("Open-Meteo error text from a hostile upstream", () => {
  afterEach(() => vi.unstubAllGlobals());

  // T11: "<= 200 characters shown". The reason is shown verbatim in the panel's status line
  // (ForecastPanel.tsx:188).
  it("bounds the reason shown to the user", async () => {
    const reason = "Daily limit ".repeat(50_000);
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ error: true, reason }), { status: 429 }))));
    const err = await fetchOpenMeteo("https://api.open-meteo.com/v1/forecast").catch((e: Error) => e);
    expect((err as Error).message.length).toBeLessThanOrEqual(200);
  });
});

describe("Station coordinates from NRCS reaching MapLibre", () => {
  // T5: "lat/lon finite and inside the western US". The pipeline publishes NRCS latitude/longitude as-is
  // (build_data.py:59; see pipeline/tests/test_hostile.py). SnowMap.tsx:129 extends the map bounds with every
  // reachable site inside a useEffect, and there is no error boundary (main.tsx), so a throw here unmounts the
  // whole app (blank page) for every visitor whose hub reaches that station.
  it("an out-of-range latitude published for one station would throw in the map's fitBounds effect", () => {
    const b = new maplibregl.LngLatBounds([-116.2, 43.6], [-116.2, 43.6]); // Boise
    expect(() => b.extend([-114.71, 91])).not.toThrow();
  });
});

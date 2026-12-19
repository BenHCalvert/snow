// Hostile upstream data reaching the browser (adversarial review, hostile data source and confused client:
// docs/review-packet/whole-app/adversarial/). Each test names the spec item it enforces (specs.md).
import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchOpenMeteo, usable, type ForecastIndex } from "./forecast";
import { fetchLive } from "./live";
import { validStations } from "./data";
import type { Station } from "./types";

const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }));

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

afterEach(() => vi.unstubAllGlobals());

describe("NRCS live readings from a hostile upstream (F26, F27, T8)", () => {
  // fetchLive "Never rejects": a body it can't use is a failed batch, so the header can't stick on loading (M5, CC-3).
  it.each([
    ["array with a null element", [null]],
    ["element without stationElement", [{ stationTriplet: "1:ID:SNTL", data: [{ values: [] }] }]],
    ["data is an object, not an array", [{ stationTriplet: "1:ID:SNTL", data: {} }]],
    ["numeric value without a date", [{ stationTriplet: "1:ID:SNTL", data: [{ stationElement: { elementCode: "SNWD" }, values: [{ value: 5 }] }] }]],
    ["top-level object, not an array", { error: "nope" }],
  ])("resolves with the batch failed on %s", async (_, body) => {
    vi.stubGlobal("fetch", vi.fn(() => json(body)));
    await expect(fetchLive(["1:ID:SNTL"])).resolves.toEqual({ data: {}, failed: ["1:ID:SNTL"] });
  });

  it("keeps the good batches when another batch is malformed", async () => {
    const ok = Array.from({ length: 40 }, (_, i) => `${i}:ID:SNTL`);
    vi.stubGlobal("fetch", vi.fn((url: string) => {
      const ts = new URL(url).searchParams.get("stationTriplets")!.split(",");
      return ts.includes("40:ID:SNTL") ? json([null]) : json(ts.map((t) => station(t, storm("2026-12-12 18:00"))));
    }));
    const r = await fetchLive([...ok, "40:ID:SNTL"], new Date(2026, 11, 12, 20));
    expect(r.failed).toEqual(["40:ID:SNTL"]);
    expect(Object.keys(r.data)).toHaveLength(40);
  });

  // L1: the lag guard drops the change for a lagging station, not for every station fetched with a bad one.
  it("one bad timestamp does not blank the 24-hour change for every other station", async () => {
    const good = station("1:ID:SNTL", storm("2026-12-12 18:00"));
    vi.stubGlobal("fetch", vi.fn(() => json([good])));
    const alone = (await fetchLive(["1:ID:SNTL"], new Date(2026, 11, 12, 20))).data["1:ID:SNTL"].dDepth24;
    expect(alone).toBeGreaterThan(9);
    for (const bad of [
      station("2:ID:SNTL", [{ date: "2026-13-45 99:00", value: 40 }]),
      station("2:ID:SNTL", [{ date: "2099-01-01 00:00", value: 40 }]),
    ]) {
      vi.stubGlobal("fetch", vi.fn(() => json([good, bad])));
      const { data } = await fetchLive(["1:ID:SNTL", "2:ID:SNTL"], new Date(2026, 11, 12, 20));
      expect(data["1:ID:SNTL"].dDepth24, `with ${bad.data[0].values[0].date}`).toBe(alone);
      expect(data["2:ID:SNTL"].at).toBeNull(); // readings outside the requested window are ignored
    }
  });

  it("renders no NaN when a reading's date is garbage", async () => {
    vi.stubGlobal("fetch", vi.fn(() => json([station("1:ID:SNTL", [{ date: "garbage", value: 30 }])])));
    const l = (await fetchLive(["1:ID:SNTL"])).data["1:ID:SNTL"];
    for (const v of [l?.depth, l?.swe, l?.dDepth24, l?.dDepth3]) expect(Number.isNaN(v as number)).toBe(false);
  });

  it("an empty triplet list makes no request", async () => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    expect(await fetchLive([])).toEqual({ data: {}, failed: [] });
    expect(f).not.toHaveBeenCalled();
  });
});

describe("Open-Meteo error text from a hostile upstream (T11, M4)", () => {
  it("bounds the reason shown to the user to 200 characters", async () => {
    const reason = "Daily limit ".repeat(50_000);
    vi.stubGlobal("fetch", vi.fn(() => json({ error: true, reason }, 429)));
    const err = await fetchOpenMeteo("https://api.open-meteo.com/v1/forecast").catch((e: Error) => e);
    expect((err as Error).message.length).toBeLessThanOrEqual(200);
  });

  it("falls back to the HTTP status when the reason is null or not text", async () => {
    for (const reason of [null, 42, { nested: true }]) {
      vi.stubGlobal("fetch", vi.fn(() => json({ reason }, 500)));
      const e = await fetchOpenMeteo("https://example.invalid").catch((x: Error) => x.message);
      expect(e).toBe("HTTP 500");
    }
  });
});

describe("Published JSON with the wrong shape (T12)", () => {
  it("usable() rejects an index without sites or with an unknown status", () => {
    expect(usable({ status: "ok", built: "", attribution: "" } as ForecastIndex)).toBe(false);
    expect(usable({ status: "weird", built: "", attribution: "", sites: {} } as unknown as ForecastIndex)).toBe(false);
  });
});

describe("Station coordinates reaching MapLibre (T5, H3)", () => {
  const s = (t: string, lat: unknown, lon: unknown, over = {}) => ({ t, name: t, st: "ID", elev: 7000, lat, lon, ...over }) as unknown as Station;
  it("skips stations whose coordinates MapLibre would reject, and keeps the rest", () => {
    const list = [s("ok", 43.8, -115), s("lat91", 91, -115), s("nan", null, -115), s("lon", 44, -181), s("str", "44", -115)];
    expect(validStations(list).map((x) => x.t)).toEqual(["ok"]);
  });
  it("skips records the list can't render: no triplet, a name that isn't text, no elevation", () => {
    const bad = [{ name: "x", lat: 44, lon: -115 }, null, s("obj", 44, -115, { name: { html: "x" } }), s("elev", 44, -115, { elev: null })];
    expect(validStations(bad as unknown as Station[])).toEqual([]);
  });
});

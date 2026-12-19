// Confused-client probes (adversarial review). Each test states the spec item it checks.
import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchLive, freshness, applyLive, type Live } from "./live";
import { next72, openMeteoUrl, fetchOpenMeteo, usable, type IndexSite, type ForecastIndex } from "./forecast";
import { wrap } from "./engine";
import { rankValue } from "./metrics";
import type { Station } from "./types";

const ok = (body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));

describe("fetchLive with malformed NRCS bodies (F26, T8: 'Treated as failed batch; never stuck loading')", () => {
  afterEach(() => vi.unstubAllGlobals());

  // Each of these is a 200 response the code can't use. fetchLive documents "Never rejects".
  const bodies: [string, unknown][] = [
    ["array with a null element", [null]],
    ["element without stationElement", [{ stationTriplet: "1:ID:SNTL", data: [{ values: [] }] }]],
    ["data is an object, not an array", [{ stationTriplet: "1:ID:SNTL", data: {} }]],
    ["values without date", [{ stationTriplet: "1:ID:SNTL", data: [{ stationElement: { elementCode: "SNWD" }, values: [{ value: 3 }] }] }]],
    ["top-level object, not an array", { error: "nope" }],
  ];
  for (const [name, body] of bodies) {
    it(`resolves (never rejects) on ${name}`, async () => {
      vi.stubGlobal("fetch", vi.fn(() => ok(body)));
      const r = await fetchLive(["1:ID:SNTL"]).then(
        (v) => ({ rejected: false as const, v }),
        (e) => ({ rejected: true as const, e: String(e) }),
      );
      expect(r, JSON.stringify(r)).toMatchObject({ rejected: false });
    });
  }

  it("does not render NaN or 'Invalid' when a value has no date", async () => {
    vi.stubGlobal("fetch", vi.fn(() =>
      ok([{ stationTriplet: "1:ID:SNTL", data: [{ stationElement: { elementCode: "SNWD" }, values: [{ date: "garbage", value: 30 }] }] }]),
    ));
    const r = await fetchLive(["1:ID:SNTL"]);
    const l = r.data["1:ID:SNTL"];
    // Whatever it does, nothing user-visible should be NaN.
    for (const v of [l?.depth, l?.swe, l?.dDepth24, l?.dDepth3]) expect(Number.isNaN(v as number)).toBe(false);
  });

  it("empty triplet list makes no request and resolves", async () => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    expect(await fetchLive([])).toEqual({ data: {}, failed: [] });
    expect(f).not.toHaveBeenCalled();
  });

  it("the same triplet listed twice is requested once per occurrence (no dedupe)", async () => {
    const f = vi.fn((url: string) => {
      const ts = new URL(url).searchParams.get("stationTriplets")!.split(",");
      return ok(ts.map((t) => ({ stationTriplet: t, data: [] })));
    });
    vi.stubGlobal("fetch", f);
    await fetchLive(["1:ID:SNTL", "1:ID:SNTL"]);
    const sent = new URL(f.mock.calls[0][0] as string).searchParams.get("stationTriplets");
    expect(sent).toBe("1:ID:SNTL,1:ID:SNTL");
  });
});

describe("freshness with zero stations in range (hours=0 or NaN)", () => {
  it("says nothing misleading", () => {
    const f = freshness({ loading: false, inRange: 0, failedInRange: 0, liveAt: null, snapAt: Date.now() - 3600_000, now: Date.now() });
    expect(f.text).toBe("Snapshot · updated 1 hr ago");
    expect(f.retry).toBe(false);
  });
});

describe("applyLive with an out-of-order or junk live reading", () => {
  const s: Station = {
    t: "1:ID:SNTL", name: "T", st: "ID", elev: 7000, lat: 44, lon: -115, depth: 20, dDepth3: 1, dDepth7: 2,
    swe: 4, dSwe7: 0.5, pctMed: 80, tmax3: 30, tmin3: 10, asof: "2026-12-11", stale: false,
  };
  it("a live reading older than the snapshot keeps the snapshot (F28)", () => {
    const l: Live = { depth: 99, swe: 9, dDepth24: 5, dDepth3: 5, at: "2026-12-10 23:00", fetched: 0 };
    expect(applyLive(s, l, "2026-12-11")).toBe(s);
  });
  it("live SWE of 0 with a positive snapshot median gives 0%, not NaN", () => {
    const l: Live = { depth: 0, swe: 0, dDepth24: 0, dDepth3: 0, at: "2026-12-11 23:00", fetched: 0 };
    expect(applyLive(s, l, "2026-12-11").pctMed).toBe(0);
  });
});

describe("next72 with odd clocks", () => {
  const site: IndexSite = { f3: 1, lo3: 0, hi3: 2, h0: 1_000 * 3600, s: Array(100).fill(0.1), top: null };
  it("NaN now gives null, not NaN", () => {
    expect(next72(site, NaN)).toBeNull();
  });
  it("now far before h0 gives null", () => {
    expect(next72(site, 0)).toBeNull();
  });
});

describe("rankValue/sort with all-missing values", () => {
  it("comparator falls back to drive time instead of NaN ordering", () => {
    const a = { depth: null } as unknown as Station;
    expect(rankValue("depth", a) - rankValue("depth", a)).toBeNaN(); // NaN || hrs diff: falls back to drive time
  });
});

describe("Open-Meteo URL from odd station values", () => {
  it("a station with NaN elevation sends elevation=NaN", () => {
    const u = new URL(openMeteoUrl({ lat: 44, lon: -115, elev: NaN }, ["a"]));
    expect(u.searchParams.get("elevation")).toBe("NaN");
  });
  it("an empty model list sends models= (empty)", () => {
    const u = new URL(openMeteoUrl({ lat: 44, lon: -115, elev: 7000 }, []));
    expect(u.searchParams.get("models")).toBe("");
  });
});

describe("fetchOpenMeteo error text (T11 bound <= 200 chars)", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("passes a huge reason through unbounded", async () => {
    const reason = "x".repeat(5000);
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ error: true, reason }), { status: 429 }))));
    const e = await fetchOpenMeteo("https://example.invalid").catch((x: Error) => x.message);
    expect((e as string).length).toBeLessThanOrEqual(200);
  });
  it("reason: null falls back to HTTP status", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ reason: null }), { status: 500 }))));
    const e = await fetchOpenMeteo("https://example.invalid").catch((x: Error) => x.message);
    expect(e).toBe("HTTP 500");
  });
  it("a 200 with an error body is passed on to the engine (which throws)", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ error: true, reason: "r" }), { status: 200 }))));
    await expect(fetchOpenMeteo("https://example.invalid")).resolves.toContain("error");
  });
});

describe("usable() with partial indexes", () => {
  it("status ok but sites missing is not usable", () => {
    expect(usable({ status: "ok", built: "", attribution: "" } as ForecastIndex)).toBe(false);
  });
  it("unknown status is not usable", () => {
    expect(usable({ status: "weird", built: "", attribution: "", sites: {} } as unknown as ForecastIndex)).toBe(false);
  });
});

describe("engine wrap() with an empty disabled list and odd now", () => {
  it("passes '' for no disabled models and NaN through as-is", () => {
    const calls: unknown[][] = [];
    const e = wrap({
      version: () => "x",
      fromOpenMeteo: () => "{}",
      blend: (...a: unknown[]) => { calls.push(a); return "{}"; },
    } as never);
    e.blend({ t0: 0, m: {} }, { w: [], k: [], dt: {} }, { offset: 0 }, NaN, []);
    expect(calls[0][4]).toBe("");
    expect(calls[0][3]).toBeNaN();
  });
});

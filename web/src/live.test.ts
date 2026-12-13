import { afterEach, describe, expect, it, vi } from "vitest";
import { ago, applyLive, fetchLive, freshness, parseStamp, summarize, valueAt, type Live } from "./live";
import type { Station } from "./types";

/** Hourly points from `start` ("YYYY-MM-DD HH:00"), one per value; null = missing reading. */
function hourly(start: string, values: (number | null)[]) {
  const t0 = parseStamp(start);
  return values.map((value, i) => ({
    date: new Date(t0 + i * 3600_000).toISOString().slice(0, 16).replace("T", " "),
    ...(value == null ? {} : { value }),
  }));
}

const station = (over: Partial<Station> = {}): Station => ({
  t: "1:ID:SNTL", name: "Test", st: "ID", elev: 7000, lat: 44, lon: -115,
  depth: 20, dDepth3: 1, dDepth7: 2, swe: 4, dSwe7: 0.5, pctMed: 80, tmax3: 30, tmin3: 10,
  asof: "2026-12-11", stale: false, ...over,
});

describe("summarize", () => {
  it("measures new snow over 24 hours and 3 days during a storm", () => {
    // 73 hours: 12" for the first day, 20" for the second, then +1"/hr for the last 24 hours.
    const depth = hourly("2026-12-09 18:00", [
      ...Array(25).fill(12), ...Array(24).fill(20), ...Array.from({ length: 24 }, (_, i) => 21 + i),
    ]);
    const swe = hourly("2026-12-09 18:00", Array(73).fill(4.2));
    const l = summarize(depth, swe, 0);
    expect(l.at).toBe("2026-12-12 18:00");
    expect(l.depth).toBe(43); // median of the last 3 hours (42, 43, 44)
    expect(l.dDepth24).toBe(23); // 43 now vs 20 a day ago
    expect(l.dDepth3).toBe(31); // 43 now vs 12 three days ago
    expect(l.swe).toBe(4.2);
  });

  it("smooths the start of the window too", () => {
    // A spike to 40" exactly 24 hours back shouldn't erase the day's snow.
    const depth = hourly("2026-12-11 16:00", [10, 10, 40, ...Array(22).fill(10), 14, 14, 14]);
    expect(summarize(depth, [], 0).dDepth24).toBe(4);
  });

  it("drops changes for a station that stopped reporting well before the others", () => {
    const depth = hourly("2026-12-10 00:00", Array.from({ length: 49 }, (_, i) => 10 + i / 4)); // ends 12-12 00:00
    const newest = parseStamp("2026-12-12 18:00");
    const l = summarize(depth, [], 0, newest);
    expect(l).toMatchObject({ depth: 22, dDepth24: null, dDepth3: null, at: "2026-12-12 00:00" });
    // A couple of hours behind (another time zone, a late upload) is still current.
    expect(summarize(depth, [], 0, parseStamp("2026-12-12 02:00")).dDepth24).toBe(6);
  });

  it("ignores a one-hour sensor spike", () => {
    const depth = hourly("2026-12-11 18:00", [...Array(24).fill(30), 55]);
    expect(summarize(depth, [], 0).depth).toBe(30);
  });

  it("skips missing hours and uses the latest valid reading", () => {
    const depth = hourly("2026-12-11 12:00", [...Array(29).fill(15), null, null]);
    const l = summarize(depth, [], 0);
    expect(l.at).toBe("2026-12-12 16:00");
    expect(l.depth).toBe(15);
    expect(l.dDepth24).toBe(0);
  });

  it("returns null changes when there's no reading near the start of the window", () => {
    const depth = hourly("2026-12-12 00:00", Array(19).fill(10)); // only 18 hours of history
    const l = summarize(depth, [], 0);
    expect(l.dDepth24).toBeNull();
    expect(l.dDepth3).toBeNull();
    expect(l.depth).toBe(10);
  });

  it("handles a station with no hourly data", () => {
    expect(summarize([], [], 5)).toEqual({ depth: null, swe: null, dDepth24: null, dDepth3: null, at: null, fetched: 5 });
  });

  it("reports the latest time across depth and SWE", () => {
    const l = summarize(hourly("2026-12-12 10:00", [8, 8]), hourly("2026-12-12 10:00", [2, 2, 2]), 0);
    expect(l.at).toBe("2026-12-12 12:00");
  });
});

describe("valueAt", () => {
  it("takes the median of readings in the 3 hours ending at t", () => {
    const t = parseStamp("2026-12-12 12:00");
    const s: [number, number][] = [[t - 3 * 3600_000, 99], [t - 2 * 3600_000, 1], [t - 3600_000, 3], [t, 2]];
    expect(valueAt(s, t)).toBe(2); // the reading exactly 3 hours back is outside the window
    expect(valueAt(s, t - 10 * 3600_000)).toBeNull();
  });
});

describe("applyLive", () => {
  const live = (over: Partial<Live> = {}): Live =>
    ({ depth: 26, swe: 5, dDepth24: 6, dDepth3: 7, at: "2026-12-12 18:00", fetched: 1, ...over });

  it("leaves the station alone without live data", () => {
    const s = station();
    expect(applyLive(s, undefined, "2026-12-12")).toBe(s);
    expect(applyLive(s, live({ at: null }), "2026-12-12")).toBe(s);
  });

  it("ignores live readings older than the snapshot", () => {
    const s = station({ asof: "2026-12-12" });
    expect(applyLive(s, live({ at: "2026-12-11 23:00" }), "2026-12-12")).toBe(s);
  });

  it("overlays live readings and rescales % of normal", () => {
    const s = applyLive(station(), live(), "2026-12-12");
    expect(s).toMatchObject({ depth: 26, swe: 5, dDepth24: 6, dDepth3: 7, asof: "2026-12-12", stale: false });
    expect(s.pctMed).toBe(100); // today's median is 4 / 0.8 = 5"
  });

  it("keeps snapshot values the live data lacks", () => {
    const s = applyLive(station(), live({ depth: null, swe: null, dDepth3: null }), "2026-12-12");
    expect(s).toMatchObject({ depth: 20, swe: 4, pctMed: 80, dDepth3: 1, dDepth24: 6 });
  });

  it("drops % of normal when it can't be rescaled and SWE changed", () => {
    expect(applyLive(station({ swe: 0, pctMed: 0 }), live(), "2026-12-12").pctMed).toBeNull();
    expect(applyLive(station({ swe: 0, pctMed: 0 }), live({ swe: 0 }), "2026-12-12").pctMed).toBe(0);
  });

  it("clears the stale flag when a station starts reporting again", () => {
    const s = applyLive(station({ asof: "2026-12-01", stale: true }), live(), "2026-12-12");
    expect(s.stale).toBe(false);
    expect(s.asof).toBe("2026-12-12");
  });

  it("keeps the stale flag when the live reading is old too", () => {
    const s = applyLive(station({ asof: "2026-12-01", stale: true }), live({ at: "2026-12-05 03:00" }), "2026-12-12");
    expect(s).toMatchObject({ stale: true, asof: "2026-12-05" });
  });
});

describe("fetchLive", () => {
  afterEach(() => vi.unstubAllGlobals());

  const respond = (url: string) => {
    const q = new URL(url).searchParams;
    const body = q.get("stationTriplets")!.split(",").map((t) => ({
      stationTriplet: t,
      data: [
        { stationElement: { elementCode: "SNWD" }, values: hourly("2026-12-12 10:00", [10, 10, 12]) },
        { stationElement: { elementCode: "WTEQ" }, values: hourly("2026-12-12 10:00", [3, 3, 3]) },
      ],
    }));
    return Promise.resolve(new Response(JSON.stringify(body)));
  };

  it("requests hourly depth and SWE in batches and summarizes each station", async () => {
    const fetchMock = vi.fn(respond);
    vi.stubGlobal("fetch", fetchMock);
    const triplets = Array.from({ length: 85 }, (_, i) => `${i}:ID:SNTL`);
    const { data: out, failed } = await fetchLive(triplets, new Date(2026, 11, 12, 12));
    expect(failed).toEqual([]);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    const q = new URL(fetchMock.mock.calls[0][0]).searchParams;
    expect(q.get("duration")).toBe("HOURLY");
    expect(q.get("elements")).toBe("SNWD,WTEQ");
    expect(q.get("beginDate")).toBe("2026-12-08 00:00");
    expect(q.get("endDate")).toBe("2026-12-13 23:00");
    expect(Object.keys(out)).toHaveLength(85);
    expect(out["84:ID:SNTL"]).toMatchObject({ depth: 10, swe: 3, at: "2026-12-12 12:00" });
  });

  it("keeps the batches that succeed and lists the stations that failed", async () => {
    let n = 0;
    vi.stubGlobal("fetch", vi.fn((url: string) => (n++ === 0 ? Promise.resolve(new Response("", { status: 503 })) : respond(url))));
    const triplets = Array.from({ length: 50 }, (_, i) => `${i}:ID:SNTL`);
    const { data, failed } = await fetchLive(triplets);
    expect(Object.keys(data)).toHaveLength(10);
    expect(failed).toEqual(triplets.slice(0, 40));
  });

  it("lists every station when NRCS can't be reached at all", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("network"))));
    expect(await fetchLive(["1:ID:SNTL", "2:ID:SNTL"])).toEqual({ data: {}, failed: ["1:ID:SNTL", "2:ID:SNTL"] });
  });

  it("sets a timeout on each request", async () => {
    const fetchMock = vi.fn(respond);
    vi.stubGlobal("fetch", fetchMock);
    await fetchLive(["1:ID:SNTL"]);
    expect((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].signal).toBeInstanceOf(AbortSignal);
  });
});

describe("ago", () => {
  const now = Date.parse("2026-12-12T18:00:00Z");
  it.each([
    [now - 20_000, "just now"],
    [now - 12 * 60_000, "12 min ago"],
    [now - 3 * 3600_000 - 59 * 60_000, "3 hr ago"],
    [now - 47 * 3600_000, "47 hr ago"],
    [now - 3 * 86400_000, "3 days ago"],
  ])("formats %s", (ms, text) => expect(ago(ms, now)).toBe(text));
});

describe("freshness", () => {
  const now = Date.parse("2026-12-12T18:00:00Z");
  const base = { loading: false, inRange: 45, failedInRange: 0, liveAt: now - 5 * 60_000, snapAt: now - 6 * 3600_000, now };

  it("says live with the fetch age", () => {
    expect(freshness(base)).toMatchObject({ text: "Live hourly readings · updated 5 min ago", tone: "live", retry: false });
  });

  it("shows the snapshot age before live readings arrive", () => {
    expect(freshness({ ...base, liveAt: null })).toMatchObject({ text: "Snapshot · updated 6 hr ago", tone: "muted" });
  });

  it("shows loading over everything else", () => {
    expect(freshness({ ...base, loading: true, failedInRange: 45 }).text).toBe("Getting live readings…");
  });

  it("warns and offers retry when some stations failed, even if others succeeded", () => {
    expect(freshness({ ...base, failedInRange: 40 })).toMatchObject({
      text: "Live readings for 5 of 45 sites · NRCS didn't answer for the rest", tone: "warn", retry: true,
    });
  });

  it("says what it's showing when every station failed", () => {
    expect(freshness({ ...base, failedInRange: 45 }).text).toBe("Couldn't reach NRCS. Showing readings from 5 min ago.");
    expect(freshness({ ...base, failedInRange: 45, liveAt: null }).text).toBe("Couldn't reach NRCS. Showing snapshot from 6 hr ago.");
  });

  it("keeps the screen reader status free of the ticking clock", () => {
    expect(freshness(base).status).toBe(freshness({ ...base, now: now + 3600_000 }).status);
  });
});

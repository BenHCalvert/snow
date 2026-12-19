import { afterEach, describe, expect, it, vi } from "vitest";
import {
  biasWords,
  boardSummary,
  compass,
  weightOn,
  windText,
  dayLabel,
  fetchOpenMeteo,
  inches,
  next72,
  openMeteoUrl,
  range,
  usable,
  type Detail,
  type ForecastIndex,
} from "./forecast";
import { wrap } from "./engine";
import { METRICS, colorFor } from "./metrics";
import type { Station } from "./types";
import indexJson from "./test/fixtures/forecast.json";
import detailJson from "./test/fixtures/490_ID.json";

// Fixtures are real engine output for Galena Summit: `SNOW_WRITE_FIXTURES=1 cargo test` in engine/ rewrites them.
const index = indexJson as unknown as ForecastIndex;
const detail = detailJson as unknown as Detail;
const HOUR = 3600_000;

describe("next72", () => {
  const site = index.sites!["490:ID:SNTL"];
  const built = Date.parse(index.built);

  it("matches the engine's 72-hour total at build time", () => {
    expect(next72(site, built)).toBeCloseTo(site.f3!, 0);
  });

  it("slides with the page's clock, so a late build still ranks the right hours", () => {
    const later = next72(site, built + 24 * HOUR)!;
    expect(later).not.toBeNull();
    expect(later).not.toBeCloseTo(site.f3!, 1);
  });

  it("gives up when the build is too old to cover the window", () => {
    expect(next72(site, built + 6 * 24 * HOUR)).toBeNull();
    expect(next72({ ...site, s: site.s.map(() => null) }, built)).toBeNull();
  });
});

describe("usable", () => {
  it("accepts fresh and stale forecasts with sites, not unavailable ones", () => {
    expect(usable(index)).toBe(true);
    expect(usable({ ...index, status: "stale" })).toBe(true);
    expect(usable({ status: "unavailable", built: "", attribution: "" })).toBe(false);
    expect(usable(null)).toBe(false);
  });
});

describe("openMeteoUrl", () => {
  it("asks for the same data the scheduled job does", () => {
    const u = new URL(openMeteoUrl({ lat: 43.87, lon: -114.71, elev: 8790 }, ["ecmwf_ifs025", "gfs_seamless"]));
    expect(u.origin + u.pathname).toBe("https://api.open-meteo.com/v1/forecast");
    const q = Object.fromEntries(u.searchParams);
    expect(q).toMatchObject({
      latitude: "43.8700",
      elevation: "2679",
      hourly: "precipitation,temperature_2m,wind_speed_10m,wind_gusts_10m,wind_direction_10m",
      wind_speed_unit: "mph",
      models: "ecmwf_ifs025,gfs_seamless",
      past_days: "1",
      forecast_days: "8",
      timezone: "GMT",
      temperature_unit: "fahrenheit",
      precipitation_unit: "inch",
    });
  });

  // M-6, C27: same elevation as the pipeline (pipeline/tests/test_shared_rules.py pins the same table there).
  it("rounds a station on a half meter up, as the scheduled job does", () => {
    const edges: Record<number, string> = { 5625: "1715", 6875: "2096", 8125: "2477", 8790: "2679", 6370: "1942" };
    for (const [ft, m] of Object.entries(edges)) {
      const u = new URL(openMeteoUrl({ lat: 44, lon: -115, elev: Number(ft) }, ["ecmwf_ifs025"]));
      expect(u.searchParams.get("elevation"), `${ft} ft`).toBe(m);
    }
  });
});

describe("fetchOpenMeteo", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("returns the raw text", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response('{"hourly":{}}'))));
    expect(await fetchOpenMeteo("https://x")).toBe('{"hourly":{}}');
  });

  it("surfaces Open-Meteo's reason on errors", async () => {
    const body = JSON.stringify({ error: true, reason: "Daily API request limit exceeded" });
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(body, { status: 429 }))));
    await expect(fetchOpenMeteo("https://x")).rejects.toThrow("Daily API request limit exceeded");
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("oops", { status: 502 }))));
    await expect(fetchOpenMeteo("https://x")).rejects.toThrow("HTTP 502");
  });
});

describe("formatting", () => {
  it("labels days", () => {
    expect(dayLabel("2026-12-17", 0)).toBe("Today");
    expect(dayLabel("2026-12-18", 1)).toBe("Tomorrow");
    expect(dayLabel("2026-12-19", 2)).toBe("Sat 19");
  });

  it("rounds inches the way people talk about snow", () => {
    expect(inches(0.3)).toBe('0"');
    expect(inches(7.64)).toBe('7.6"');
    expect(inches(12.4)).toBe('12"');
    expect(inches(null)).toBe("–");
    expect(range(0.2, 5.8)).toBe('0–5.8"');
    expect(range(null, 3)).toBe("");
  });

  it("describes bias in words", () => {
    expect(biasWords(1.38)).toBe("38% wet");
    expect(biasWords(0.59)).toBe("41% dry");
    expect(biasWords(1.04)).toBe("on target");
    expect(biasWords(null)).toBe("–");
  });
});

describe("wind", () => {
  it("names directions on an 8-point compass, wrapping at north", () => {
    expect(compass(350)).toBe("N");
    expect(compass(10)).toBe("N");
    expect(compass(0)).toBe("N");
    expect(compass(225)).toBe("SW");
    expect(compass(-45)).toBe("NW");
    expect(compass(null)).toBe("");
  });

  it("formats a day's wind", () => {
    expect(windText({ mean: 12, max: 15.4, gust: 30, dir: 224 })).toBe("SW 15, gusts 30");
    expect(windText({ mean: 12, max: 15, gust: null, dir: null })).toBe("15");
    expect(windText(null)).toBe("–");
  });

  it("comes through from the engine, with a wind-loading tag on the snowy, windy days", () => {
    const sat = detail.blend.days[2];
    expect(compass(sat.wind!.dir)).toBe("SW");
    expect(sat.tags).toContain("Wind loading");
    expect(detail.blend.days[6].tags).not.toContain("Wind loading");
  });
});

describe("weightOn", () => {
  it("shows a percentage only for models used that day", () => {
    const fri = detail.blend.days[1];
    expect(weightOn(fri, "gfs_seamless")).toBeNull(); // GFS copies HRRR on Friday: not used
    expect(weightOn(fri, "icon_seamless")).toMatch(/^\d+%$/);
    expect(weightOn(detail.blend.days[2], "gfs_seamless")).toMatch(/^\d+%$/);
    expect(weightOn(undefined, "gfs_seamless")).toBeNull();
    const total = Object.values(fri.w!).reduce((a, b) => a + b, 0);
    expect(total).toBeCloseTo(1, 2);
  });

  it("matches the leaderboard, which marks unused models instead of giving them a share", () => {
    const gfs = detail.board.find((r) => r.id === "gfs_seamless")!;
    expect(gfs.w1).toBeNull();
    expect(gfs.w3).not.toBeNull();
  });
});

describe("boardSummary", () => {
  it("names the closest models and the biased ones", () => {
    const s = boardSummary(detail.board, index.models, detail.graded);
    expect(s).toMatch(/^Closest to this gauge lately: ICON and NBM\./);
    expect(s).toContain("GEM runs 43% dry");
    expect(s).toContain("HRRR runs 35% wet");
  });

  it("says so when there's no history", () => {
    expect(boardSummary(detail.board, index.models, null)).toMatch(/No graded history yet/);
  });
});

describe("fcst3 metric", () => {
  const st = (fcst3: number | null) => ({ fcst3 }) as unknown as Station;
  it("formats and colors forecast snow", () => {
    expect(METRICS.fcst3.format(st(12.3))).toBe('12"');
    expect(METRICS.fcst3.format(st(0.2))).toBe('0"');
    expect(METRICS.fcst3.format(st(null))).toBe("–");
    expect(colorFor("fcst3", st(null))).toBe("#bdbdbd");
    expect(colorFor("fcst3", st(8))).toBe("#3b528b");
  });
});

describe("engine wrapper", () => {
  it("passes JSON in and parses JSON out", () => {
    const calls: unknown[][] = [];
    const e = wrap({
      version: () => "0.1.0",
      fromOpenMeteo: (raw, off) => JSON.stringify({ t0: off, m: JSON.parse(raw) }),
      blend: (...args) => {
        calls.push(args);
        return JSON.stringify(detail.blend);
      },
    });
    expect(e.version).toBe("0.1.0");
    expect(e.fromOpenMeteo("{}", -25200)).toEqual({ t0: -25200, m: {} });
    expect(e.blend(detail.hourly, detail.params, detail.ctx, 5, ["a", "b"])).toEqual(detail.blend);
    expect(calls[0][3]).toBe(5);
    expect(calls[0][4]).toBe("a,b");
  });
});

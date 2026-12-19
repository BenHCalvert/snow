// Contract tests added by the future-maintainer review. They check the browser's copies of logic that also lives
// in pipeline/ (Python) or engine/ (Rust), so a change on one side fails here instead of drifting silently.
// Uses Node APIs (child_process, fs), so it is named *.node.test.ts and excluded from tsc like engine.node.test.ts.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { next72, openMeteoUrl, WIND_LOADING, type Detail, type ForecastIndex, type IndexSite } from "./forecast";
import { applyLive, type Live } from "./live";
import type { Station } from "./types";

const root = new URL("../../", import.meta.url);
const read = (p: string) => readFileSync(new URL(p, root), "utf8");
const index = JSON.parse(read("web/src/test/fixtures/forecast.json")) as ForecastIndex;
const detail = JSON.parse(read("web/src/test/fixtures/490_ID.json")) as Detail;

/** The scheduled job's Open-Meteo forecast query for these stations, from pipeline/openmeteo.py. */
function pythonQuery(stations: { lat: number; lon: number; elev: number }[], models: string[]): Record<string, string> {
  const code = [
    "import json, sys",
    "sys.path.insert(0, 'pipeline')",
    "import openmeteo",
    "a = json.loads(sys.argv[1])",
    "q = openmeteo.forecast_query(a['s'], a['m'])",
    "print(json.dumps({k: str(v) for k, v in q.items()}))",
  ].join("\n");
  const out = execFileSync("python3", ["-c", code, JSON.stringify({ s: stations, m: models })], {
    cwd: new URL(".", root),
    encoding: "utf8",
  });
  return JSON.parse(out);
}

const browserQuery = (s: { lat: number; lon: number; elev: number }, models: string[]) =>
  Object.fromEntries(new URL(openMeteoUrl(s, models)).searchParams);

describe("Refresh asks Open-Meteo for exactly what the scheduled job asks for", () => {
  const models = (index.models ?? []).map((m) => m.id);

  it.each([
    { lat: 43.87, lon: -114.71, elev: 8790 },
    { lat: 44.30278, lon: -115.23472, elev: 6370 },
    { lat: 47.4, lon: -116.1, elev: 5025 },
  ])("same query for %o", (s) => {
    expect(browserQuery(s, models)).toEqual(pythonQuery([s], models));
  });

  // Python round() is round-half-to-even, Math.round is half-up: 8,125 ft is exactly 2,476.5 m.
  // Confirmed divergence (1 m), kept as an expected failure so the report's claim stays reproducible.
  it.fails("same elevation at a half-meter boundary (8,125 ft)", () => {
    const s = { lat: 43.5, lon: -114.5, elev: 8125 };
    expect(browserQuery(s, models).elevation).toBe(pythonQuery([s], models).elevation);
  });

  it("requests every hourly variable the engine reads", () => {
    // engine/src/hourly.rs reads these by name; a variable it reads but the URL doesn't request is silently empty.
    const rs = read("engine/src/hourly.rs");
    const used = new Set<string>();
    for (const m of rs.matchAll(/hourly\("(\w+)", "(\w+)"\)/g)) [m[1], m[2]].forEach((v) => used.add(v));
    for (const m of rs.matchAll(/var\("(\w+)"\)/g)) used.add(m[1]);
    expect(used.size).toBeGreaterThanOrEqual(5);
    const asked = new Set(browserQuery({ lat: 43.87, lon: -114.71, elev: 8790 }, models).hourly.split(","));
    expect([...used].filter((v) => !asked.has(v))).toEqual([]);
  });
});

describe("next72 follows the engine's 90% coverage rule", () => {
  // engine/src/blend.rs `window`: `have.len() * 10 < hours * 9` -> None, i.e. at least 65 of 72 hours.
  // engine/tests/contract_maintainer.rs pins the same numbers on the Rust side.
  const h0 = 1_797_577_200;
  const site = (missing: number): IndexSite => ({
    f3: null, lo3: null, hi3: null, h0, top: null,
    s: Array.from({ length: 100 }, (_, i) => (i >= 10 && i < 10 + missing ? null : 0.1)),
  });
  const now = (h0 - 3600) * 1000;

  it("65 of 72 hours is enough, 64 is not", () => {
    expect(next72(site(7), now)).not.toBeNull();
    expect(next72(site(8), now)).toBeNull();
  });

  it("sums s[0..72) when the clock is at the start of the first hour (s[i] ends at h0 + i hours)", () => {
    // The synthetic Galena fixture spreads each day's snow evenly over its hours, so a one-hour misalignment
    // between engine and browser barely changes its totals. Distinct values per hour pin the alignment.
    const s: IndexSite = { f3: null, lo3: null, hi3: null, h0, top: null, s: Array.from({ length: 100 }, (_, i) => i) };
    expect(next72(s, now)).toBe((71 * 72) / 2);
    expect(next72(s, now + 1)).toBe((72 * 73) / 2); // any time inside the hour rounds up to the next one
  });

  it("matches the engine's published 72-hour total at build time to the tenth", () => {
    const s = index.sites!["490:ID:SNTL"];
    expect(Math.abs(next72(s, Date.parse(index.built))! - s.f3!)).toBeLessThanOrEqual(0.1);
  });
});

describe("strings the engine emits", () => {
  it("WIND_LOADING is the tag the engine writes", () => {
    const tags = new Set(detail.blend.days.flatMap((d) => d.tags));
    expect(tags.has(WIND_LOADING)).toBe(true);
  });
});

describe("stale threshold matches pipeline/metrics.py (> 2 days, spec Q4)", () => {
  const st = { t: "1:ID:SNTL", name: "x", st: "ID", elev: 1, lat: 0, lon: 0, depth: 1, dDepth3: 0, dDepth7: 0,
    swe: 1, dSwe7: 0, pctMed: 100, tmax3: 0, tmin3: 0, asof: "2026-12-01", stale: true } as Station;
  const live = (at: string): Live => ({ depth: 1, swe: 1, dDepth24: 0, dDepth3: 0, at, fetched: 0 });

  it("two days old is not stale, three days is", () => {
    expect(applyLive(st, live("2026-12-10 23:00"), "2026-12-12").stale).toBe(false);
    expect(applyLive(st, live("2026-12-09 23:00"), "2026-12-12").stale).toBe(true);
  });
});

describe("forecast.ts types match the engine's real JSON (the fixtures)", () => {
  // No shared schema: forecast.ts hand-copies engine/src/publish.rs and blend.rs. Check field names both ways.
  const src = read("web/src/forecast.ts");
  const fields = (name: string) => {
    const m = src.match(new RegExp(`export type ${name} = \\{([^\\n]*?)\\};`)) ??
      src.match(new RegExp(`export type ${name} = \\{\\n([\\s\\S]*?)\\n\\};`));
    let body = m![1].replace(/\/\*\*[\s\S]*?\*\//g, "").replace(/\/\/[^\n]*/g, "");
    while (/\{[^{}]*\}/.test(body)) body = body.replace(/\{[^{}]*\}/g, "");
    return [...body.matchAll(/(\w+)(\??):/g)].map((x) => ({ key: x[1], optional: x[2] === "?" }));
  };
  const site = index.sites!["490:ID:SNTL"];
  const day = detail.blend.days[2];
  it.each([
    ["ForecastIndex", index], ["IndexSite", site], ["Detail", detail], ["Blend", detail.blend], ["Day", day],
    ["BoardRow", detail.board[0]], ["Context", detail.ctx], ["Params", detail.params], ["Hourly", detail.hourly],
    ["Window", detail.blend.next72], ["WindDay", day.wind], ["ModelDay", day.m.gfs_seamless],
    ["PooledRow", index.skill!.models[0]], ["BlendScore", index.skill!.blend], ["Graded", detail.graded],
  ] as [string, object][])("%s", (name, obj) => {
    const f = fields(name);
    const keys = Object.keys(obj);
    expect(keys.filter((k) => !f.some((x) => x.key === k))).toEqual([]);
    expect(f.filter((x) => !x.optional && !keys.includes(x.key)).map((x) => x.key)).toEqual([]);
  });
});

// Loop-2 upstream-good-citizen repros (review only). Browser calls to Open-Meteo after a failed or rate-limited
// answer. Same harness as panel.races.test.tsx: engine and network stubbed; nothing real is called.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type Harness } from "./test/hooks-harness";
import type { Engine } from "./engine";
import type { Detail, ForecastIndex, Hourly } from "./forecast";
import type { Reachable, Series } from "./types";
import indexJson from "./test/fixtures/forecast.json";
import detailJson from "./test/fixtures/490_ID.json";

vi.mock("react", async (orig) => ({
  ...(await orig<typeof import("react")>()),
  ...(await import("./test/hooks-harness")).hooks,
}));
const engineState = vi.hoisted(() => ({ load: vi.fn() }));
vi.mock("./engine", () => ({ loadEngine: engineState.load }));

const index = indexJson as unknown as ForecastIndex;
const galena = detailJson as unknown as Detail;
// Bogus Basin: the same shape with its own, much smaller numbers, so the two can't be confused on screen.
const bogus: Detail = {
  ...galena,
  t: "978:ID:SNTL",
  name: "Bogus Basin",
  blend: { ...galena.blend, next72: galena.blend.next72 && { ...galena.blend.next72, snow: 2.9, lo: 1, hi: 4 } },
};
const BUILT_MS = galena.built * 1000;
const OPEN_METEO = "open-meteo.com";

const site = (t: string, name: string): Reachable => ({
  t, name, st: "ID", elev: 8000, lat: 43.8, lon: -115,
  depth: 40, dDepth3: 2, dDepth7: 4, swe: 10, dSwe7: 1, pctMed: 90, tmax3: 28, tmin3: 12,
  asof: "2026-12-18", stale: false, hrs: 2.5,
});
const A = site("490:ID:SNTL", "Galena Summit");
const B = site("978:ID:SNTL", "Bogus Basin");

let urls: string[] = [];
let blended: Hourly[] = [];
const A_RUN: Hourly = { t0: 1, m: { a_run: { p: [], t: [] } } };
const fakeEngine: Engine = {
  version: "test",
  fromOpenMeteo: () => A_RUN,
  blend: (h) => {
    blended.push(h);
    return galena.blend;
  },
};

type Routes = Partial<Record<"490" | "978" | "om" | "s490" | "s978", () => Promise<Response>>>;
const ok = (v: unknown) => Promise.resolve(new Response(JSON.stringify(v)));
function stub(r: Routes = {}) {
  vi.stubGlobal("fetch", vi.fn((input: string) => {
    const url = String(input);
    urls.push(url);
    if (url.includes(OPEN_METEO)) return (r.om ?? (() => ok({})))();
    if (url.endsWith("data/forecast/490_ID.json")) return (r["490"] ?? (() => ok(galena)))();
    if (url.endsWith("data/forecast/978_ID.json")) return (r["978"] ?? (() => ok(bogus)))();
    if (url.endsWith("data/series/490_ID.json")) return (r.s490 ?? (() => ok(series(60))))();
    if (url.endsWith("data/series/978_ID.json")) return (r.s978 ?? (() => ok(series(2))))();
    return Promise.resolve(new Response("{}", { status: 404 }));
  }));
}
const series = (v: number): Series => ({
  t: "", name: "", wy: 2027,
  cur: { swe: [v, v], depth: [] }, prev: { swe: [v], depth: [] }, median: { swe: [v] },
});

async function panel(props: { site: Reachable; refreshTick?: number; forecast?: ForecastIndex | null }): Promise<Harness> {
  const { default: ForecastPanel } = await import("./components/ForecastPanel");
  const h = mount(ForecastPanel, { forecast: index, refreshTick: 0, ...props });
  await h.settle(100);
  return h;
}
const omCalls = () => urls.filter((u) => u.includes(OPEN_METEO)).length;
const limited = () =>
  Promise.resolve(
    new Response(JSON.stringify({ error: true, reason: "Minutely API request limit exceeded. Please try again in one minute." }), {
      status: 429,
      headers: { "Retry-After": "60" },
    }),
  );

beforeEach(() => {
  vi.resetModules();
  vi.useFakeTimers({ now: BUILT_MS + 3600_000 });
  urls = [];
  blended = [];
  engineState.load.mockReset();
  engineState.load.mockResolvedValue(fakeEngine);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("Open-Meteo after a 429 (P15, F23)", () => {
  it("ten Refresh taps, one a second, while Open-Meteo answers 429 with Retry-After: 60", async () => {
    stub({ om: limited });
    const h = await panel({ site: A });
    for (let tick = 1; tick <= 10; tick++) {
      h.setProps({ refreshTick: tick });
      await h.settle(1000);
    }
    expect(h.text()).toContain("Minutely API request limit exceeded");
    // Good citizen: a rate-limit answer (or any failure) should hold further taps for a while, as a success does
    // for REFRESH_COOLDOWN_MS. Today every tap sends a new request (weight 4 calls each: 5 variables x 8 models).
    expect(omCalls()).toBeLessThanOrEqual(2);
  });

  it("reopening a site with a late build while Open-Meteo is failing asks again on every open", async () => {
    stub({ om: limited });
    vi.setSystemTime(BUILT_MS + 7 * 3600_000); // published build is > 6 h old: each open auto-refreshes
    for (let k = 0; k < 5; k++) {
      await panel({ site: A });
      await (await panel({ site: B })).settle(100);
    }
    // A success is reused for an hour (REUSE_ON_OPEN_MS); a failure is not remembered at all.
    expect(omCalls()).toBeLessThanOrEqual(2);
  });
});

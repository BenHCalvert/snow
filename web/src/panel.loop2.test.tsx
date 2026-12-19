// Forecast panel fixes from the loop-2 review (confused client CC2-2 to CC2-5). Runs ForecastPanel on the hook
// harness (test/hooks-harness.ts) with the engine and the network stubbed, like panel.races.test.tsx.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { findAll, mount, type Harness } from "./test/hooks-harness";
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

async function panel(props: { site: Reachable; refreshTick?: number; openTick?: number; forecast?: ForecastIndex | null }): Promise<Harness> {
  const { default: ForecastPanel } = await import("./components/ForecastPanel");
  const h = mount(ForecastPanel, { forecast: index, refreshTick: 0, ...props });
  await h.settle(100);
  return h;
}
const omCalls = () => urls.filter((u) => u.includes(OPEN_METEO)).length;
/** The "Next 72 hours" total in the panel's header. */
const next72 = (h: Harness) => {
  const head = findAll(h.tree, (e) => e.props.className === "fc-head")[0];
  return head && String(findAll(head, (e) => e.type === "strong")[0]?.props.children);
};
const chips = (h: Harness) => findAll(h.tree, (e) => e.type === "button" && e.props.className === "chip");
const chipText = (h: Harness) => chips(h).map((c) => JSON.stringify(c.props.children));

beforeEach(() => {
  vi.resetModules(); // a fresh session cache of model runs per test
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

describe("Refresh tapped before the panel or the forecast index has loaded (CC2-2)", () => {
  it("a tap while the detail view's code was loading is applied once the forecast is in", async () => {
    stub();
    // The site opened at tick 0; Refresh was tapped (tick 1) before the panel mounted.
    const h = await panel({ site: A, openTick: 0, refreshTick: 1 });
    expect(omCalls()).toBe(1);
    expect(h.text()).toContain("Re-blended in your browser");
  });

  it("taps from before the site was opened are not applied", async () => {
    stub();
    await panel({ site: A, openTick: 3, refreshTick: 3 });
    expect(omCalls()).toBe(0);
  });

  it("a tap while forecast.json was loading is applied once it arrives", async () => {
    stub();
    const h = await panel({ site: A, openTick: 0, forecast: null });
    h.setProps({ refreshTick: 1 });
    await h.settle(100);
    expect(omCalls()).toBe(0);
    h.setProps({ forecast: index });
    await h.settle(100);
    expect(omCalls()).toBe(1);
    expect(h.text()).toContain("Re-blended in your browser");
  });
});

describe("Model chips match the numbers shown (CC2-3)", () => {
  it("while the engine loads, the chips can't be turned off; if it then fails, none says off", async () => {
    stub();
    let resolve: (e: Engine | null) => void = () => {};
    engineState.load.mockReturnValue(new Promise((r) => (resolve = r)));
    const h = await panel({ site: A });
    expect(chips(h).length).toBeGreaterThan(1);
    for (const c of chips(h)) {
      expect(c.props.disabled).toBe(true);
      expect(String(c.props.title)).toContain("Loading the in-browser engine");
    }
    for (const c of chips(h).slice(0, 4)) {
      (c.props.onClick as () => void)();
      h.flush();
    }
    resolve(null);
    await h.settle(100);
    expect(chipText(h).some((t) => t.includes('"off"'))).toBe(false);
    expect(chips(h).every((c) => c.props.disabled === true && c.props["aria-pressed"] === true)).toBe(true);
    expect(next72(h)).toBe('16"');
  });

  it("after a re-blend fails, the chips show every model in and stay put", async () => {
    stub();
    engineState.load.mockResolvedValue({ ...fakeEngine, blend: () => { throw new Error("boom"); } });
    vi.spyOn(console, "warn").mockImplementation(() => {});
    const h = await panel({ site: A });
    (chips(h)[0].props.onClick as () => void)();
    await h.settle(10);
    expect(chipText(h).some((t) => t.includes('"off"'))).toBe(false);
    expect(chips(h).every((c) => c.props.disabled === true && c.props["aria-pressed"] === true)).toBe(true);
    expect(String(chips(h)[0].props.title)).toContain("couldn't be recomputed");
    expect(next72(h)).toBe('16"');
  });
});

describe("Days the models left on don't cover (CC2-4)", () => {
  it("says so, with a way back to every model", async () => {
    stub();
    // With models off, the engine leaves the later days empty (HRRR alone covers about two days).
    const partial: Engine = {
      ...fakeEngine,
      blend: (_h, _p, _c, _n, disabled) =>
        disabled.length ? { ...galena.blend, next72: null, days: galena.blend.days.map((d, i) => (i >= 2 ? { ...d, snow: null, lo: null, hi: null } : d)) } : galena.blend,
    };
    engineState.load.mockResolvedValue(partial);
    const h = await panel({ site: A });
    expect(h.text()).not.toContain("No model left on covers");
    (chips(h)[0].props.onClick as () => void)();
    h.flush();
    expect(h.text()).toMatch(/No model left on covers (Sat 19|Tomorrow)/);
    const back = findAll(h.tree, (e) => e.type === "button" && e.props.children === "Use all models");
    expect(back.length).toBeGreaterThan(0);
    (back[0].props.onClick as () => void)();
    h.flush();
    expect(h.text()).not.toContain("No model left on covers");
  });
});

describe("A panel left while the engine loads sends nothing (CC2-5)", () => {
  it("only the station still open asks Open-Meteo", async () => {
    stub();
    vi.setSystemTime(BUILT_MS + 7 * 3600_000); // late build: each open refreshes once
    let resolve: (e: Engine | null) => void = () => {};
    engineState.load.mockReturnValue(new Promise((r) => (resolve = r)));
    const h = await panel({ site: A });
    h.setProps({ site: B });
    await h.settle(100);
    expect(omCalls()).toBe(0);
    resolve(fakeEngine);
    await h.settle(100);
    expect(omCalls()).toBe(1);
  });
});

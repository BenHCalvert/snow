// Races and repeated input in the detail view (adversarial review, confused client and upstream good citizen:
// CC-1, CC-2, CC-7, U5, U7; spec auditor SA-1). Runs ForecastPanel and SiteDetail on the hook harness
// (test/hooks-harness.ts) with the engine and the network stubbed. Fixtures are real engine output for Galena Summit.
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

/** A response the test releases by hand, to make it arrive late. */
function later() {
  let release = () => {};
  const p = new Promise<void>((r) => (release = r));
  return { release, wait: <T,>(v: () => T) => p.then(v) };
}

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
/** The "Next 72 hours" total in the panel's header. */
const next72 = (h: Harness) => {
  const head = findAll(h.tree, (e) => e.props.className === "fc-head")[0];
  return head && String(findAll(head, (e) => e.type === "strong")[0]?.props.children);
};
const rowLabels = (h: Harness) =>
  findAll(h.tree, (e) => e.type === "th" && e.props.scope === "row").map((e) => String(e.props.children));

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

describe("Switching stations mid-load (CC-1, T4)", () => {
  it("drops the first station's forecast when it arrives after the second one is open", async () => {
    const slow = later();
    stub({ "490": () => slow.wait(() => new Response(JSON.stringify(galena))) });
    const h = await panel({ site: A });
    h.setProps({ site: B });
    await h.settle(100);
    expect(next72(h)).toBe('2.9"');
    slow.release();
    await h.settle(100);
    expect(next72(h)).toBe('2.9"');
  });

  it("drops the first station's season chart when it arrives after the second one is open", async () => {
    const slow = later();
    stub({ s490: () => slow.wait(() => new Response(JSON.stringify(series(60)))) });
    const { default: SiteDetail } = await import("./components/SiteDetail");
    const h = mount(SiteDetail, { site: A, forecast: index, refreshTick: 0, onClose: () => {} });
    await h.settle(100);
    h.setProps({ site: B });
    await h.settle(100);
    slow.release();
    await h.settle(100);
    const chart = findAll(h.tree, (e) => Array.isArray(e.props.data) && "thisYear" in ((e.props.data as object[])[0] ?? {}))[0];
    expect((chart.props.data as { thisYear: number }[])[0].thisYear).toBe(2);
  });
});

describe("Refresh for one station never lands on another (CC-2, C27)", () => {
  it("a model run fetched for A is not blended into B", async () => {
    const slow = later();
    stub({ om: () => slow.wait(() => new Response("{}")) });
    const h = await panel({ site: A });
    h.setProps({ refreshTick: 1 });
    await h.settle(100);
    expect(omCalls()).toBe(1);
    h.setProps({ site: B });
    await h.settle(100);
    slow.release();
    await h.settle(100);
    expect(blended).toEqual([]);
    expect(next72(h)).toBe('2.9"');
    expect(h.text()).not.toContain("Re-blended");
    expect(h.text()).toContain("Updated");
  });
});

describe("Refresh while the forecast is still loading (CC-7)", () => {
  it("waits for the forecast and then fetches the latest run", async () => {
    const slow = later();
    stub({ "490": () => slow.wait(() => new Response(JSON.stringify(galena))) });
    const h = await panel({ site: A });
    h.setProps({ refreshTick: 1 });
    await h.settle(100);
    expect(omCalls()).toBe(0);
    slow.release();
    await h.settle(100);
    expect(omCalls()).toBe(1);
    expect(h.text()).toContain("Re-blended in your browser");
  });
});

describe("Open-Meteo calls from repeated taps and reopening (U5, U7, P15)", () => {
  it("taps while a run is in flight send no more requests, and a tap within a minute of a run reuses it", async () => {
    const slow = later();
    stub({ om: () => slow.wait(() => new Response("{}")) });
    const h = await panel({ site: A });
    for (const tick of [1, 2, 3]) {
      h.setProps({ refreshTick: tick });
      await h.settle(50);
    }
    expect(omCalls()).toBe(1);
    slow.release();
    await h.settle(100);
    h.setProps({ refreshTick: 4 });
    await h.settle(100);
    expect(omCalls()).toBe(1);
    expect(h.text()).toContain("Re-blended in your browser");
    await h.settle(61_000);
    h.setProps({ refreshTick: 5 });
    await h.settle(100);
    expect(omCalls()).toBe(2);
  });

  it("reopening a site whose late build was just re-blended reuses that run for an hour", async () => {
    stub();
    vi.setSystemTime(BUILT_MS + 7 * 3600_000); // build is late: opening auto-refreshes once
    await panel({ site: A });
    expect(omCalls()).toBe(1);
    const again = await panel({ site: A });
    expect(omCalls()).toBe(1);
    expect(again.text()).toContain("Re-blended in your browser");
    vi.setSystemTime(BUILT_MS + 8.5 * 3600_000);
    await panel({ site: A });
    expect(omCalls()).toBe(2);
  });
});

describe("Day labels after the station's midnight (SA-1)", () => {
  it("labels the station's today as Today, not the build's", async () => {
    stub();
    // Built 10:30 PM MST Dec 17; opened 1:00 AM MST Dec 18, before any auto-refresh.
    vi.setSystemTime(Date.UTC(2026, 11, 18, 8, 0));
    const h = await panel({ site: A });
    expect(rowLabels(h).slice(0, 3)).toEqual(["Thu 17", "Today", "Tomorrow"]);
  });

  it("keeps the build's labels before midnight", async () => {
    stub();
    vi.setSystemTime(Date.UTC(2026, 11, 18, 6, 0)); // 11 PM MST Dec 17
    const h = await panel({ site: A });
    expect(rowLabels(h).slice(0, 2)).toEqual(["Today", "Tomorrow"]);
  });
});

describe("Coverage messages (F10, C43, CC-9)", () => {
  it("an Idaho station missing from the forecast is told it's unavailable, not that Idaho is next", async () => {
    stub();
    const h = await panel({ site: site("312:ID:SNTL", "Uncovered Idaho") });
    expect(h.text()).not.toContain("next on the list");
    expect(h.text()).toContain("isn't available for this station");
  });
});

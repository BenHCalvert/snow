// The page shell under odd input and flaky upstreams (adversarial review: confused client CC-5, CC-8; hostile data
// source H2, H3). App runs on the hook harness (test/hooks-harness.ts) with the network
// stubbed; the map and the detail view are kept as elements so their props can be checked.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { findAll, mount, type Harness } from "./test/hooks-harness";
import type { ForecastIndex } from "./forecast";
import type { Hub, Reachable, Station } from "./types";

vi.mock("react", async (orig) => ({
  ...(await orig<typeof import("react")>()),
  ...(await import("./test/hooks-harness")).hooks,
}));
vi.mock("./components/SnowMap", () => ({ default: function SnowMap() { return null; } }));
vi.mock("./components/SiteDetail", () => ({ default: function SiteDetail() { return null; } }));

const NRCS = "wcc.sc.egov.usda.gov";
const station = (i: number, over: Partial<Station> = {}): Station => ({
  t: `${i}:ID:SNTL`, name: `Site ${i}`, st: "ID", elev: 7000, lat: 44, lon: -115,
  depth: 20 + i, dDepth3: 1, dDepth7: 2, swe: 4, dSwe7: 0.5, pctMed: 80, tmax3: 30, tmin3: 10,
  asof: "2026-12-18", stale: false, ...over,
});
// Boise reaches station i in (i + 1) / 2 hours (0.5 .. 6).
const STATIONS = Array.from({ length: 12 }, (_, i) => station(i));
const hubFor = (list: Station[]): Hub[] => [
  { id: "boise", name: "Boise, ID", lat: 43.6, lon: -116.2, drive: Object.fromEntries(list.map((s, i) => [s.t, (i + 1) / 2])) },
];
const META = { built: "2026-12-18T05:30+00:00", wy: 2027, stations: 12, reporting: 12 };

let urls: string[] = [];
let replaced: string[] = [];
const respond = (body: unknown, status = 200) =>
  Promise.resolve(new Response(typeof body === "string" ? body : JSON.stringify(body), { status }));
const nrcsOk = (url: string) =>
  respond(new URL(url).searchParams.get("stationTriplets")!.split(",").map((t) => ({
    stationTriplet: t,
    data: [{ stationElement: { elementCode: "SNWD" }, values: [{ date: "2026-12-18 10:00", value: 30 }] }],
  })));

type Route = (url: string) => Promise<Response> | undefined;
async function open(search: string, o: { route?: Route; stations?: unknown; hubs?: Hub[] } = {}): Promise<Harness> {
  vi.stubGlobal("location", { search });
  vi.stubGlobal("history", { replaceState: (_: unknown, __: string, u: string) => replaced.push(u) });
  vi.stubGlobal("fetch", vi.fn((input: string) => {
    const url = String(input);
    urls.push(url);
    const custom = o.route?.(url);
    if (custom) return custom;
    if (url.includes(NRCS)) return nrcsOk(url);
    if (url.endsWith("data/stations.json")) return respond(o.stations ?? STATIONS);
    if (url.endsWith("data/hubs.json")) return respond(o.hubs ?? hubFor(STATIONS));
    if (url.endsWith("data/meta.json")) return respond(META);
    return respond({}, 404);
  }));
  vi.resetModules();
  const { default: App } = await import("./App");
  const h = mount(App, {});
  await h.settle(500);
  return h;
}

const lastUrl = () => new URLSearchParams(replaced[replaced.length - 1]);
const byName = (h: Harness, name: string) => findAll(h.tree, (e) => typeof e.type === "function" && e.type.name === name);
const slide = async (h: Harness, v: string) => {
  (findAll(h.tree, (e) => e.type === "input" && e.props.type === "range")[0].props.onChange as (e: unknown) => void)({ target: { value: v } });
  await h.settle(500);
};

beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-18T12:00:00Z") });
  vi.spyOn(console, "warn").mockImplementation(() => {});
  urls = [];
  replaced = [];
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("A site out of range (CC-8, T4)", () => {
  it("is dropped from the URL and doesn't pop open when the range widens", async () => {
    const h = await open("?from=boise&hours=2&metric=depth&site=7:ID:SNTL"); // station 7 is 4 h away
    expect(byName(h, "SiteDetail")).toHaveLength(0);
    expect(lastUrl().get("site")).toBeNull();
    await slide(h, "4");
    expect(byName(h, "SiteDetail")).toHaveLength(0);
    expect(lastUrl().get("site")).toBeNull();
  });

  it("an open site that leaves the range closes and leaves the URL", async () => {
    const h = await open("?from=boise&hours=4&metric=depth&site=7:ID:SNTL");
    expect(byName(h, "SiteDetail")).toHaveLength(1);
    expect(lastUrl().get("site")).toBe("7:ID:SNTL");
    await slide(h, "2");
    await slide(h, "4");
    expect(byName(h, "SiteDetail")).toHaveLength(0);
    expect(lastUrl().get("site")).toBeNull();
  });
});

describe("Bad published data in the browser (H2, H3, T5, T12)", () => {
  it("one station with an impossible latitude is skipped; the rest are listed and mapped", async () => {
    const list = [...STATIONS.slice(0, 3), station(3, { lat: 91 }), station(4, { lon: 1e999 })];
    const h = await open("?from=boise&hours=8&metric=depth", { stations: list, hubs: hubFor(list) });
    const sites = byName(h, "SnowMap")[0].props.sites as Reachable[];
    expect(sites.map((s) => s.t).sort()).toEqual(["0:ID:SNTL", "1:ID:SNTL", "2:ID:SNTL"]);
    expect(h.text()).toContain("3 SNOTEL sites within 8 hr");
  });

  it("a stations.json the browser can't parse (a bare Infinity) shows the error screen, not a blank page", async () => {
    const h = await open("?from=boise&hours=4&metric=depth", {
      route: (u) => (u.endsWith("stations.json") ? respond('[{"t":"1:ID:SNTL","lat":Infinity}]') : undefined),
    });
    expect(h.text()).toContain("Couldn't load snow data");
  });

  it("the map sits inside an error boundary, so a map error can't blank the page", async () => {
    const h = await open("?from=boise&hours=4&metric=depth");
    const boundary = findAll(h.tree, (e) => typeof e.type === "function" && e.type.name === "ErrorBoundary"
      && findAll(e.props.children, (c) => typeof c.type === "function" && c.type.name === "SnowMap").length > 0);
    expect(boundary).toHaveLength(1);
  });
});

describe("forecast.json missing (CC-5, F31)", () => {
  it("the detail view is told the forecast is unavailable instead of loading forever", async () => {
    const h = await open("?from=boise&hours=4&metric=fcst3&site=3:ID:SNTL");
    const f = byName(h, "SiteDetail")[0].props.forecast as ForecastIndex;
    expect(f.status).toBe("unavailable");
    expect(h.text()).toContain("The forecast isn't available right now");
  });
});

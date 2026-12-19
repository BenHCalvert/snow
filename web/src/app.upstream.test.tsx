// NRCS load from the page (adversarial review, upstream good citizen U5, U8). App runs on the hook harness
// (test/hooks-harness.ts) with the network stubbed; the map and the detail view are kept as elements.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { findAll, mount, type Harness } from "./test/hooks-harness";
import type { Hub, Station } from "./types";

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

const nrcsCalls = () => urls.filter((u) => u.includes(NRCS));
const click = async (h: Harness, el: { props: Record<string, unknown> }) => {
  (el.props.onClick as () => void)();
  await h.settle(500);
};
const refresh = (h: Harness) => findAll(h.tree, (e) => e.type === "button" && e.props.className === "refresh")[0];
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

describe("NRCS load from Refresh and range changes (U5, U8)", () => {
  it("Refresh within a minute of a good fetch asks NRCS for nothing new; after a minute it asks again", async () => {
    const h = await open("?from=boise&hours=4&metric=depth");
    expect(nrcsCalls()).toHaveLength(1);
    for (let k = 0; k < 5; k++) await click(h, refresh(h));
    expect(nrcsCalls()).toHaveLength(1);
    await h.settle(60_000);
    await click(h, refresh(h));
    expect(nrcsCalls()).toHaveLength(2);
  });

  it("during an NRCS outage a range change doesn't resend the stations that just failed; Retry does", async () => {
    const h = await open("?from=boise&hours=2&metric=depth", { route: (u) => (u.includes(NRCS) ? respond("", 503) : undefined) });
    expect(nrcsCalls()).toHaveLength(1);
    await slide(h, "3");
    expect(nrcsCalls()).toHaveLength(2);
    const second = new URL(nrcsCalls()[1]).searchParams.get("stationTriplets")!.split(",");
    expect(second.sort()).toEqual(["4:ID:SNTL", "5:ID:SNTL"]);
    expect(h.text()).toContain("Retry");
    await click(h, refresh(h));
    expect(nrcsCalls()).toHaveLength(3);
    expect(new URL(nrcsCalls()[2]).searchParams.get("stationTriplets")!.split(",")).toHaveLength(6);
  });
});

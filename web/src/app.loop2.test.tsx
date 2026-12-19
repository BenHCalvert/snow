// App fixes from the loop-2 review: NRCS Retry backs off during an outage (UGC2-5), the forecast ranking says it's
// loading while forecast.json loads (CC2-7), the open site gets the Refresh count it was opened at (CC2-2), and the
// first live fetch and the detail-code prefetch wait for the first map (O13, O14). App
// runs on the hook harness (test/hooks-harness.ts) with the network stubbed; the map and the detail view are kept as
// elements.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { findAll, mount, type Harness } from "./test/hooks-harness";
import type { Hub, Station } from "./types";

vi.mock("react", async (orig) => ({
  ...(await orig<typeof import("react")>()),
  ...(await import("./test/hooks-harness")).hooks,
}));
vi.mock("./components/SnowMap", () => ({ default: function SnowMap() { return null; } }));
const detailCode = { loads: 0 };
/** The detail view's module, counting each time its code is loaded. */
const detailModule = () => {
  detailCode.loads++;
  return { default: function SiteDetail() { return null; } };
};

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
async function open(search: string, o: { route?: Route; stations?: unknown; hubs?: Hub[]; wait?: number } = {}): Promise<Harness> {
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
  detailCode.loads = 0;
  vi.doMock("./components/SiteDetail", detailModule); // registered again, so each test counts its own loads
  const { default: App } = await import("./App");
  const h = mount(App, {});
  await h.settle(o.wait ?? 500);
  return h;
}

const nrcsCalls = () => urls.filter((u) => u.includes(NRCS));
const click = async (h: Harness, el: { props: Record<string, unknown> }) => {
  (el.props.onClick as () => void)();
  await h.settle(500);
};
const refresh = (h: Harness) => findAll(h.tree, (e) => e.type === "button" && e.props.className === "refresh")[0];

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

const down: Route = (u) => (u.includes(NRCS) ? respond("", 503) : undefined);
const byName = (h: Harness, name: string) => findAll(h.tree, (e) => typeof e.type === "function" && e.type.name === name);

describe("Retry during an NRCS outage (UGC2-5)", () => {
  it("asks again at once after a first failure, then waits longer after each failure in a row", async () => {
    const h = await open("?from=boise&hours=2&metric=depth", { route: down });
    expect(nrcsCalls()).toHaveLength(1);
    expect(h.text()).toContain("Retry");
    await click(h, refresh(h));
    expect(nrcsCalls()).toHaveLength(2);
    for (let k = 0; k < 5; k++) await click(h, refresh(h));
    expect(nrcsCalls()).toHaveLength(2);
    await h.settle(10_000);
    await click(h, refresh(h));
    expect(nrcsCalls()).toHaveLength(3);
    await h.settle(10_000);
    await click(h, refresh(h));
    expect(nrcsCalls()).toHaveLength(3);
    await h.settle(10_000);
    await click(h, refresh(h));
    expect(nrcsCalls()).toHaveLength(4);
  });

  it("twenty taps in ten seconds during an outage add at most two request sets", async () => {
    const h = await open("?from=boise&hours=2&metric=depth", { route: down });
    for (let k = 0; k < 20; k++) {
      (refresh(h).props.onClick as () => void)();
      await h.settle(500);
    }
    expect(nrcsCalls().length).toBeLessThanOrEqual(3); // the open, the first Retry, one after 10 s
  });

  it("once NRCS answers, the next failure starts the backoff over", async () => {
    let up = false;
    const h = await open("?from=boise&hours=2&metric=depth", { route: (u) => (u.includes(NRCS) && !up ? respond("", 503) : undefined) });
    await click(h, refresh(h)); // second failure in a row
    up = true;
    await h.settle(10_000);
    await click(h, refresh(h));
    expect(h.text()).toContain("Live hourly readings");
    const n = nrcsCalls().length;
    up = false;
    await h.settle(60_000);
    await click(h, refresh(h)); // fails: first failure again
    await click(h, refresh(h)); // so Retry asks at once
    expect(nrcsCalls()).toHaveLength(n + 2);
  });
});

describe("The forecast ranking while forecast.json loads (CC2-7)", () => {
  it("says it's loading, not that the forecast is unavailable", async () => {
    let release: (r: Response) => void = () => {};
    const h = await open("?from=boise&hours=4&metric=fcst3", {
      route: (u) => (u.endsWith("data/forecast.json") ? new Promise<Response>((r) => (release = r)) : undefined),
    });
    expect(h.text()).toContain("Loading the forecast…");
    expect(h.text()).not.toContain("isn't available right now");
    release(new Response("{}", { status: 404 }));
    await h.settle(100);
    expect(h.text()).toContain("The forecast isn't available right now");
    expect(h.text()).not.toContain("Loading the forecast…");
  });
});

describe("Refresh count at open (CC2-2)", () => {
  it("the open site gets the Refresh count it was opened at, so a tap while it loads isn't lost", async () => {
    const h = await open("?from=boise&hours=4&metric=depth");
    await click(h, refresh(h)); // a tap with no site open
    const list = findAll(h.tree, (e) => e.type === "button" && e.props.onClick != null && e.props.className == null);
    (list[0].props.onClick as () => void)();
    h.flush();
    expect(byName(h, "SiteDetail")[0].props).toMatchObject({ refreshTick: 1, openTick: 1 });
    await h.settle(61_000);
    await click(h, refresh(h));
    expect(byName(h, "SiteDetail")[0].props).toMatchObject({ refreshTick: 2, openTick: 1 });
  });
});

describe("The first map gets the link to itself (O13, O14)", () => {
  const map = (h: Harness, state: string) => {
    (byName(h, "SnowMap")[0].props.onState as (s: string) => void)(state);
    h.flush();
  };

  it("live readings wait for the first map to draw, and the detail code for it to settle", async () => {
    const h = await open("?from=boise&hours=4&metric=depth", { wait: 0 });
    map(h, "drawing");
    await h.settle(3000);
    expect(nrcsCalls()).toHaveLength(0);
    expect(detailCode.loads).toBe(0);
    map(h, "drawn");
    await h.settle(500);
    expect(nrcsCalls()).toHaveLength(1);
    expect(detailCode.loads).toBe(0);
    map(h, "idle");
    await h.settle(10);
    expect(detailCode.loads).toBe(1);
  });

  it("a map that never finishes drawing holds live readings for at most 4 s and the detail code for 10 s", async () => {
    const h = await open("?from=boise&hours=4&metric=depth", { wait: 0 });
    map(h, "drawing");
    await h.settle(3500);
    expect(nrcsCalls()).toHaveLength(0);
    await h.settle(1000);
    expect(nrcsCalls()).toHaveLength(1);
    await h.settle(6000);
    expect(detailCode.loads).toBe(1);
  });

  it("a map that fails doesn't hold anything back", async () => {
    const h = await open("?from=boise&hours=4&metric=depth", { wait: 0 });
    map(h, "failed");
    await h.settle(500);
    expect(nrcsCalls()).toHaveLength(1);
    expect(detailCode.loads).toBe(1);
  });

  it("a shared link to a site starts downloading the detail code at once (O15)", async () => {
    const h = await open("?from=boise&hours=4&metric=depth&site=1:ID:SNTL", { wait: 0 });
    map(h, "drawing");
    await h.settle(10);
    expect(detailCode.loads).toBe(1);
  });
});

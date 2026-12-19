// Spec audit, loop 2 (SA2-4): stale fading counts the station's own days (C37, DECISIONS #5), as the pipeline does.
// App runs on the hook harness with the network stubbed, like app.test.tsx.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mount, type Harness } from "./test/hooks-harness";
import type { Hub, Station } from "./types";

vi.mock("react", async (orig) => ({
  ...(await orig<typeof import("react")>()),
  ...(await import("./test/hooks-harness")).hooks,
}));
vi.mock("./components/SnowMap", () => ({ default: function SnowMap() { return null; } }));
vi.mock("./components/SiteDetail", () => ({ default: function SiteDetail() { return null; } }));

// A Washington station (Pacific standard time) seen from Boise (Mountain time) half an hour after midnight.
const station: Station = {
  t: "1:WA:SNTL", name: "Quiet Ridge", st: "WA", elev: 5000, lat: 47, lon: -121,
  depth: 20, dDepth3: 0, dDepth7: 0, swe: 4, dSwe7: 0, pctMed: 80, tmax3: 30, tmin3: 10,
  asof: "2026-12-09", stale: false,
};
const hubs: Hub[] = [{ id: "boise", name: "Boise, ID", lat: 43.6, lon: -116.2, drive: { "1:WA:SNTL": 3 } }];
const NOW = "2026-12-12T07:30:00Z"; // 00:30 MST Dec 12 in Boise; 23:30 PST Dec 11 at the station

// Node reads TZ again whenever it changes, so the browser's local date can be set per test.
const env = (globalThis as unknown as { process: { env: Record<string, string | undefined> } }).process.env;
let tz: string | undefined;
beforeEach(() => {
  tz = env.TZ;
  env.TZ = "America/Boise";
  vi.useFakeTimers({ now: new Date(NOW) });
  vi.spyOn(console, "warn").mockImplementation(() => {});
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  env.TZ = tz;
});

async function open(): Promise<Harness> {
  vi.stubGlobal("location", { search: "?from=boise&hours=4" });
  vi.stubGlobal("history", { replaceState: () => {} });
  const respond = (b: unknown) => Promise.resolve(new Response(JSON.stringify(b)));
  vi.stubGlobal("fetch", vi.fn((input: string) => {
    const url = String(input);
    // The station's last hourly reading was 11 PM Dec 9, its own (Pacific standard) time: 2 days before its today.
    if (url.includes("wcc.sc.egov.usda.gov")) {
      return respond([{ stationTriplet: "1:WA:SNTL", data: [{ stationElement: { elementCode: "SNWD" }, values: [{ date: "2026-12-09 23:00", value: 20 }] }] }]);
    }
    if (url.endsWith("data/stations.json")) return respond([station]);
    if (url.endsWith("data/hubs.json")) return respond(hubs);
    if (url.endsWith("data/meta.json")) return respond({ built: "2026-12-12T06:00+00:00", wy: 2027, stations: 1, reporting: 1 });
    return Promise.resolve(new Response("{}", { status: 404 }));
  }));
  vi.resetModules();
  const { default: App } = await import("./App");
  const h = mount(App, {});
  await h.settle(500);
  return h;
}

describe("C37: stale = no report in more than 2 days, counted in the station's own days", () => {
  it("precondition: the browser's date is already Dec 12", () => {
    expect(new Date(NOW).getDate()).toBe(12);
  });
  it("a station last heard from 2 station-days ago isn't faded or labeled stale", async () => {
    // build_data.py counts from the station's local date (std_offset_hours), so the snapshot calls this station
    // current (Dec 9 -> Dec 11 is 2 days). The live overlay must count the same way, whatever the viewer's clock.
    const h = await open();
    expect(h.text()).toContain("Quiet Ridge");
    expect(h.text()).not.toContain("stale");
  });
  it("a station 3 days quiet in its own days is stale", async () => {
    vi.setSystemTime(new Date("2026-12-12T08:30:00Z")); // 00:30 PST Dec 12 at the station: Dec 9 is 3 days ago
    const h = await open();
    expect(h.text()).toContain("stale");
  });
  it("control: the same data seen from a Pacific-time browser is not stale (only the viewer's clock differs)", async () => {
    env.TZ = "America/Los_Angeles";
    const h = await open();
    expect(h.text()).toContain("Quiet Ridge");
    expect(h.text()).not.toContain("stale");
  });
});

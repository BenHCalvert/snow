// Review-packet gates for the page shell (docs/review-packet/whole-app/packet/gates.md). Each test names the spec
// items it enforces (docs/review-packet/whole-app/specs.md). App runs on the hook harness in test/hooks-harness.ts
// with the network stubbed: the snapshot JSON, NRCS and Open-Meteo never leave the process.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { findAll, mount, type Harness } from "./test/hooks-harness";
import type { Hub, Station } from "./types";

vi.mock("react", async (orig) => ({
  ...(await orig<typeof import("react")>()),
  ...(await import("./test/hooks-harness")).hooks,
}));
// The map needs WebGL and the detail view is tested on its own (panel.gates.test.tsx); keep their elements only.
vi.mock("./components/SnowMap", () => ({ default: function SnowMap() { return null; } }));
vi.mock("./components/SiteDetail", () => ({ default: function SiteDetail() { return null; } }));

const NRCS = "wcc.sc.egov.usda.gov";
const OPEN_METEO = "open-meteo.com";

const station = (i: number): Station => ({
  t: `${i}:ID:SNTL`, name: `Site ${i}`, st: "ID", elev: 7000, lat: 44, lon: -115,
  depth: 20 + i, dDepth3: 1, dDepth7: 2, swe: 4, dSwe7: 0.5, pctMed: 80, tmax3: 30, tmin3: 10,
  asof: "2026-12-18", stale: false,
});
// 12 stations: Boise reaches station i in (i + 1) / 2 hours (0.5 .. 6), Ketchum reaches the first four.
const STATIONS = Array.from({ length: 12 }, (_, i) => station(i));
const HUBS: Hub[] = [
  { id: "boise", name: "Boise, ID", lat: 43.6, lon: -116.2, drive: Object.fromEntries(STATIONS.map((s, i) => [s.t, (i + 1) / 2])) },
  { id: "ketchum", name: "Ketchum, ID", lat: 43.7, lon: -114.4, drive: Object.fromEntries(STATIONS.slice(0, 4).map((s) => [s.t, 1])) },
];
const META = { built: "2026-12-18T05:30+00:00", wy: 2027, stations: 12, reporting: 12 };

type Route = (url: string) => Promise<Response> | undefined;
let urls: string[] = [];
let replaced: string[] = [];

const json = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status }));
const nrcsOk = (url: string) => {
  const q = new URL(url).searchParams;
  return json(q.get("stationTriplets")!.split(",").map((t) => ({
    stationTriplet: t,
    data: [
      { stationElement: { elementCode: "SNWD" }, values: [{ date: "2026-12-18 10:00", value: 30 }] },
      { stationElement: { elementCode: "WTEQ" }, values: [{ date: "2026-12-18 10:00", value: 5 }] },
    ],
  })));
};

function stubNetwork(route: Route = () => undefined) {
  vi.stubGlobal("fetch", vi.fn((input: string) => {
    const url = String(input);
    urls.push(url);
    const custom = route(url);
    if (custom) return custom;
    if (url.includes(NRCS)) return nrcsOk(url);
    if (url.endsWith("data/stations.json")) return json(STATIONS);
    if (url.endsWith("data/hubs.json")) return json(HUBS);
    if (url.endsWith("data/meta.json")) return json(META);
    if (url.endsWith("data/forecast.json")) return json({ status: "unavailable", reason: "test", built: META.built, attribution: "" });
    return json({}, 404);
  }));
}

async function open(search: string, route?: Route): Promise<Harness> {
  vi.stubGlobal("location", { search });
  vi.stubGlobal("history", { replaceState: (_: unknown, __: string, u: string) => replaced.push(u) });
  stubNetwork(route);
  vi.resetModules();
  const { default: App } = await import("./App");
  const h = mount(App, {});
  await h.settle(500);
  return h;
}

const lastUrl = () => new URLSearchParams(replaced[replaced.length - 1]);
const nrcsCalls = () => urls.filter((u) => u.includes(NRCS));
const refresh = (h: Harness) => findAll(h.tree, (e) => e.type === "button" && e.props.className === "refresh")[0];

beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-18T12:00:00Z") });
  urls = [];
  replaced = [];
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("URL parameters (T1-T4)", () => {
  // G-W1  T3: unknown metric falls back to depth and the URL is rewritten.
  it("T3: an unknown metric falls back to depth in the page and the URL", async () => {
    await open("?from=boise&hours=4&metric=bogus");
    expect(lastUrl().get("metric")).toBe("depth");
  });

  // G-W2  T2, Q11: "Non-numeric or invalid hours falls back to the default 4; numeric values clamp to the range the
  // UI offers" (slider min 1, max 8).
  it.each([
    ["abc", "4"],
    ["", "4"],
    ["99", "8"],
    ["0", "1"],
    ["-3", "1"],
    ["3.5", "3.5"],
  ])("T2: hours=%s becomes %s in the URL and the label", async (raw, want) => {
    const h = await open(`?from=boise&hours=${encodeURIComponent(raw)}&metric=depth`);
    expect(lastUrl().get("hours")).toBe(want);
    expect(h.text()).toContain(`Max drive: ${want} hr`);
  });

  // G-W3  T1: an unknown hub falls back to the default and the URL names the hub actually shown.
  it("T1: an unknown hub shows the default hub and rewrites the URL to it", async () => {
    const h = await open("?from=nowhere&hours=4&metric=depth");
    expect(h.text()).toContain("of Boise, ID");
    expect(lastUrl().get("from")).toBe("boise");
    const select = findAll(h.tree, (e) => e.type === "select")[0];
    expect(HUBS.map((x) => x.id)).toContain(select.props.value);
  });

  // G-W4  T4: `site` is a lookup key only; a value that matches no reachable station opens nothing.
  it("T4: a site param that matches no station opens no detail and builds no request", async () => {
    const h = await open("?from=boise&hours=4&metric=depth&site=..%2F..%2Fevil");
    expect(findAll(h.tree, (e) => typeof e.type === "function" && e.type.name === "SiteDetail")).toHaveLength(0);
    expect(urls.filter((u) => u.includes("evil"))).toEqual([]);
    const ok = await open("?from=boise&hours=4&metric=depth&site=3:ID:SNTL");
    const detail = findAll(ok.tree, (e) => typeof e.type === "function" && e.type.name === "SiteDetail");
    expect((detail[0]?.props.site as Station | undefined)?.t).toBe("3:ID:SNTL");
  });
});

describe("Live NRCS readings in the page (F24, F26, P5, P15)", () => {
  // G-W5  F26, T8: a malformed NRCS body is a failed batch; the header never sticks on loading.
  it("F26: a malformed NRCS body doesn't leave the header stuck on 'Getting live readings…'", async () => {
    const h = await open("?from=boise&hours=4&metric=depth", (u) => (u.includes(NRCS) ? json([null]) : undefined));
    await h.settle(25_000);
    expect(h.text()).not.toContain("Getting live readings");
    expect(refresh(h).props["aria-disabled"]).toBe(false);
  });

  // G-W6  F24: NRCS down shows the snapshot with a plain warning and Retry.
  it("F24: NRCS down shows the snapshot, says so, and offers Retry", async () => {
    const h = await open("?from=boise&hours=4&metric=depth", (u) => (u.includes(NRCS) ? json("", 503) : undefined));
    expect(h.text()).toContain("Couldn't reach NRCS. Showing snapshot from");
    expect(h.text()).toContain("Retry");
    expect(refresh(h).props["aria-disabled"]).toBe(false);
  });

  // G-W7  P5: one request set per slider settle, only for newly in-range stations; none on a metric change.
  it("P5: dragging the slider sends one request for the new stations; changing the metric sends none", async () => {
    const h = await open("?from=boise&hours=2&metric=depth"); // stations 0-3 in range
    expect(nrcsCalls()).toHaveLength(1);
    const slider = () => findAll(h.tree, (e) => e.type === "input" && e.props.type === "range")[0];
    for (const v of ["3", "4", "5"]) {
      (slider().props.onChange as (e: unknown) => void)({ target: { value: v } });
      h.flush();
      await vi.advanceTimersByTimeAsync(100);
    }
    await h.settle(500);
    expect(nrcsCalls()).toHaveLength(2);
    const second = new URL(nrcsCalls()[1]).searchParams.get("stationTriplets")!.split(",");
    expect(second.sort()).toEqual(["4:ID:SNTL", "5:ID:SNTL", "6:ID:SNTL", "7:ID:SNTL", "8:ID:SNTL", "9:ID:SNTL"].sort());
    const radios = findAll(h.tree, (e) => e.type === "button" && e.props.role === "radio");
    for (const r of radios) {
      (r.props.onClick as () => void)();
      await h.settle(500);
    }
    expect(nrcsCalls()).toHaveLength(2);
  });

  // G-W8  P15: no Open-Meteo call on page load.
  it("P15: the page makes no Open-Meteo call on load", async () => {
    await open("?from=boise&hours=8&metric=fcst3");
    expect(urls.filter((u) => u.includes(OPEN_METEO))).toEqual([]);
  });
});

describe("Static data failures (F30, F31, F33)", () => {
  // G-W9  F30: the snapshot missing is a clear error screen.
  it("F30: a missing stations.json shows the error screen", async () => {
    const h = await open("?from=boise&hours=4&metric=depth", (u) => (u.endsWith("stations.json") ? json({}, 404) : undefined));
    expect(h.text()).toContain("Couldn't load snow data");
  });

  // G-W10  F31: forecast.json unavailable: the map works and the forecast metric says it's unavailable.
  it("F31: an unavailable forecast leaves the map working and says so on the forecast metric", async () => {
    const h = await open("?from=boise&hours=4&metric=fcst3");
    expect(h.text()).toContain("SNOTEL sites within 4 hr of Boise, ID");
    expect(h.text()).toContain("The forecast isn't available right now");
  });

  // G-W11  F33: a static JSON request that never answers does not leave the page loading forever. (The spec gives
  // no number; 60 s is three times the 20 s the page allows NRCS and Open-Meteo.)
  it("F33: a hung snapshot request ends in an error or the data, not an endless loading screen", async () => {
    const h = await open("?from=boise&hours=4&metric=depth", (u) => (u.endsWith("stations.json") ? new Promise<Response>(() => {}) : undefined));
    await h.settle(60_000);
    expect(h.text()).not.toContain("Loading snow data");
  });

  // G-W31  T12: published JSON with the wrong shape is a load failure (error screen), not a crash or a blank page.
  it("T12: a stations.json that isn't a list shows the error screen", async () => {
    let h: Harness | undefined;
    let crash = "";
    try {
      h = await open("?from=boise&hours=4&metric=depth", (u) => (u.endsWith("stations.json") ? json({ not: "a list" }) : undefined));
    } catch (e) {
      crash = String(e);
    }
    expect(crash).toBe("");
    expect(h?.text()).toContain("Couldn't load snow data");
  });

  // G-W12  C49: Open-Meteo's CC BY 4.0 attribution is on the page.
  it("C49: the footer carries the Open-Meteo CC BY 4.0 attribution", async () => {
    const h = await open("?from=boise&hours=4&metric=depth");
    const links = findAll(h.tree, (e) => e.type === "a").map((a) => String(a.props.href));
    expect(links).toContain("https://open-meteo.com/");
    expect(links).toContain("https://creativecommons.org/licenses/by/4.0/");
    expect(h.text()).toContain("CC BY 4.0");
  });
});

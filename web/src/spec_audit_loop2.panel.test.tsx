// Spec audit, loop 2 (SA2-5, SA2-6, SA2-7): the forecast panel against the docs and rulings. Runs on the hook harness with the engine and
// the network stubbed, like panel.gates.test.tsx. Fixtures are real engine output for Galena Summit (43.87, -114.71).
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { findAll, mount, type Harness } from "./test/hooks-harness";
import type { Engine } from "./engine";
import type { Detail, ForecastIndex } from "./forecast";
import type { Reachable } from "./types";
import indexJson from "./test/fixtures/forecast.json";
import detailJson from "./test/fixtures/490_ID.json";

vi.mock("react", async (orig) => ({
  ...(await orig<typeof import("react")>()),
  ...(await import("./test/hooks-harness")).hooks,
}));
const engineState = vi.hoisted(() => ({ load: vi.fn() }));
vi.mock("./engine", () => ({ loadEngine: engineState.load }));

const index = indexJson as unknown as ForecastIndex;
const detail = detailJson as unknown as Detail;
const BUILT_MS = detail.built * 1000;

const site: Reachable = {
  t: "490:ID:SNTL", name: "Galena Summit", st: "ID", elev: 8790, lat: 43.87, lon: -114.71,
  depth: 40, dDepth3: 2, dDepth7: 4, swe: 10, dSwe7: 1, pctMed: 90, tmax3: 28, tmin3: 12,
  asof: "2026-12-18", stale: false, hrs: 2.5,
};

const engine: Engine = { version: "test", fromOpenMeteo: () => detail.hourly, blend: () => detail.blend };

function stub(openMeteoBody: unknown, d: Detail = detail) {
  vi.stubGlobal("fetch", vi.fn((input: string) => {
    const url = String(input);
    if (url.includes("open-meteo.com")) return Promise.resolve(new Response(JSON.stringify(openMeteoBody)));
    if (url.endsWith("data/forecast/490_ID.json")) return Promise.resolve(new Response(JSON.stringify(d)));
    return Promise.resolve(new Response("{}", { status: 404 }));
  }));
}

const textOf = (e: unknown): string => {
  const parts: string[] = [];
  const walk = (n: unknown) => {
    if (typeof n === "string" || typeof n === "number") parts.push(String(n));
    else if (Array.isArray(n)) n.forEach(walk);
    else if (n && typeof n === "object" && "props" in n) walk((n as { props: { children?: unknown } }).props.children);
  };
  walk(e);
  return parts.join("");
};
const status = (h: Harness) => findAll(h.tree, (e) => e.props.role === "status").map(textOf).join("");

async function panel(forecast: ForecastIndex, refreshTick = 0): Promise<Harness> {
  const { default: ForecastPanel } = await import("./components/ForecastPanel");
  const h = mount(ForecastPanel, { site, forecast, refreshTick });
  await h.settle(100);
  return h;
}

beforeEach(() => {
  vi.resetModules(); // a fresh session per test: model runs and the failure pause are kept per tab
  vi.useFakeTimers({ now: BUILT_MS + 3600_000 });
  engineState.load.mockReset();
  engineState.load.mockResolvedValue(engine);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("Ruling L5 / T10: an Open-Meteo answer for another place is a failed response", () => {
  // specs.md rulings: "Open-Meteo response coordinates must match the requested station ... (0.5 degrees) ... a
  // mismatch is treated as a failed response for that station." T10 (browser Refresh): Validate "As T9".
  it("Refresh doesn't re-blend Galena Summit with a forecast for a point 30 degrees away", async () => {
    stub({ latitude: 13.87, longitude: -84.71, utc_offset_seconds: 0, hourly: { time: [] } });
    const h = await panel(index);
    h.setProps({ refreshTick: 1 });
    await h.settle(100);
    expect(status(h)).not.toContain("Re-blended in your browser");
    expect(status(h)).toContain("Couldn't get the latest run (Open-Meteo answered for another location)");
  });

  it("Refresh re-blends from an answer for Open-Meteo's grid point near the station", async () => {
    stub({ latitude: 43.9, longitude: -114.7, utc_offset_seconds: 0, hourly: { time: [] } });
    const h = await panel(index);
    h.setProps({ refreshTick: 1 });
    await h.settle(100);
    expect(status(h)).toContain("Re-blended in your browser");
  });
});

describe("W5 / ruling Q6: the stale label says why", () => {
  // build_forecast.py republishes last-good as "stale" for engine failures and the call cap too (ruling Q6), with the
  // cause in staleReason; the panel names that cause.
  it("an engine failure isn't described as Open-Meteo not answering", async () => {
    stub({});
    const h = await panel({ ...index, status: "stale", staleReason: "engine failed: thread 'main' panicked" });
    expect(status(h)).not.toContain("Open-Meteo didn't answer");
    expect(status(h)).toContain("(the last update couldn't build the forecast)");
  });

  it.each([
    ["call cap reached (8001 of 8000 calls)", "the last update reached its daily cap on weather-model calls"],
    ["Daily API request limit exceeded. Please try again tomorrow.", "Open-Meteo's request limit was reached on the last update"],
    ["out of time for this run", "the last update ran out of time"],
    ["HTTP Error 503: Service Unavailable", "Open-Meteo didn't answer the last update"],
    [undefined, "the last update didn't finish"],
  ])("staleReason %j reads %j", async (staleReason, words) => {
    stub({});
    const h = await panel({ ...index, status: "stale", staleReason });
    expect(status(h)).toContain(`(${words})`);
  });
});

describe("C11: what the panel says about a station without a record of its own", () => {
  // README.md:76-77 "A station with a short record leans on the record of every Idaho station combined; with no record
  // anywhere, on lead-time defaults". The panel's help calls the defaults "each model's usual strengths". With regional
  // pooling on (DECISIONS #14) a station with no graded days of its own is weighted by the regional record
  // (engine/tests/spec_audit_loop2.rs c11_a_station_without_its_own_record_leans_on_the_regional_record_not_the_priors).
  it("doesn't say 'usual strengths' when the region has a record", async () => {
    const noRecord: Detail = { ...detail, board: detail.board.map((r) => ({ ...r, n: 0, mae: null, bias: null })) };
    stub({}, noRecord);
    expect(index.skill?.models.some((m) => m.n > 0)).toBe(true); // precondition: the region has a record
    const h = await panel(index);
    expect(h.text()).not.toContain("weighted by their usual strengths");
    expect(h.text()).toContain("weighted by how they've done across all Idaho stations");
  });

  it("says 'usual strengths' when no station has a record", async () => {
    const noRecord: Detail = { ...detail, board: detail.board.map((r) => ({ ...r, n: 0, mae: null, bias: null })) };
    stub({}, noRecord);
    const bare = { ...index, skill: index.skill && { ...index.skill, models: index.skill.models.map((m) => ({ ...m, n: 0, mae: null })) } };
    const h = await panel(bare);
    expect(h.text()).toContain("weighted by their usual strengths");
  });
});

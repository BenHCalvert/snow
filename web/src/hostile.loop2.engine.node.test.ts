// Hostile data source, loop 2 (H2-7): the browser's Refresh path checks that Open-Meteo answered for the station before
// handing the raw text to the WASM engine (readRun). Runs only when the WASM is built, like engine.node.test.ts.
import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { wrap, type WasmModule } from "./engine";
import { readRun } from "./forecast";

const dir = new URL("../public/engine/", import.meta.url);
const built = existsSync(new URL("snow_engine_bg.wasm", dir));

async function fresh() {
  const url = new URL("snow_engine.js", dir);
  url.search = `?t=${Math.random()}`;
  const mod = (await import(url.href)) as WasmModule & { initSync: (o: { module: Buffer }) => void };
  mod.initSync({ module: readFileSync(new URL("snow_engine_bg.wasm", dir)) });
  return wrap(mod);
}

const time = Array.from({ length: 48 }, (_, i) => new Date(Date.parse("2026-12-18T00:00:00Z") + i * 3600_000).toISOString().slice(0, 16));
const response = (lat: number, lon: number) =>
  JSON.stringify({
    latitude: lat,
    longitude: lon,
    utc_offset_seconds: 0,
    hourly: { time, precipitation_gfs_seamless: time.map(() => 0.3), temperature_2m_gfs_seamless: time.map(() => 20) },
  });

describe.skipIf(!built)("Refresh with a hostile Open-Meteo answer", () => {
  // Ruling L5 (T10 "as T9"): a response for coordinates more than 0.5 degrees from the requested station is a
  // failed response, in the browser as in the pipeline (openmeteo.same_place).
  const galena = { lat: 43.87, lon: -114.71 };
  it("rejects a forecast for another place (Galena Summit requested, Miami answered)", async () => {
    const e = await fresh();
    expect(() => readRun(e, response(25.77, -80.19), galena, -25200)).toThrow("another location");
    expect(() => readRun(e, response(43.87 + 0.6, -114.71), galena, -25200)).toThrow("another location");
  });

  it("accepts the grid point Open-Meteo snapped to near the station", async () => {
    const e = await fresh();
    const h = readRun(e, response(43.9, -114.69), galena, -25200);
    expect(Object.keys(h.m)).toEqual(["gfs_seamless"]);
  });
});

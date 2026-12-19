// Loop-2 adversarial review (hostile data source): the browser's Refresh path (ForecastPanel.tsx:125-126) hands
// Open-Meteo's raw text to the WASM engine. Runs only when the WASM is built, like engine.node.test.ts.
import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { wrap, type WasmModule } from "./engine";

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
  // failed response. The pipeline checks this (openmeteo.same_place); the browser path does not.
  it("rejects a forecast for another place (Galena Summit requested, Miami answered)", async () => {
    const e = await fresh();
    expect(() => e.fromOpenMeteo(response(25.77, -80.19), -25200)).toThrow();
  });
});

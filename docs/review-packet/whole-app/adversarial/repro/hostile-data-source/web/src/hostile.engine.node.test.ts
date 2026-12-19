// Adversarial review (hostile data source): the browser's Refresh path hands Open-Meteo's raw response text to the
// WASM engine (ForecastPanel.tsx:86-87). Runs only when the WASM is built (npm run build:engine), like
// engine.node.test.ts. Uses Node APIs; vitest runs it.
import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { wrap, type WasmModule } from "./engine";
import type { Detail } from "./forecast";

const dir = new URL("../public/engine/", import.meta.url);
const built = existsSync(new URL("snow_engine_bg.wasm", dir));

async function fresh() {
  // A fresh instance per test: a trap can leave the module's state unusable.
  const url = new URL("snow_engine.js", dir);
  url.search = `?t=${Math.random()}`;
  const mod = (await import(url.href)) as WasmModule & { initSync: (o: { module: Buffer }) => void; memory?: WebAssembly.Memory };
  mod.initSync({ module: readFileSync(new URL("snow_engine_bg.wasm", dir)) });
  return { e: wrap(mod), mod };
}

const response = (time: string[]) =>
  JSON.stringify({
    utc_offset_seconds: 0,
    hourly: {
      time,
      precipitation_gfs_seamless: time.map(() => 0.1),
      temperature_2m_gfs_seamless: time.map(() => 20),
    },
  });

describe.skipIf(!built)("WASM engine with a hostile Open-Meteo response", () => {
  // T10 (as T9): out-of-order time axis -> a clean error string, not a trap.
  it("rejects an out-of-order time axis with an error, not a WebAssembly trap", async () => {
    const { e } = await fresh();
    let err: unknown;
    try {
      e.fromOpenMeteo(response(["2026-12-18T07:00", "2026-12-18T05:00"]), -25200);
    } catch (x) {
      err = x;
    }
    expect(err).toBeDefined();
    expect(err, `threw ${String(err)}`).not.toBeInstanceOf(WebAssembly.RuntimeError);
  });

  // T10 bound: time axis <= 9 days x 24 h plus slack. Two stamps 200 years apart.
  it("does not grow a hostile two-stamp response into a huge hourly series", async () => {
    const { e } = await fresh();
    const t = performance.now();
    let len = 0;
    let threw = "";
    try {
      const h = e.fromOpenMeteo(response(["1826-12-18T07:00", "2026-12-18T07:00"]), -25200);
      len = Math.max(...Object.values(h.m).map((s) => s.p.length));
    } catch (x) {
      threw = String(x);
    }
    const ms = performance.now() - t;
    expect(len, `len ${len}, ${ms.toFixed(0)} ms, threw "${threw}"`).toBeLessThanOrEqual(9 * 24 + 48);
  });

  // engine.ts memoizes one instance for the page session (engine.ts:35), so every trap lands on the same
  // instance. Each trap leaks the module's shadow stack; after enough of them the published re-blend breaks.
  it("keeps re-blending after the engine has rejected hostile responses", async () => {
    const { e } = await fresh();
    const detail = JSON.parse(readFileSync(new URL("./test/fixtures/490_ID.json", import.meta.url), "utf8")) as Detail;
    let broke = "";
    for (let k = 1; k <= 2000 && !broke; k++) {
      try {
        e.fromOpenMeteo(response(["2026-12-18T07:00", "2026-12-18T05:00"]), 0);
      } catch {
        /* expected: rejected */
      }
      try {
        e.blend(detail.hourly, detail.params, detail.ctx, detail.built * 1000, []);
      } catch (x) {
        broke = `after ${k} rejected responses: ${String(x)}`;
      }
    }
    expect(broke).toBe("");
  });
});

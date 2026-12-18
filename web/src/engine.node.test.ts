// Runs the real WebAssembly build of engine/ in Node, when it has been built (npm run build:engine; CI always
// builds it first). Excluded from tsc because it uses Node APIs; vitest still runs it.
import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { wrap, type WasmModule } from "./engine";
import type { Detail } from "./forecast";

const dir = new URL("../public/engine/", import.meta.url);
const built = existsSync(new URL("snow_engine_bg.wasm", dir));
const detail = JSON.parse(readFileSync(new URL("./test/fixtures/490_ID.json", import.meta.url), "utf8")) as Detail;

async function engine() {
  const mod = (await import(new URL("snow_engine.js", dir).href)) as WasmModule & { initSync: (o: { module: Buffer }) => void };
  mod.initSync({ module: readFileSync(new URL("snow_engine_bg.wasm", dir)) });
  return wrap(mod);
}

describe.skipIf(!built)("WASM engine", () => {
  it("re-blends the published forecast to exactly what the native engine wrote", async () => {
    const e = await engine();
    expect(e.blend(detail.hourly, detail.params, detail.ctx, detail.built * 1000, [])).toEqual(detail.blend);
  });

  it("re-blends without the models a user turns off", async () => {
    const e = await engine();
    const b = e.blend(detail.hourly, detail.params, detail.ctx, detail.built * 1000, ["gfs_seamless", "icon_seamless"]);
    expect(b.used).not.toContain("gfs_seamless");
    expect(b.days[2].snow!).toBeLessThan(detail.blend.days[2].snow!);
  });

  it("parses a raw Open-Meteo response", async () => {
    const e = await engine();
    const n = Math.max(...Object.values(detail.hourly.m).map((s) => s.p.length));
    const time = Array.from({ length: n }, (_, i) => new Date((detail.hourly.t0 + i * 3600) * 1000).toISOString().slice(0, 16));
    const hourly: Record<string, unknown> = { time };
    for (const [id, s] of Object.entries(detail.hourly.m)) {
      hourly[`precipitation_${id}`] = s.p;
      hourly[`temperature_2m_${id}`] = s.t;
    }
    const h = e.fromOpenMeteo(JSON.stringify({ utc_offset_seconds: 0, hourly }), detail.ctx.offset);
    expect(h.t0).toBe(detail.hourly.t0);
    expect(h.m.ecmwf_ifs025.p).toEqual(detail.hourly.m.ecmwf_ifs025.p);
    expect(() => e.fromOpenMeteo('{"error":true,"reason":"Daily API request limit exceeded"}', 0)).toThrow(/limit/);
  });
});

// Confused-client probes against the real WASM build (adversarial review). Skipped when public/engine is absent.
import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { wrap, type WasmModule } from "./engine";
import type { Detail } from "./forecast";

const dir = new URL("../public/engine/", import.meta.url);
const built = existsSync(new URL("snow_engine_bg.wasm", dir));
const detail = JSON.parse(readFileSync(new URL("./test/fixtures/490_ID.json", import.meta.url), "utf8")) as Detail;
const ALL = ["ncep_hrrr_conus", "ncep_rrfs_conus", "ncep_nbm_conus", "ecmwf_ifs025", "ecmwf_aifs025_single", "gfs_seamless", "icon_seamless", "gem_seamless"];

async function raw() {
  const mod = (await import(new URL("snow_engine.js", dir).href)) as WasmModule & { initSync: (o: { module: Buffer }) => void };
  mod.initSync({ module: readFileSync(new URL("snow_engine_bg.wasm", dir)) });
  return mod;
}
const outcome = (f: () => unknown) => {
  try {
    return { ok: true, v: f() };
  } catch (e) {
    return { ok: false, kind: e instanceof Error ? e.constructor.name : typeof e, msg: String(e).slice(0, 120) };
  }
};

describe.skipIf(!built)("WASM exports with empty, partial, and out-of-order input", () => {
  it("blend: empty strings and partial JSON throw a string, not a trap", async () => {
    const m = await raw();
    for (const args of [["", "", ""], ["{", "{}", "{}"], [JSON.stringify(detail.hourly), "{}", "{}"], [JSON.stringify(detail.hourly), JSON.stringify(detail.params), "{}"]]) {
      const r = outcome(() => m.blend(args[0], args[1], args[2], 0, ""));
      expect(r.ok, JSON.stringify(r)).toBe(false);
      expect(r.kind, JSON.stringify(r)).toBe("string");
    }
  });

  it("blend: every model disabled, junk ids, NaN and Infinity now: no throw, no NaN in output", async () => {
    const e = wrap(await raw());
    for (const [now, off] of [[detail.built * 1000, ALL], [NaN, []], [Infinity, []], [-Infinity, ["", " ", ",,", "nope"]]] as [number, string[]][]) {
      const b = e.blend(detail.hourly, detail.params, detail.ctx, now, off);
      expect(JSON.stringify(b)).not.toMatch(/NaN|null,"lo":NaN/);
      if (off === ALL) expect(b.used).toEqual([]);
    }
  });

  it("fromOpenMeteo: partial bodies throw a readable string", async () => {
    const m = await raw();
    for (const body of ["", "{", "{}", '{"hourly":{}}', '{"hourly":{"time":[]}}', '{"error":true}']) {
      const r = outcome(() => m.fromOpenMeteo(body, -25200));
      expect(r.ok).toBe(false);
      expect(r.kind, `${body}: ${JSON.stringify(r)}`).toBe("string");
    }
  });

  it("FINDING: fromOpenMeteo with two times out of order traps (RuntimeError: unreachable) instead of a readable error", async () => {
    const m = await raw();
    const body = JSON.stringify({ hourly: { time: ["2026-12-19T05:00", "2026-12-19T00:00"], precipitation_ecmwf_ifs025: [0.1, 0.2], temperature_2m_ecmwf_ifs025: [20, 21] } });
    const r = outcome(() => m.fromOpenMeteo(body, -25200));
    // The panel shows `Couldn't get the latest run (${message})`; a trap's message is "unreachable".
    expect(r, JSON.stringify(r)).toMatchObject({ ok: false, kind: "string" });
  });

  it("the module still blends correctly after a trap", async () => {
    const m = await raw();
    const body = JSON.stringify({ hourly: { time: ["2026-12-19T05:00", "2026-12-19T00:00"], precipitation_ecmwf_ifs025: [0.1, 0.2], temperature_2m_ecmwf_ifs025: [20, 21] } });
    for (let i = 0; i < 50; i++) outcome(() => m.fromOpenMeteo(body, -25200));
    const e = wrap(m);
    expect(e.blend(detail.hourly, detail.params, detail.ctx, detail.built * 1000, [])).toEqual(detail.blend);
  });
});

// WASM exports called with missing, swapped, and wrongly typed arguments (confused client).
import { readFileSync } from "node:fs";
const dir = new URL("../public/engine/", import.meta.url);
const mod = await import(new URL("snow_engine.js", dir).href);
mod.initSync({ module: readFileSync(new URL("snow_engine_bg.wasm", dir)) });
const d = JSON.parse(readFileSync(new URL("../src/test/fixtures/490_ID.json", import.meta.url), "utf8"));
const H = JSON.stringify(d.hourly), P = JSON.stringify(d.params), C = JSON.stringify(d.ctx);
const om = JSON.stringify({ hourly: { time: ["2026-12-19T00:00", "2026-12-19T01:00"], precipitation_gfs_seamless: [0.1, 0.2], temperature_2m_gfs_seamless: [20, 21] } });
const tries = {
  "blend no args": () => mod.blend(),
  "blend missing disabled": () => mod.blend(H, P, C, d.built * 1000),
  "blend swapped hourly/params": () => mod.blend(P, H, C, d.built * 1000, ""),
  "blend now as string": () => mod.blend(H, P, C, String(d.built * 1000), ""),
  "blend now in seconds": () => JSON.parse(mod.blend(H, P, C, d.built, "")).days.length,
  "blend disabled as array": () => mod.blend(H, P, C, d.built * 1000, ["gfs_seamless"]),
  "blend objects not strings": () => mod.blend(d.hourly, d.params, d.ctx, d.built * 1000, ""),
  "blend ctx null": () => mod.blend(H, P, "null", d.built * 1000, ""),
  "blend params empty arrays": () => JSON.parse(mod.blend(H, JSON.stringify({ w: [], k: [], dt: {} }), C, d.built * 1000, "")).days.length,
  "blend huge now": () => mod.blend(H, P, C, 1e300, ""),
  "fromOpenMeteo no args": () => mod.fromOpenMeteo(),
  "fromOpenMeteo offset string": () => mod.fromOpenMeteo(om, "-25200"),
  "fromOpenMeteo offset undefined": () => mod.fromOpenMeteo(om),
  "fromOpenMeteo swapped": () => mod.fromOpenMeteo(-25200, om),
  "fromOpenMeteo ok": () => mod.fromOpenMeteo(om, -25200).slice(0, 60),
};
const res = {};
for (const [k, f] of Object.entries(tries)) {
  try { const v = f(); res[k] = { ok: true, v: typeof v === "string" ? v.slice(0, 80) : v }; }
  catch (e) { res[k] = { ok: false, type: e?.constructor?.name ?? typeof e, msg: String(e).slice(0, 100) }; }
}
// still healthy afterwards?
res.after = JSON.stringify(JSON.parse(mod.blend(H, P, C, d.built * 1000, ""))) === JSON.stringify(d.blend);
console.log(JSON.stringify(res, null, 1));

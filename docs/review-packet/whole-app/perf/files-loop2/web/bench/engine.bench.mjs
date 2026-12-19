// Perf review only: times the real WASM engine in Node (V8, like Chrome), on the committed Galena detail fixture.
// Needs the WASM build (sh engine/build-wasm.sh). Run from web/: node bench/engine.bench.mjs [path/to/engine/dir/]
import { readFileSync } from "node:fs";
import { performance } from "node:perf_hooks";

const dir = new URL(process.argv[2] ? `file://${process.argv[2]}` : "../public/engine/", import.meta.url);
const detail = JSON.parse(readFileSync(new URL("../src/test/fixtures/490_ID.json", import.meta.url), "utf8"));
const bytes = readFileSync(new URL("snow_engine_bg.wasm", dir));

let t = performance.now();
const mod = await import(new URL("snow_engine.js", dir).href);
const compiled = await WebAssembly.compile(bytes);
const tCompile = performance.now() - t;
t = performance.now();
mod.initSync({ module: compiled });
const tInit = performance.now() - t;
console.log(`wasm ${bytes.length} bytes: compile ${tCompile.toFixed(1)} ms, instantiate ${tInit.toFixed(1)} ms`);

const blend = (off) =>
  JSON.parse(mod.blend(JSON.stringify(detail.hourly), JSON.stringify(detail.params), JSON.stringify(detail.ctx), detail.built * 1000, off.join(",")));

// Open-Meteo-shaped response with all five variables per model, as the browser fetches it.
const n = Math.max(...Object.values(detail.hourly.m).map((s) => s.p.length));
const time = Array.from({ length: n }, (_, i) => new Date((detail.hourly.t0 + i * 3600) * 1000).toISOString().slice(0, 16));
const hourly = { time };
for (const [id, s] of Object.entries(detail.hourly.m)) {
  hourly[`precipitation_${id}`] = s.p;
  hourly[`temperature_2m_${id}`] = s.t;
  hourly[`wind_speed_10m_${id}`] = s.w ?? s.p.map(() => 10);
  hourly[`wind_gusts_10m_${id}`] = s.g ?? s.p.map(() => 20);
  hourly[`wind_direction_10m_${id}`] = s.d ?? s.p.map(() => 220);
}
const raw = JSON.stringify({ utc_offset_seconds: 0, hourly });

function bench(name, fn, iters = 200) {
  for (let i = 0; i < 20; i++) fn(); // warm-up
  const xs = [];
  for (let i = 0; i < iters; i++) {
    const s = performance.now();
    fn();
    xs.push(performance.now() - s);
  }
  xs.sort((a, b) => a - b);
  const q = (p) => xs[Math.min(xs.length - 1, Math.floor(p * xs.length))].toFixed(2);
  console.log(`${name}: p50 ${q(0.5)} ms, p95 ${q(0.95)} ms, p99 ${q(0.99)} ms (n=${iters}, warm-up 20)`);
}

const first = performance.now();
blend(["gfs_seamless"]);
console.log(`first blend after init (cold): ${(performance.now() - first).toFixed(2)} ms`);
bench("blend, 2 models off (model toggle, A8)", () => blend(["gfs_seamless", "icon_seamless"]));
bench("blend, none off", () => blend([]));
bench(`fromOpenMeteo (${raw.length} bytes) + blend (Refresh, A7)`, () => {
  const h = JSON.parse(mod.fromOpenMeteo(raw, detail.ctx.offset));
  JSON.parse(mod.blend(JSON.stringify(h), JSON.stringify(detail.params), JSON.stringify(detail.ctx), Date.now(), ""));
});

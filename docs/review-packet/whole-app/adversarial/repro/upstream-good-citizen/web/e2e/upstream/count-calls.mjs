// Upstream good citizen: count what one visitor's browser sends to NRCS, Open-Meteo, OpenFreeMap and AWS terrain.
// Every third-party host is stubbed by page.route; nothing reaches a real service.
//
//   python3 web/e2e/upstream/make_data.py
//   (cd web && npx vite --port 5199 --strictPort) &
//   node web/e2e/upstream/count-calls.mjs [http://localhost:5199/]
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || "/opt/node-tools/node_modules/playwright");
const BASE = process.argv[2] || "http://localhost:5199/";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const STYLE = {
  version: 8,
  glyphs: "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
  sources: {
    ne2_shaded: { type: "raster", tileSize: 256, maxzoom: 6, tiles: ["https://tiles.openfreemap.org/natural_earth/ne2sr/{z}/{x}/{y}.png"] },
    openmaptiles: { type: "vector", url: "https://tiles.openfreemap.org/planet" },
  },
  layers: [
    { id: "bg", type: "background", paint: { "background-color": "#eee" } },
    { id: "ne2", type: "raster", source: "ne2_shaded", maxzoom: 7 },
    { id: "water", type: "fill", source: "openmaptiles", "source-layer": "water", paint: { "fill-color": "#9cf" } },
    { id: "place", type: "symbol", source: "openmaptiles", "source-layer": "place", layout: { "text-field": "{name}", "text-font": ["Noto Sans Regular"] } },
  ],
};
// Copied from https://tiles.openfreemap.org/planet (fetched once, 2026-12-19).
const TILEJSON = {
  tilejson: "3.0.0", minzoom: 0, maxzoom: 14,
  tiles: ["https://tiles.openfreemap.org/planet/20261214_190122_pt/{z}/{x}/{y}.pbf"],
  attribution: '<a href="https://openfreemap.org" target="_blank">OpenFreeMap</a> <a href="https://www.openmaptiles.org/" target="_blank">&copy; OpenMapTiles</a> Data from <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a>',
};
const FAKE_ENGINE = `
export default async function init() {}
export function version() { return "fake"; }
export function fromOpenMeteo() { return JSON.stringify({ t0: 0, m: {} }); }
export function blend() { throw new Error("fake engine: keep the published blend"); }
`;
const CORS = { "access-control-allow-origin": "*" };

function hourlyFor(ids) {
  return ids.map((t) => ({ stationTriplet: t, data: [] }));
}

async function visitor(browser, { url = "", nrcsDelay = 300, nrcsStatus = 200, omDelay = 300, viewport } = {}) {
  const ctx = await browser.newContext({ viewport: viewport || { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  const c = { nrcs: [], om: [], ofm: [], terrain: [], nrcsIn: 0, nrcsMax: 0, omIn: 0, omMax: 0, t0: Date.now() };
  await page.route("https://wcc.sc.egov.usda.gov/**", async (route) => {
    const ids = new URL(route.request().url()).searchParams.get("stationTriplets").split(",");
    c.nrcs.push({ at: Date.now() - c.t0, n: ids.length, ids });
    c.nrcsMax = Math.max(c.nrcsMax, ++c.nrcsIn);
    await sleep(nrcsDelay);
    c.nrcsIn--;
    await route.fulfill({ status: nrcsStatus, headers: CORS, contentType: "application/json", body: JSON.stringify(hourlyFor(ids)) }).catch(() => {});
  });
  await page.route("https://api.open-meteo.com/**", async (route) => {
    c.om.push({ at: Date.now() - c.t0 });
    c.omMax = Math.max(c.omMax, ++c.omIn);
    await sleep(omDelay);
    c.omIn--;
    await route.fulfill({ status: 200, headers: CORS, contentType: "application/json", body: "{}" }).catch(() => {});
  });
  await page.route("https://tiles.openfreemap.org/**", async (route) => {
    const u = route.request().url();
    c.ofm.push(u);
    if (u.includes("/styles/")) return route.fulfill({ headers: CORS, contentType: "application/json", body: JSON.stringify(STYLE) });
    if (u.endsWith("/planet")) return route.fulfill({ headers: CORS, contentType: "application/json", body: JSON.stringify(TILEJSON) });
    return route.fulfill({ status: 200, headers: CORS, body: "" });
  });
  await page.route("https://s3.amazonaws.com/**", (route) => {
    c.terrain.push(route.request().url());
    return route.fulfill({ status: 404, headers: CORS, body: "" });
  });
  await page.route("**/engine/snow_engine.js", (route) => route.fulfill({ contentType: "text/javascript", body: FAKE_ENGINE }));
  page.on("pageerror", (e) => console.log("  pageerror:", e.message));
  await page.goto(BASE + url);
  await page.waitForSelector("button.refresh");
  return { page, ctx, c };
}

const enabled = async (page) => (await page.getAttribute("button.refresh", "aria-disabled")) === "false";

async function settle(page, ms = 2500) {
  await page.waitForTimeout(ms);
}

const results = [];
const log = (name, obj) => {
  results.push({ name, ...obj });
  console.log(`\n== ${name}`);
  for (const [k, v] of Object.entries(obj)) console.log(`   ${k.padEnd(52)} ${typeof v === "object" ? JSON.stringify(v) : v}`);
};

const browser = await chromium.launch({ args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });

// 1. Open the default view (Boise, 4 h).
{
  const { page, ctx, c } = await visitor(browser);
  await settle(page, 4000);
  const webgl = await page.evaluate(() => !document.querySelector(".map-off"));
  log("page open, Boise 4 h (default)", {
    "NRCS requests": c.nrcs.length, "NRCS stations": c.nrcs.reduce((a, r) => a + r.n, 0), "NRCS max in flight": c.nrcsMax,
    "Open-Meteo requests": c.om.length, "OpenFreeMap requests": c.ofm.length, "AWS terrain requests": c.terrain.length, "WebGL map": webgl,
  });
  // Attribution as rendered.
  const attrib = await page.evaluate(() => {
    const el = document.querySelector(".maplibregl-ctrl-attrib");
    const inner = document.querySelector(".maplibregl-ctrl-attrib-inner");
    return el ? { text: inner?.textContent, classes: el.className, open: el.hasAttribute("open"), innerVisible: inner ? getComputedStyle(inner).display !== "none" && inner.getBoundingClientRect().width > 0 : false } : null;
  });
  const footer = await page.evaluate(() => {
    const f = document.querySelector("footer");
    const a = [...(f?.querySelectorAll("a") ?? [])].map((x) => `${x.textContent} -> ${x.href}`);
    return { text: f?.textContent?.replace(/\s+/g, " ").trim(), links: a };
  });
  log("attribution, desktop 1280x800", { map: attrib, footer });
  // Drag the map once (MapLibre collapses compact attribution on interaction).
  if (webgl) {
    await page.mouse.move(900, 400);
    await page.mouse.down();
    await page.mouse.move(800, 350, { steps: 5 });
    await page.mouse.up();
    await page.waitForTimeout(500);
    const after = await page.evaluate(() => {
      const el = document.querySelector(".maplibregl-ctrl-attrib");
      const inner = document.querySelector(".maplibregl-ctrl-attrib-inner");
      return { classes: el?.className, innerVisible: inner ? inner.getBoundingClientRect().width > 0 && getComputedStyle(inner).visibility !== "hidden" && getComputedStyle(inner).display !== "none" : false };
    });
    log("attribution after one map drag", after);
  }
  await ctx.close();
}

// 1b. Mobile attribution.
{
  const { page, ctx } = await visitor(browser, { viewport: { width: 390, height: 844 } });
  await settle(page, 3000);
  const attrib = await page.evaluate(() => {
    const el = document.querySelector(".maplibregl-ctrl-attrib");
    const inner = document.querySelector(".maplibregl-ctrl-attrib-inner");
    const f = document.querySelector("footer");
    const r = f?.getBoundingClientRect();
    return { classes: el?.className, innerVisible: inner ? inner.getBoundingClientRect().width > 0 && getComputedStyle(inner).display !== "none" : false,
      footerTop: r?.top, viewportH: innerHeight };
  });
  log("attribution, mobile 390x844", attrib);
  await ctx.close();
}

// 2. Refresh spam: tap Refresh as soon as it is enabled, for 10 s (NRCS answers in 300 ms).
{
  const { page, ctx, c } = await visitor(browser, { nrcsDelay: 300 });
  await settle(page, 2000);
  const before = c.nrcs.length;
  let taps = 0;
  const end = Date.now() + 10_000;
  while (Date.now() < end) {
    if (await enabled(page)) {
      await page.click("button.refresh");
      taps++;
    }
    await page.waitForTimeout(50);
  }
  await settle(page, 1000);
  log("Refresh spam for 10 s, list view (Boise 4 h)", {
    "effective taps": taps, "NRCS requests from taps": c.nrcs.length - before, "NRCS requests per minute (extrapolated)": Math.round(((c.nrcs.length - before) / 10) * 60),
    "Open-Meteo requests": c.om.length,
  });
  await ctx.close();
}

// 3. Open a covered site whose published forecast is > 6 h old; close and reopen it 5 times; then open another.
{
  const { page, ctx, c } = await visitor(browser, { url: "?from=boise&hours=4&site=490:ID:SNTL" });
  await settle(page, 3000);
  const onOpen = c.om.length;
  for (let i = 0; i < 5; i++) {
    await page.click("button.close");
    await page.waitForTimeout(300);
    await page.locator("ol.list button", { hasText: "Galena Summit" }).click();
    await page.waitForTimeout(1500);
  }
  const afterReopen = c.om.length;
  await page.click("button.close");
  await page.locator("ol.list button", { hasText: "Site 978" }).click();
  await settle(page, 2000);
  log("site open with published forecast > 6 h old", {
    "Open-Meteo on first open": onOpen, "Open-Meteo after 5 close/reopen": afterReopen, "Open-Meteo after opening a 2nd site": c.om.length,
    "NRCS requests": c.nrcs.length,
  });
  await ctx.close();
}

// 4. Refresh spam with a site open; Open-Meteo slow (4 s), NRCS fast (200 ms).
{
  const { page, ctx, c } = await visitor(browser, { url: "?from=boise&hours=4&site=490:ID:SNTL", nrcsDelay: 200, omDelay: 4000 });
  await settle(page, 5000);
  const om0 = c.om.length;
  const nrcs0 = c.nrcs.length;
  let taps = 0;
  const end = Date.now() + 10_000;
  while (Date.now() < end) {
    if (await enabled(page)) {
      await page.click("button.refresh");
      taps++;
    }
    await page.waitForTimeout(50);
  }
  await settle(page, 5000);
  log("Refresh spam for 10 s with a site open (Open-Meteo 4 s, NRCS 200 ms)", {
    "effective taps": taps, "Open-Meteo requests from taps": c.om.length - om0, "Open-Meteo max in flight": c.omMax,
    "Open-Meteo calls billed (x4 weight)": (c.om.length - om0) * 4, "NRCS requests from taps": c.nrcs.length - nrcs0,
  });
  await ctx.close();
}

// 5. Slider sweep 4 -> 8 h one step every 100 ms, then every hub at 8 h.
{
  const { page, ctx, c } = await visitor(browser, { nrcsDelay: 300 });
  await settle(page, 2000);
  const n0 = c.nrcs.length;
  await page.focus("input[type=range]");
  for (let i = 0; i < 8; i++) {
    await page.keyboard.press("ArrowRight");
    await page.waitForTimeout(100);
  }
  await settle(page, 2000);
  const slider = c.nrcs.length - n0;
  const hubIds = await page.$$eval("select option", (os) => os.map((o) => o.value));
  for (const h of hubIds) {
    await page.selectOption("select", h);
    await page.waitForTimeout(1200);
  }
  await settle(page, 2000);
  const all = c.nrcs.flatMap((r) => r.ids);
  log("slider sweep 4->8 h, then all hubs at 8 h", {
    "NRCS requests for the slider sweep": slider, "NRCS requests total": c.nrcs.length, "stations requested": all.length,
    "distinct stations": new Set(all).size, hubs: hubIds.length, "NRCS max in flight": c.nrcsMax,
  });
  await ctx.close();
}

// 6. NRCS outage: everything 503. Load, then nudge the slider 6 times (one step left/right).
{
  const { page, ctx, c } = await visitor(browser, { nrcsStatus: 503, nrcsDelay: 200, url: "?from=slc&hours=4" });
  await settle(page, 2000);
  const n0 = c.nrcs.length;
  await page.focus("input[type=range]");
  for (let i = 0; i < 6; i++) {
    await page.keyboard.press(i % 2 ? "ArrowLeft" : "ArrowRight");
    await page.waitForTimeout(900);
  }
  await settle(page, 2000);
  const label = await page.textContent(".freshness span");
  log("NRCS down, SLC 4 h, 6 slider nudges", {
    "NRCS on open": n0, "NRCS after 6 nudges": c.nrcs.length - n0, "stations re-requested": c.nrcs.slice(n0).reduce((a, r) => a + r.n, 0), label,
  });
  await ctx.close();
}

// 7. A shared link with an out-of-range hours value.
{
  const { page, ctx, c } = await visitor(browser, { url: "?from=slc&hours=99" });
  await settle(page, 3000);
  log("shared link ?from=slc&hours=99", { "NRCS requests": c.nrcs.length, "stations": c.nrcs.reduce((a, r) => a + r.n, 0), "NRCS max in flight": c.nrcsMax });
  await ctx.close();
}

// 8. Tab left open for 3 minutes: any polling?
{
  const { page, ctx, c } = await visitor(browser, { url: "?from=boise&hours=4&site=490:ID:SNTL" });
  await settle(page, 3000);
  const n = [c.nrcs.length, c.om.length];
  await page.waitForTimeout(180_000);
  log("idle tab for 3 min (site open)", { "NRCS during idle": c.nrcs.length - n[0], "Open-Meteo during idle": c.om.length - n[1] });
  await ctx.close();
}

await browser.close();
console.log("\nJSON " + JSON.stringify(results));

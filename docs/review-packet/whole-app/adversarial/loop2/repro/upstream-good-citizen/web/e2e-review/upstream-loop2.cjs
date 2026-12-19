// Loop-2 upstream-good-citizen browser repro (review only). Serves web/dist (vite preview on BASE) and stubs every
// third-party host with counting routes: NRCS, Open-Meteo, OpenFreeMap (style + TileJSON saved once in OFM_DIR),
// AWS Terrain Tiles. Nothing real is called. Usage: OFM_DIR=... BASE=http://localhost:4173/ node upstream-loop2.cjs
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");
const zlib = require("zlib");

const BASE = process.env.BASE || "http://localhost:4173/";
const OFM = process.env.OFM_DIR;

function png256() {
  const crc = (buf) => { let c, t = []; for (let n = 0; n < 256; n++) { c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; } let x = 0xffffffff; for (const b of buf) x = t[(x ^ b) & 0xff] ^ (x >>> 8); return (x ^ 0xffffffff) >>> 0; };
  const chunk = (type, data) => { const l = Buffer.alloc(4); l.writeUInt32BE(data.length); const td = Buffer.concat([Buffer.from(type), data]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([l, td, c]); };
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(256, 0); ihdr.writeUInt32BE(256, 4); ihdr[8] = 8; ihdr[9] = 2;
  const raw = Buffer.alloc(256 * (1 + 256 * 3)); for (let y = 0; y < 256; y++) { const o = y * (1 + 768); for (let x = 0; x < 256; x++) { raw[o + 1 + x * 3] = 128; } }
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ihdr), chunk("IDAT", zlib.deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
}
const PNG = png256();

async function scenario(browser, name, url, act, opts = {}) {
  const ctx = await browser.newContext({ viewport: opts.viewport || { width: 1280, height: 800 } });
  const page = await ctx.newPage();
  const n = { nrcs: 0, openMeteo: 0, ofmStyle: 0, ofmTiles: 0, ofmOther: 0, terrain: 0, other3p: [] };
  await page.route(/^https?:\/\/(?!localhost)/, async (route) => {
    const u = route.request().url();
    const h = new URL(u).hostname;
    if (h === "wcc.sc.egov.usda.gov") {
      n.nrcs++;
      const ts = new URL(u).searchParams.get("stationTriplets").split(",");
      if (opts.nrcsStatus) return route.fulfill({ status: opts.nrcsStatus, body: "" });
      return route.fulfill({ status: 200, contentType: "application/json", headers: { "access-control-allow-origin": "*" },
        body: JSON.stringify(ts.map((t) => ({ stationTriplet: t, data: [] }))) });
    }
    if (h.endsWith("open-meteo.com")) {
      n.openMeteo++;
      return route.fulfill({ status: 429, contentType: "application/json", headers: { "access-control-allow-origin": "*", "retry-after": "60" },
        body: JSON.stringify({ error: true, reason: "Minutely API request limit exceeded. Please try again in one minute." }) });
    }
    if (h === "tiles.openfreemap.org") {
      const p = new URL(u).pathname;
      const cors = { "access-control-allow-origin": "*" };
      if (p.startsWith("/styles/")) { n.ofmStyle++; return route.fulfill({ status: 200, headers: cors, contentType: "application/json", body: fs.readFileSync(path.join(OFM, "positron.json")) }); }
      if (p === "/planet") { n.ofmStyle++; return route.fulfill({ status: 200, headers: cors, contentType: "application/json", body: fs.readFileSync(path.join(OFM, "planet.json")) }); }
      if (p.endsWith(".pbf") && p.startsWith("/planet/")) { n.ofmTiles++; return route.fulfill({ status: 200, headers: cors, body: Buffer.alloc(0) }); }
      if (p.includes("natural_earth")) { n.ofmTiles++; return route.fulfill({ status: 200, headers: cors, contentType: "image/png", body: PNG }); }
      n.ofmOther++;
      return route.fulfill({ status: 404, headers: cors, body: "" });
    }
    if (h === "s3.amazonaws.com") { n.terrain++; return route.fulfill({ status: 200, headers: { "access-control-allow-origin": "*" }, contentType: "image/png", body: PNG }); }
    n.other3p.push(u);
    return route.fulfill({ status: 404, body: "" });
  });
  await page.goto(BASE + url);
  await page.waitForTimeout(6000);
  const extra = act ? await act(page, n) : {};
  await page.waitForTimeout(2000);
  const attribution = await page.evaluate(() => {
    const a = document.querySelector(".maplibregl-ctrl-attrib");
    return a ? { classes: a.className, text: a.textContent.trim().slice(0, 200) } : null;
  });
  const footer = await page.evaluate(() => document.querySelector("footer")?.textContent.replace(/\s+/g, " ").trim());
  await ctx.close();
  return { name, url, ...n, ...extra, attribution, footerHasOpenMeteo: /Open-Meteo/.test(footer || "") && /CC BY 4.0/.test(footer || "") };
}

(async () => {
  const browser = await chromium.launch({ args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });
  const out = [];
  out.push(await scenario(browser, "default landing (Boise 4 h)", ""));
  out.push(await scenario(browser, "phone default landing", "", null, { viewport: { width: 390, height: 844 } }));
  out.push(await scenario(browser, "shared link, largest table (SLC 8 h)", "?from=slc&hours=8&metric=depth"));
  out.push(await scenario(browser, "shared site link, published forecast > 6 h old", "?from=boise&hours=4&metric=depth&site=490:ID:SNTL"));
  out.push(await scenario(browser, "Refresh x20 in 10 s, site open, Open-Meteo 429", "?from=boise&hours=4&metric=depth&site=490:ID:SNTL",
    async (page, n) => {
      const before = { nrcs: n.nrcs, openMeteo: n.openMeteo };
      for (let i = 0; i < 20; i++) { await page.click("button.refresh"); await page.waitForTimeout(500); }
      return { refreshNrcs: n.nrcs - before.nrcs, refreshOpenMeteo: n.openMeteo - before.openMeteo };
    }));
  out.push(await scenario(browser, "Retry x20 in 10 s during an NRCS outage (503)", "?from=slc&hours=8&metric=depth",
    async (page, n) => {
      const before = n.nrcs;
      for (let i = 0; i < 20; i++) { await page.click("button.refresh"); await page.waitForTimeout(500); }
      return { retryNrcs: n.nrcs - before };
    }, { nrcsStatus: 503 }));
  await browser.close();
  console.log(JSON.stringify(out, null, 1));
})();

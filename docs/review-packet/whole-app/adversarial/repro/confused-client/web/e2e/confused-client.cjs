// Confused-client browser repros (adversarial review). Runs against `vite preview` of a build of this SHA,
// with every network call stubbed: same-origin data from fixtures, NRCS and Open-Meteo from canned responses,
// and a blank MapLibre style so the map draws markers without real tiles.
//
// Usage:
//   (cd web && npx vite build && npx vite preview --port 4173 --strictPort &)
//   FX=<dir with forecast.json, forecast/*.json, om_galena.json> ENGINE=<dir with snow_engine.js + _bg.wasm, optional> \
//   NODE_PATH=/opt/node-tools/node_modules node web/e2e/confused-client.cjs [scenario ...]
//
// FX is written by: CC_DUMP=<dir> cargo test --test confused_client dump   (in engine/)
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const BASE = process.env.BASE || "http://localhost:4173/";
const FX = process.env.FX;
const ENGINE = process.env.ENGINE || "";
if (!FX) throw new Error("set FX");
const read = (f) => fs.readFileSync(path.join(FX, f), "utf8");

// ---------- fixtures ----------
const station = (t, name, st, lat, lon, elev, depth, extra = {}) => ({
  t, name, st, lat, lon, elev, depth, dDepth3: 1, dDepth7: 2, swe: depth / 4, dSwe7: 0.5, pctMed: 90,
  tmax3: 30, tmin3: 12, asof: "2026-12-17", stale: false, ...extra,
});
// Depths chosen so each marker has its own color on the "depth" ramp (used to find markers on the map).
const STATIONS = [
  station("490:ID:SNTL", "Galena Summit", "ID", 43.87, -114.71, 8780, 60), // #440154
  station("978:ID:SNTL", "Bogus Basin", "ID", 43.76, -116.1, 6370, 10), // #5ec962
  station("999:ID:SNTL", "Broken Station", "ID", 44.6, -115.3, 7000, 30), // #3b528b
  station("312:ID:SNTL", "Uncovered Idaho", "ID", 44.2, -116.9, 6000, 1), // #fde725
  station("1000:UT:SNTL", "Utah Site", "UT", 42.2, -112.4, 8000, 20), // #21918c
];
const MARKER = { "490:ID:SNTL": [0x44, 0x01, 0x54], "978:ID:SNTL": [0x5e, 0xc9, 0x62], "999:ID:SNTL": [0x3b, 0x52, 0x8b] };
const HUBS = [
  { id: "boise", name: "Boise, ID", lat: 43.615, lon: -116.202, drive: { "978:ID:SNTL": 1.0, "312:ID:SNTL": 2.0, "999:ID:SNTL": 2.5, "490:ID:SNTL": 3.5, "1000:UT:SNTL": 6.0 } },
  { id: "ketchum", name: "Ketchum, ID", lat: 43.68, lon: -114.364, drive: { "490:ID:SNTL": 1.0, "999:ID:SNTL": 2.0, "978:ID:SNTL": 3.0 } },
];
const NOW = "2026-12-18T06:00:00Z"; // 30 min after the fixture build, so nothing auto-refreshes unless asked
const META = { built: "2026-12-18T05:00:00Z", wy: 2027, stations: 5, reporting: 5 };
const series = (scale) => ({
  t: "", name: "", wy: 2027,
  cur: { swe: Array.from({ length: 78 }, (_, i) => Math.round(i * scale) / 10), depth: [] },
  prev: { swe: Array.from({ length: 273 }, () => scale), depth: [] },
  median: { swe: Array.from({ length: 365 }, () => scale) },
});
const SERIES = { "490_ID.json": series(60), "978_ID.json": series(2), "999_ID.json": series(5), "312_ID.json": series(1), "1000_UT.json": series(3) };

// NRCS hourly response for the requested triplets.
function nrcsBody(triplets, depthOf = (t) => STATIONS.find((s) => s.t === t)?.depth ?? 30) {
  const pts = (v) => Array.from({ length: 72 }, (_, i) => {
    const d = new Date(Date.UTC(2026, 11, 15, 0) + i * 3600_000).toISOString().slice(0, 16).replace("T", " ");
    return { date: d, value: v };
  });
  return triplets.map((t) => ({
    stationTriplet: t,
    data: [
      { stationElement: { elementCode: "SNWD" }, values: pts(depthOf(t)) },
      { stationElement: { elementCode: "WTEQ" }, values: pts(8) },
    ],
  }));
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Open a page with every route stubbed. `o` overrides per scenario. */
async function open(browser, query, o = {}) {
  const ctx = await browser.newContext({ viewport: { width: 1200, height: 900 } });
  const page = await ctx.newPage();
  await page.clock.setFixedTime(new Date(o.now || NOW));
  const log = { nrcs: [], om: [], data: [], console: [], errors: [] };
  page.on("console", (m) => log.console.push(`${m.type()}: ${m.text()}`));
  page.on("pageerror", (e) => log.errors.push(String(e)));

  await page.route("https://tiles.openfreemap.org/**", (r) =>
    r.fulfill({ contentType: "application/json", body: JSON.stringify({ version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#ffffff" } }] }) }),
  );
  await page.route("https://s3.amazonaws.com/**", (r) => r.fulfill({ status: 404, body: "" }));
  await page.route("https://wcc.sc.egov.usda.gov/**", async (r) => {
    const ts = new URL(r.request().url()).searchParams.get("stationTriplets").split(",");
    log.nrcs.push({ at: Date.now(), ts });
    if (o.nrcsDelay) await sleep(o.nrcsDelay);
    if (o.nrcs) return o.nrcs(r, ts, log);
    return r.fulfill({ contentType: "application/json", body: JSON.stringify(nrcsBody(ts)) });
  });
  await page.route("https://api.open-meteo.com/**", async (r) => {
    log.om.push({ at: Date.now(), url: r.request().url() });
    if (o.om) return o.om(r, log);
    return r.fulfill({ contentType: "application/json", body: read("om_galena.json") });
  });
  await page.route("**/engine/*", (r) => {
    const f = path.basename(new URL(r.request().url()).pathname);
    if (!ENGINE || o.noEngine || !fs.existsSync(path.join(ENGINE, f))) return r.fulfill({ status: 404, body: "" });
    return r.fulfill({ contentType: f.endsWith(".wasm") ? "application/wasm" : "text/javascript", body: fs.readFileSync(path.join(ENGINE, f)) });
  });
  await page.route("**/data/**", async (r) => {
    const p = new URL(r.request().url()).pathname;
    const f = p.slice(p.indexOf("/data/") + 6);
    log.data.push(f);
    if (o.data && (await o.data(r, f)) !== undefined) return;
    if (f === "stations.json") return r.fulfill({ json: STATIONS });
    if (f === "hubs.json") return r.fulfill({ json: HUBS });
    if (f === "meta.json") return r.fulfill({ json: META });
    if (f === "forecast.json") return r.fulfill({ contentType: "application/json", body: read("forecast.json") });
    if (f.startsWith("forecast/")) {
      const file = path.join(FX, f);
      return fs.existsSync(file) ? r.fulfill({ contentType: "application/json", body: fs.readFileSync(file) }) : r.fulfill({ status: 404, body: "" });
    }
    if (f.startsWith("series/")) {
      const s = SERIES[f.slice(7)];
      return s ? r.fulfill({ json: s }) : r.fulfill({ status: 404, body: "" });
    }
    return r.fulfill({ status: 404, body: "" });
  });
  await page.goto(BASE + query);
  return { page, ctx, log };
}

/** Find a marker's center on the map by its fill color (pixels of the rendered canvas). */
async function markerXY(page, t) {
  const box = await page.locator(".map").boundingBox();
  const png = (await page.screenshot({ clip: box })).toString("base64");
  const [r, g, b] = MARKER[t];
  const c = await page.evaluate(async ({ png, r, g, b }) => {
    const img = new Image();
    img.src = `data:image/png;base64,${png}`;
    await img.decode();
    const cv = document.createElement("canvas");
    cv.width = img.width;
    cv.height = img.height;
    const x2 = cv.getContext("2d");
    x2.drawImage(img, 0, 0);
    const d = x2.getImageData(0, 0, cv.width, cv.height).data;
    let sx = 0, sy = 0, n = 0;
    for (let y = 0; y < cv.height; y++)
      for (let x = 0; x < cv.width; x++) {
        const i = (y * cv.width + x) * 4;
        if (Math.abs(d[i] - r) < 22 && Math.abs(d[i + 1] - g) < 22 && Math.abs(d[i + 2] - b) < 22) { sx += x; sy += y; n++; }
      }
    return n ? { x: sx / n, y: sy / n, n, w: cv.width } : null;
  }, { png, r, g, b });
  if (!c) return null;
  const k = box.width / c.w; // device pixel ratio
  return { x: box.x + c.x * k, y: box.y + c.y * k, n: c.n };
}

const text = (page, sel) => page.locator(sel).first().innerText({ timeout: 1000 }).catch(() => null);
const params = (page) => Object.fromEntries(new URL(page.url()).searchParams);

// ---------- scenarios ----------
const S = {};

// 1. Open A (slow detail + series), switch to B on the map before A's files return.
S.switchSiteMidFetch = async (browser) => {
  const slow = new Set(["forecast/490_ID.json", "series/490_ID.json"]);
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8&metric=depth&site=490:ID:SNTL", {
    data: async (r, f) => {
      if (slow.has(f)) {
        await sleep(4000);
        if (f.startsWith("forecast/")) await r.fulfill({ contentType: "application/json", body: read(f) });
        else await r.fulfill({ json: SERIES["490_ID.json"] });
        return true;
      }
    },
  });
  await page.waitForSelector("h2:has-text('Galena Summit')");
  await sleep(1500); // fitBounds animation
  const xy = await markerXY(page, "978:ID:SNTL");
  if (!xy) { await page.screenshot({ path: "/tmp/cc-nomarker.png" }); return { error: "marker for 978 not found (no WebGL?)" }; }
  await page.mouse.click(xy.x, xy.y);
  await page.waitForSelector("h2:has-text('Bogus Basin')", { timeout: 3000 });
  await sleep(800);
  const before = { h2: await text(page, "h2"), next72: await text(page, ".fc-head strong"), yTicks: await page.locator(".detail .chart").last().locator(".recharts-yAxis .recharts-cartesian-axis-tick-value").allTextContents() };
  await sleep(4500); // A's files arrive now
  const after = { h2: await text(page, "h2"), next72: await text(page, ".fc-head strong"), yTicks: await page.locator(".detail .chart").last().locator(".recharts-yAxis .recharts-cartesian-axis-tick-value").allTextContents(), url: params(page) };
  await ctx.close();
  return { expect: { h2: "Bogus Basin", next72: '2.9"', galenaNext72: '16"' }, before, after, wrong: after.h2 === "Bogus Basin" && after.next72 !== before.next72 };
};

// 2. Refresh with A open, Open-Meteo slow; switch to B before it answers. A's model run must not be blended into B.
S.switchSiteMidRefresh = async (browser) => {
  // A's response is Galena's run with precipitation x10, so it's easy to spot.
  const huge = (() => {
    const j = JSON.parse(read("om_galena.json"));
    for (const [k, v] of Object.entries(j.hourly)) if (k.startsWith("precipitation_")) j.hourly[k] = v.map((x) => (x == null ? x : x * 10));
    return JSON.stringify(j);
  })();
  let n = 0;
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8&metric=depth&site=490:ID:SNTL", {
    om: async (r) => {
      const first = n++ === 0;
      if (first) await sleep(4000);
      return r.fulfill({ contentType: "application/json", body: first ? huge : read("om_galena.json") });
    },
  });
  await page.waitForSelector(".fc-head strong");
  await sleep(1500);
  await page.click("button.refresh"); // Refresh with Galena open
  await sleep(300);
  const xy = await markerXY(page, "978:ID:SNTL");
  if (!xy) return { error: "marker not found" };
  await page.mouse.click(xy.x, xy.y);
  await page.waitForSelector("h2:has-text('Bogus Basin')");
  await page.waitForSelector(".fc-head strong");
  const before = { next72: await text(page, ".fc-head strong"), status: await text(page, ".forecast [role=status]") };
  await sleep(5000);
  const after = { h2: await text(page, "h2"), next72: await text(page, ".fc-head strong"), status: await text(page, ".forecast [role=status]"), days: await page.locator(".fc-days tbody td:nth-child(2) strong").allInnerTexts() };
  await ctx.close();
  return { engineLoaded: !!ENGINE, omCalls: log.om.length, before, after, expectNext72: '2.9"' };
};

// 3. NRCS answers 200 with a malformed body.
S.malformedNrcs = async (browser) => {
  const out = {};
  for (const [name, body] of [["[null]", [null]], ["no stationElement", null]]) {
    const { page, ctx, log } = await open(browser, "?from=boise&hours=8", {
      nrcs: (r, ts) => r.fulfill({ contentType: "application/json", body: JSON.stringify(body ?? ts.map((t) => ({ stationTriplet: t, data: [{ values: [] }] }))) }),
    });
    await page.waitForSelector(".freshness");
    await sleep(3000);
    const label1 = await text(page, ".freshness span");
    const disabled1 = await page.locator("button.refresh").getAttribute("aria-disabled");
    await page.click("button.refresh", { force: true }); // aria-disabled: a real tap still lands
    await sleep(1500);
    out[name] = { label: label1, refreshAriaDisabled: disabled1, labelAfterClick: await text(page, ".freshness span"), nrcsRequests: log.nrcs.length, errors: log.errors };
    await ctx.close();
  }
  return out;
};

// 4. forecast.json missing: what does an Idaho site's panel say?
S.forecastIndexMissing = async (browser) => {
  const { page, ctx } = await open(browser, "?from=boise&hours=8&metric=fcst3&site=490:ID:SNTL", {
    data: async (r, f) => (f === "forecast.json" ? (await r.fulfill({ status: 404, body: "" }), true) : undefined),
  });
  await page.waitForSelector("h2:has-text('Galena Summit')");
  await sleep(4000);
  const panel = await text(page, ".forecast");
  const help = await text(page, ".controls p.muted");
  await ctx.close();
  return { panel, metricHelp: help };
};

// 5/6. Bad, partial, and duplicate URL params.
S.urlParams = async (browser) => {
  const queries = [
    "?from=nowhere&hours=abc&metric=bogus&site=x",
    "?hours=",
    "?hours=0",
    "?hours=-3",
    "?hours=0.3",
    "?hours=99",
    "?hours=1e9",
    "?hours=Infinity",
    "?hours=0x10",
    "?hours=%20%204%20",
    "?from=ketchum&from=boise&hours=2&hours=8&metric=pctMed&metric=depth",
    "?metric=__proto__",
    "?metric=constructor",
    "?from=__proto__",
    "?from=",
    "?site=",
    "?from=boise&hours=8&site=490:ID:SNTL&site=978:ID:SNTL",
    "?from=BOISE",
  ];
  const out = [];
  const { page, ctx } = await open(browser, "?");
  for (const q of queries) {
    await page.goto(BASE + q);
    await page.waitForSelector(".count, .detail, .empty", { timeout: 5000 }).catch(() => {});
    await sleep(700);
    const selectVal = await page.locator("select").evaluate((s) => ({ value: s.value, shown: s.selectedIndex >= 0 ? s.options[s.selectedIndex].text : "(none)" }), null, { timeout: 1000 }).catch(() => null);
    const slider = await page.locator("input[type=range]").evaluate((s) => s.value, null, { timeout: 1000 }).catch(() => null);
    out.push({
      q,
      count: await text(page, ".count"),
      maxDrive: await text(page, ".controls label strong"),
      select: selectVal,
      slider,
      detail: await text(page, "h2"),
      fresh: await text(page, ".freshness span"),
      refreshDisabled: await page.locator("button.refresh").getAttribute("aria-disabled", { timeout: 1000 }).catch(() => null),
      urlAfter: new URL(page.url()).search,
    });
  }
  await ctx.close();
  return out;
};

// 7. Double-tap and triple-tap Refresh; count NRCS request sets.
S.doubleTapRefresh = async (browser) => {
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8", { nrcsDelay: 1500 });
  await page.waitForSelector(".freshness");
  await sleep(3000);
  const base = log.nrcs.length;
  await page.click("button.refresh");
  await page.click("button.refresh", { force: true });
  await page.locator("button.refresh").evaluate((b) => { b.click(); b.click(); }); // same task, before React re-renders
  await sleep(3000);
  const r = { initialRequests: base, afterTaps: log.nrcs.length - base, label: await text(page, ".freshness span") };
  await ctx.close();
  return r;
};

// 7b. Refresh, then change hub while the Refresh is in flight; then a stale slow answer lands after a fresh one.
S.staleLiveOverwrite = async (browser) => {
  let call = 0;
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8&metric=depth", {
    nrcs: async (r, ts) => {
      const k = call++;
      // Initial load: fast, depth 30. Refresh (k=1): slow, depth 11 (old). Hub change new stations: fast.
      if (k === 1) await sleep(3000);
      return r.fulfill({ contentType: "application/json", body: JSON.stringify(nrcsBody(ts, k === 1 ? () => 11 : undefined)) });
    },
  });
  await page.waitForSelector(".list");
  await sleep(2000);
  await page.click("button.refresh");
  await sleep(200);
  await page.selectOption("select", "ketchum");
  await sleep(4000);
  const r = { requests: log.nrcs.map((x) => x.ts.length), label: await text(page, ".freshness span"), firstVal: await text(page, ".list li .val") };
  await ctx.close();
  return r;
};

// 8. Refresh tapped while the site's forecast detail is still loading.
S.refreshBeforeDetail = async (browser) => {
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8&site=490:ID:SNTL", {
    data: async (r, f) => {
      if (f === "forecast/490_ID.json") { await sleep(3000); await r.fulfill({ contentType: "application/json", body: read(f) }); return true; }
    },
  });
  await page.waitForSelector("h2:has-text('Galena Summit')");
  await sleep(1200); // initial live fetch done, detail still loading
  const busy = await page.locator("button.refresh").getAttribute("aria-disabled");
  await page.click("button.refresh");
  await sleep(4000);
  const r = { refreshWasEnabled: busy === "false", openMeteoCalls: log.om.length, status: await text(page, ".forecast [role=status]") };
  await ctx.close();
  return r;
};

// 9. Toggle models until none are left; then "Use all models".
S.modelToggles = async (browser) => {
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8&site=490:ID:SNTL");
  await page.waitForSelector(".chips .chip");
  await sleep(1500);
  const chips = page.locator(".chips .chip");
  const n = await chips.count();
  const disabled = await chips.first().isDisabled();
  for (let i = 0; i < n; i++) await chips.nth(i).click({ force: true }).catch(() => {});
  await sleep(500);
  const pressed = await chips.evaluateAll((bs) => bs.map((b) => b.getAttribute("aria-pressed")));
  const days = await page.locator(".fc-days tbody td:nth-child(2) strong").allInnerTexts();
  const panelText = await text(page, ".forecast");
  await page.click("text=Use all models").catch(() => {});
  await sleep(300);
  const pressedAfter = await chips.evaluateAll((bs) => bs.map((b) => b.getAttribute("aria-pressed")));
  const r = { engineLoaded: !!ENGINE, chipsDisabled: disabled, pressed, days, pressedAfter, hasNaN: /NaN|undefined/.test(panelText || ""), om: log.om.length, errors: log.errors };
  await ctx.close();
  return r;
};

// 10. site param out of range, then widen; and a site that falls out of range while open.
S.siteOutOfRange = async (browser) => {
  const { page, ctx } = await open(browser, "?from=boise&hours=2&site=490:ID:SNTL");
  await page.waitForSelector(".count");
  await sleep(500);
  const a = { detail: await text(page, "h2"), url: params(page) };
  await page.locator("input[type=range]").fill("4");
  await sleep(500);
  const b = { detail: await text(page, "h2"), url: params(page) };
  await page.locator("input[type=range]").fill("2");
  await sleep(500);
  const c = { detail: await text(page, "h2"), count: await text(page, ".count"), url: params(page) };
  await ctx.close();
  return { hours2: a, widenTo4: b, shrinkBackTo2: c };
};

// 11. Failed Idaho station and a non-Idaho site.
S.uncoveredSites = async (browser) => {
  const out = {};
  for (const t of ["999:ID:SNTL", "312:ID:SNTL", "1000:UT:SNTL"]) {
    const { page, ctx } = await open(browser, `?from=boise&hours=8&site=${t}`);
    await page.waitForSelector(".forecast");
    await sleep(800);
    out[t] = await text(page, ".forecast p.muted");
    await ctx.close();
  }
  return out;
};

// 12. Back/forward.
S.backForward = async (browser) => {
  const { page, ctx } = await open(browser, "?from=boise&hours=8");
  await page.waitForSelector(".list");
  const len0 = await page.evaluate(() => history.length);
  await page.click(".list li button");
  await sleep(500);
  await page.selectOption("select", "ketchum").catch(() => {});
  await sleep(500);
  const len1 = await page.evaluate(() => history.length);
  const url1 = page.url();
  await page.goBack().catch(() => {});
  await sleep(800);
  const r = { historyLenBefore: len0, historyLenAfter: len1, urlBeforeBack: url1, urlAfterBack: page.url() };
  await ctx.close();
  return r;
};

// 13. Engine blocked: toggles and Refresh.
S.engineBlocked = async (browser) => {
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8&site=490:ID:SNTL", { noEngine: true });
  await page.waitForSelector(".chips .chip");
  await sleep(1500);
  const disabled = await page.locator(".chips .chip").first().isDisabled();
  await page.click("button.refresh");
  await sleep(1500);
  const r = { chipsDisabled: disabled, status: await text(page, ".forecast [role=status]"), om: log.om.length };
  await ctx.close();
  return r;
};

// 14. Auto-refresh (published forecast > 6 h old) for A, switch to B whose auto-refresh answers first.
S.autoRefreshRace = async (browser) => {
  const huge = (() => {
    const j = JSON.parse(read("om_galena.json"));
    for (const [k, v] of Object.entries(j.hourly)) if (k.startsWith("precipitation_")) j.hourly[k] = v.map((x) => (x == null ? x : x * 10));
    return JSON.stringify(j);
  })();
  let n = 0;
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8&site=490:ID:SNTL", {
    now: "2026-12-18T12:00:00Z",
    om: async (r) => {
      const first = n++ === 0;
      if (first) await sleep(4000);
      return r.fulfill({ contentType: "application/json", body: first ? huge : read("om_galena.json") });
    },
  });
  await page.waitForSelector(".fc-head strong");
  await sleep(1500);
  const xy = await markerXY(page, "978:ID:SNTL");
  if (!xy) return { error: "marker not found" };
  await page.mouse.click(xy.x, xy.y);
  await page.waitForSelector("h2:has-text('Bogus Basin')");
  await sleep(1500);
  const before = { next72: await text(page, ".fc-head strong"), status: await text(page, ".forecast [role=status]") };
  await sleep(4500);
  const after = { h2: await text(page, "h2"), next72: await text(page, ".fc-head strong"), status: await text(page, ".forecast [role=status]") };
  await ctx.close();
  return { omCalls: log.om.length, before, after };
};


// 15. NRCS down, then back: Retry recovers (F24).
S.nrcsDownThenRetry = async (browser) => {
  let down = true;
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8", {
    nrcs: (r, ts) => (down ? r.fulfill({ status: 503, body: "" }) : r.fulfill({ contentType: "application/json", body: JSON.stringify(nrcsBody(ts)) })),
  });
  await page.waitForSelector(".list");
  await sleep(2000);
  const a = { label: await text(page, ".freshness span"), button: await text(page, "button.refresh") };
  down = false;
  await page.click("button.refresh");
  await sleep(1500);
  const r = { down: a, afterRetry: { label: await text(page, ".freshness span"), button: await text(page, "button.refresh") }, requests: log.nrcs.length };
  await ctx.close();
  return r;
};

// 16. Refresh three times with a site open while Open-Meteo is slow (NRCS fast): calls and status line.
S.tripleRefreshSlowOpenMeteo = async (browser) => {
  let n = 0;
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8&site=490:ID:SNTL", {
    om: async (r) => {
      const k = n++;
      await sleep(k === 0 ? 4000 : 1000); // the first (oldest) answers last
      return r.fulfill({ contentType: "application/json", body: read("om_galena.json") });
    },
  });
  await page.waitForSelector(".fc-head strong");
  await sleep(1500);
  const statuses = [];
  for (let i = 0; i < 3; i++) {
    await page.click("button.refresh", { force: true });
    await sleep(500);
  }
  for (let i = 0; i < 10; i++) {
    statuses.push(await text(page, ".forecast [role=status]"));
    await sleep(500);
  }
  const r = { openMeteoCalls: log.om.length, statuses: [...new Set(statuses)] };
  await ctx.close();
  return r;
};

// 17. Covered station whose detail file is missing (F32), then Refresh.
S.detail404ThenRefresh = async (browser) => {
  const { page, ctx, log } = await open(browser, "?from=boise&hours=8&site=490:ID:SNTL", {
    data: async (r, f) => (f === "forecast/490_ID.json" ? (await r.fulfill({ status: 404, body: "" }), true) : undefined),
  });
  await page.waitForSelector("h2:has-text('Galena Summit')");
  await sleep(1500);
  const a = await text(page, ".forecast");
  await page.click("button.refresh");
  await sleep(1500);
  const r = { panel: a, afterRefresh: await text(page, ".forecast"), om: log.om.length };
  await ctx.close();
  return r;
};

(async () => {
  const browser = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"] });
  const want = process.argv.slice(2);
  const results = {};
  for (const [name, fn] of Object.entries(S)) {
    if (want.length && !want.includes(name)) continue;
    try {
      results[name] = await fn(browser);
    } catch (e) {
      results[name] = { threw: String(e).slice(0, 500) };
    }
    console.log(name, JSON.stringify(results[name], null, 1));
  }
  await browser.close();
})();

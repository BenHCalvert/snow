// Loop-2 adversarial review (hostile data source): browser reproductions against the built site.
//   cd web && npx vite build && (npx vite preview --port 4173 &) && NODE_PATH=/opt/node-tools/node_modules node hostile.loop2.e2e.cjs
// All data, NRCS and tiles are routed; nothing leaves the machine.
const { chromium } = require("playwright");

const BASE = process.env.BASE || "http://localhost:4173/";
const station = (t, name, depth) => ({
  t, name, st: "ID", elev: 8000, lat: 43.8, lon: -114.7, depth, dDepth3: 1, dDepth7: 2, swe: 10, dSwe7: 0.5,
  pctMed: 100, tmax3: 30, tmin3: 10, asof: "2026-12-18", stale: false,
});
const STATIONS = [station("490:ID:SNTL", "Galena Summit", 40), station("978:ID:SNTL", "Bogus Basin", 30)];
const HUBS = [{ id: "boise", name: "Boise, ID", lat: 43.6, lon: -116.2, drive: { "490:ID:SNTL": 2.5, "978:ID:SNTL": 1 } }];
const META = { built: "2026-12-18T05:30+00:00", wy: 2027, stations: 2, reporting: 2 };

async function page(browser, { forecast, nrcs }) {
  const ctx = await browser.newContext();
  const p = await ctx.newPage();
  await p.route("**/*", (r) => {
    const u = r.request().url();
    const body = (o, status = 200) => r.fulfill({ status, contentType: "application/json", body: JSON.stringify(o) });
    if (u.endsWith("data/stations.json")) return body(STATIONS);
    if (u.endsWith("data/hubs.json")) return body(HUBS);
    if (u.endsWith("data/meta.json")) return body(META);
    if (u.endsWith("data/forecast.json")) return body(forecast);
    if (u.includes("wcc.sc.egov.usda.gov")) return nrcs ? body(nrcs(new URL(u))) : r.abort();
    if (u.startsWith(BASE)) return r.continue();
    return r.abort(); // tiles, terrain
  });
  await p.goto(`${BASE}?from=boise&hours=4&metric=depth`);
  await p.waitForTimeout(2500);
  const text = await p.locator("body").innerText();
  await ctx.close();
  return text;
}

(async () => {
  const browser = await chromium.launch();
  const results = [];

  // 1. T12: a forecast.json whose site record lacks the hourly array (e.g. a last-good republished from the cache
  //    by an older engine, or a poisoned cache entry). Spec: forecast hidden with a message, map and list work.
  const bad = await page(browser, {
    forecast: { status: "stale", built: "2026-12-18T05:00Z", attribution: "", sites: { "490:ID:SNTL": { f3: 3, h0: 1797000000 } } }, // h0 present, hourly array `s` missing
  });
  results.push(["T12 bad forecast site record", /Something went wrong showing snow data/.test(bad) ? "WHOLE PAGE DOWN" : "page ok", bad.slice(0, 120)]);

  const good = await page(browser, { forecast: { status: "unavailable", reason: "x", built: "", attribution: "" } });
  results.push(["control: forecast unavailable", /Galena Summit/.test(good) ? "page ok" : "page broken", good.slice(0, 120)]);

  // 2. Ruling M7: negative live NRCS depth (sensor fault) shown and ranked.
  const neg = await page(browser, {
    forecast: { status: "unavailable", reason: "x", built: "", attribution: "" },
    nrcs: (u) => u.searchParams.get("stationTriplets").split(",").map((t) => ({
      stationTriplet: t,
      data: [
        { stationElement: { elementCode: "SNWD" }, values: [{ date: new Date(Date.now() - 3600e3).toISOString().slice(0, 13).replace("T", " ") + ":00", value: t.startsWith("490") ? -12 : 30 }] },
        { stationElement: { elementCode: "WTEQ" }, values: [] },
      ],
    })),
  });
  results.push(["M7 negative live depth", /-12"/.test(neg) ? 'shows -12"' : "not shown", neg.replace(/\s+/g, " ").slice(0, 300)]);

  await browser.close();
  for (const r of results) console.log(r.join(" | "));
})();

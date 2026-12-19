// Confused-client review harness: real Chromium against `vite preview` (dist/), every network route stubbed.
//   node web/e2e-cc/harness.mjs [baseUrl]    (start `npx vite preview --port 4173 --strictPort` in web/ first)
import { createRequire } from "node:module";
import * as F from "./fixtures.mjs";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PW ?? "/opt/node-tools/node_modules/playwright");

export const BASE = process.argv[2] ?? "http://localhost:4173/";

/** Counters and knobs a scenario can read and change while it runs. */
export function makeNet() {
  return {
    log: [], // every stubbed request, in order: { kind, url, at }
    nrcsDelay: 300,
    nrcs: null, // (url) => undefined | { status, body } | "abort" | "hang"
    omDelay: 300,
    om: null,
    data: null, // (path) => undefined | { status, body } | "hang" | { delay }
    chunk: null, // (url) => undefined | "abort" | { delay }
    engine: null, // (url) => undefined | "abort" | { delay }
    built: null, // meta.built
    nowMs: () => Date.now(),
    depthFor: undefined,
    hold: new Set(), // pending release functions
  };
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const json = (route, body, status = 200) =>
  route.fulfill({ status, contentType: "application/json", headers: { "access-control-allow-origin": "*" }, body: typeof body === "string" ? body : JSON.stringify(body) });

async function hang(net, route) {
  await new Promise((r) => net.hold.add(r));
  return route.abort().catch(() => {});
}

export async function wire(page, net) {
  await page.route("**/*", async (route) => {
    const url = route.request().url();
    const u = new URL(url);
    const at = Date.now();
    if (u.hostname === "wcc.sc.egov.usda.gov") {
      net.log.push({ kind: "nrcs", url, at, n: (u.searchParams.get("stationTriplets") ?? "").split(",").length });
      const o = net.nrcs?.(url);
      if (o === "hang") return hang(net, route);
      await sleep(o?.delay ?? net.nrcsDelay);
      if (o === "abort") return route.abort();
      if (o?.status) return json(route, o.body ?? {}, o.status);
      return json(route, o?.body ?? F.nrcsBody(url, net.nowMs(), net.depthFor));
    }
    if (u.hostname.endsWith("open-meteo.com")) {
      net.log.push({ kind: "om", url, at });
      const o = net.om?.(url);
      if (o === "hang") return hang(net, route);
      await sleep(o?.delay ?? net.omDelay);
      if (o === "abort") return route.abort();
      if (o?.status) return json(route, o.body ?? {}, o.status);
      return json(route, o?.body ?? F.openMeteoBody(url, net.nowMs()));
    }
    if (u.hostname === "tiles.openfreemap.org") return json(route, F.STYLE);
    if (u.hostname === "s3.amazonaws.com") return route.fulfill({ status: 204, body: "" });
    if (u.hostname !== "localhost") return route.abort();
    const p = u.pathname;
    if (p.includes("/data/")) {
      net.log.push({ kind: "data", url: p, at });
      const name = p.slice(p.indexOf("/data/") + 6);
      const o = net.data?.(name);
      if (o === "hang") return hang(net, route);
      if (o?.delay) await sleep(o.delay);
      if (o?.status) return json(route, o.body ?? {}, o.status);
      if (name === "stations.json") return json(route, F.STATIONS);
      if (name === "hubs.json") return json(route, F.HUBS);
      if (name === "meta.json") return json(route, F.META(net.built ?? new Date(net.nowMs() - 2 * 3600_000).toISOString()));
      if (name === "forecast.json") return json(route, F.FORECAST);
      if (name.startsWith("series/")) return json(route, F.SERIES(name));
      if (name.startsWith("forecast/")) {
        const [num, st] = name.slice(9, -5).split("_");
        if (num === "490" || num === "978") return json(route, F.DETAIL(`${num}:${st}:SNTL`));
        return json(route, {}, 404);
      }
      return json(route, {}, 404);
    }
    if (p.includes("/assets/SiteDetail")) {
      net.log.push({ kind: "chunk", url: p, at });
      const o = net.chunk?.(url);
      if (o === "hang") return hang(net, route);
      if (o?.delay) await sleep(o.delay);
      if (o === "abort" || o?.abort) return route.abort();
    }
    if (p.includes("/engine/")) {
      net.log.push({ kind: "engine", url: p, at });
      const o = net.engine?.(url);
      if (o === "hang") return hang(net, route);
      if (o?.delay) await sleep(o.delay);
      if (o === "abort" || o?.abort) return route.abort();
    }
    return route.continue();
  });
}

export async function launch() {
  return chromium.launch({ args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader"] });
}

/** A fresh page with stubbed network; `clock` (ms) sets the page's start time and lets it run from there. */
export async function newPage(browser, net, { clock, viewport = { width: 1200, height: 900 } } = {}) {
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage();
  page.errors = [];
  page.on("pageerror", (e) => page.errors.push(String(e)));
  page.on("console", (m) => {
    const t = m.text();
    if ((m.type() === "error" || m.type() === "warning") && !/GL Driver|Failed to load resource|Failed to fetch|terrain/.test(t))
      page.errors.push(`${m.type()}: ${t.slice(0, 300)}`);
  });
  if (clock != null) {
    const t0 = Date.now();
    await page.clock.install({ time: clock });
    net.nowMs = () => clock + (Date.now() - t0);
  }
  await wire(page, net);
  return page;
}

export const header = (page) => page.locator(".freshness span").first().innerText();
export const urlParams = (page) => Object.fromEntries(new URL(page.url()).searchParams);
export const text = (page) => page.locator("body").innerText();

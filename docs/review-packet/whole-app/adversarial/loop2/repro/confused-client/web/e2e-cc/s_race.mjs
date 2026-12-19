// Repeated and raced actions: Refresh taps, site switches mid-fetch, auto-refresh, engine still loading.
import { launch, makeNet, newPage, BASE, header } from "./harness.mjs";
import * as F from "./fixtures.mjs";
const b = await launch();
const FRESH = Date.parse("2026-12-18T08:00:00Z"); // published 2.5 h ago
const STALE = Date.parse("2026-12-19T07:00:00Z"); // published 25.5 h ago: opening a site auto-refreshes
const out = {};
const count = (net, kind, since = 0) => net.log.filter((l) => l.kind === kind && l.at >= since).length;
const perLat = (net) => (url) => {
  const lat = Number(new URL(url).searchParams.get("latitude"));
  return { body: F.openMeteoBody(url, net.nowMs(), lat > 44 ? 0.3 : 0.01) };
};
const head = (page) => page.locator(".fc-head strong").first().innerText({ timeout: 300 }).catch(() => null);
const fstatus = (page) => page.locator(".forecast [role=status]").innerText({ timeout: 300 }).catch(() => null);
const openSite = async (page, name) => {
  if (await page.locator("button.close").count()) await page.locator("button.close").click();
  await page.locator(".list li button", { hasText: name }).first().click();
};

// R1: Refresh double-tapped right after the list appears (inside the 400 ms debounce).
{
  const net = makeNet();
  const page = await newPage(b, net, { clock: FRESH });
  await page.goto(BASE + "?from=boise&hours=4");
  await page.waitForSelector(".refresh");
  await page.locator(".refresh").dblclick();
  await page.waitForTimeout(2000);
  out.R1 = { nrcsRequests: count(net, "nrcs"), stations: net.log.filter((l) => l.kind === "nrcs").map((l) => l.n), header: await header(page) };
  // R2: three taps inside the cooldown.
  const t = Date.now();
  for (let i = 0; i < 3; i++) await page.locator(".refresh").click();
  await page.waitForTimeout(800);
  out.R2 = { nrcsRequests: count(net, "nrcs", t), header: await header(page), aria: await page.locator(".refresh").getAttribute("aria-disabled") };
  await page.context().close();
}

// R3: Refresh with Galena open (fresh build), then switch to Bogus before either fetch returns.
{
  const net = makeNet();
  net.om = perLat(net);
  net.omDelay = 2500;
  net.nrcsDelay = 2500;
  const page = await newPage(b, net, { clock: FRESH });
  await page.goto(BASE + "?from=boise&hours=4&site=490:ID:SNTL");
  await page.waitForSelector(".chip");
  await page.waitForTimeout(3500);
  const before = await head(page);
  await page.locator(".refresh").click();
  await page.waitForTimeout(400);
  const during = await fstatus(page);
  await openSite(page, "Bogus");
  await page.waitForTimeout(4000);
  out.R3 = { galenaHeadBefore: before, galenaStatusDuring: during, bogus: await page.locator(".detail h2").innerText(), bogusHead: await head(page),
    bogusStatus: await fstatus(page), om: net.log.filter((l) => l.kind === "om").map((l) => new URL(l.url).searchParams.get("latitude")) };
  // back to Galena: does it show Galena's own run (it was aborted) or nothing?
  await openSite(page, "Galena");
  await page.waitForTimeout(2000);
  out.R3.galenaAgain = { head: await head(page), status: await fstatus(page) };
  await page.context().close();
}

// R4: stale build: open Galena (auto refresh in flight), switch to Bogus before it returns.
{
  const net = makeNet();
  net.om = perLat(net);
  net.omDelay = 3000;
  const page = await newPage(b, net, { clock: STALE });
  await page.goto(BASE + "?from=boise&hours=4&site=490:ID:SNTL");
  await page.waitForSelector(".chip");
  await page.waitForTimeout(1200);
  const gStatus = await fstatus(page);
  await openSite(page, "Bogus");
  await page.waitForTimeout(5000);
  out.R4 = { galenaStatus: gStatus, bogusHead: await head(page), bogusStatus: await fstatus(page),
    om: net.log.filter((l) => l.kind === "om").map((l) => new URL(l.url).searchParams.get("latitude")) };
  await openSite(page, "Galena");
  await page.waitForTimeout(4500);
  out.R4.galenaAgain = { head: await head(page), status: await fstatus(page), omTotal: count(net, "om") };
  await page.context().close();
}

// R5: stale build, engine slow: open and close three sites before the engine arrives.
{
  const net = makeNet();
  net.om = perLat(net);
  net.engine = () => ({ delay: 3000 });
  const page = await newPage(b, net, { clock: STALE });
  await page.goto(BASE + "?from=boise&hours=4");
  await page.waitForSelector(".list li");
  await page.waitForTimeout(2500); // chunk prefetched
  for (const n of ["Galena", "Bogus", "Galena"]) {
    await openSite(page, n);
    await page.waitForTimeout(700);
  }
  await page.locator("button.close").click(); // nothing open now
  await page.waitForTimeout(9000);
  out.R5 = { omRequestsWithNothingOpen: count(net, "om") };
  await page.context().close();
}

// R6: NRCS hangs: Refresh disabled, then the 20 s timeout; Retry afterwards; hub change mid-fetch.
{
  const net = makeNet();
  let hangs = true;
  net.nrcs = () => (hangs ? "hang" : undefined);
  const page = await newPage(b, net, { clock: FRESH });
  await page.goto(BASE + "?from=boise&hours=4");
  await page.waitForSelector(".refresh");
  await page.waitForTimeout(1000);
  const h1 = await header(page);
  await page.selectOption("select", "ketchum");
  await page.waitForTimeout(1000);
  const h2 = await header(page);
  await page.waitForTimeout(21_000);
  const h3 = await header(page);
  hangs = false;
  for (const r of net.hold) r();
  await page.locator(".refresh").click();
  await page.waitForTimeout(1500);
  out.R6 = { during: h1, afterHubChange: h2, afterTimeout: h3, afterRetry: await header(page), button: await page.locator(".refresh").innerText() };
  await page.context().close();
}
console.log(JSON.stringify(out, null, 1));
await b.close();

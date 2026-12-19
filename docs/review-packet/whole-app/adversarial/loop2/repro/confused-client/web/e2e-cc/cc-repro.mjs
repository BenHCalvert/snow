// Confused-client review, loop 2: one script that reproduces each confirmed finding in real Chromium against
// `vite preview` of `vite build` (all network stubbed from fixtures). Prints REPRODUCED / held per check.
//   cd web && npx vite build && npx vite preview --port 4173 --strictPort &   then   node e2e-cc/cc-repro.mjs
import { launch, makeNet, newPage, BASE, header } from "./harness.mjs";
import * as F from "./fixtures.mjs";

const b = await launch();
const FRESH = Date.parse("2026-12-18T08:00:00Z"); // fixture forecast built 05:30Z: 2.5 h old, no automatic refresh
const STALE = Date.parse("2026-12-19T07:00:00Z"); // 25.5 h old: opening an Idaho site fetches a run automatically
const results = [];
const report = (id, bug, detail) => {
  results.push({ id, result: bug ? "REPRODUCED" : "held", detail });
  console.log(`${id}: ${bug ? "REPRODUCED" : "held"} ${JSON.stringify(detail)}`);
};
const om = (net) => net.log.filter((l) => l.kind === "om").length;
const fstatus = (page) => page.locator(".forecast [role=status]").innerText({ timeout: 300 }).catch(() => null);
const openSite = async (page, name) => {
  if (await page.locator("button.close").count()) await page.locator("button.close").click();
  await page.locator(".list li button", { hasText: name }).first().click();
};
const run = async (fn) => {
  const net = makeNet();
  const ctx = { net };
  try {
    await fn(net, ctx);
  } finally {
    await ctx.page?.context().close();
  }
};

// CC2-1: one failed load of the lazy detail chunk breaks every site's details for the rest of the session.
await run(async (net, ctx) => {
  let n = 0;
  net.chunk = () => (++n === 1 ? "abort" : undefined); // only the very first request fails
  const page = (ctx.page = await newPage(b, net, { clock: FRESH }));
  await page.goto(BASE + "?from=boise&hours=4");
  await page.waitForSelector(".list li");
  await openSite(page, "Galena"); // before the 2 s prefetch
  await page.waitForTimeout(1500);
  const first = await page.locator(".detail").innerText();
  await page.locator("text=Back to the list").click();
  await page.waitForTimeout(2500); // the prefetch now succeeds
  await openSite(page, "Bogus");
  await page.waitForTimeout(2500);
  const later = await page.locator(".detail").innerText();
  report("CC2-1 chunk failure is permanent", /Couldn't show/.test(later), {
    firstOpen: first.split("\n")[0], laterOpenOtherSite: later.split("\n")[0], chunkRequests: net.log.filter((l) => l.kind === "chunk").length,
  });
});

// CC2-2: Refresh tapped while the detail chunk or forecast.json is still loading is dropped (no new model run).
for (const stage of ["chunk", "forecast.json", "forecast/490_ID.json (control)"]) {
  await run(async (net, ctx) => {
    if (stage === "chunk") net.chunk = () => ({ delay: 4000 });
    else if (stage === "forecast.json") net.data = (p) => (p === "forecast.json" ? { delay: 4000 } : undefined);
    else net.data = (p) => (p.startsWith("forecast/") ? { delay: 4000 } : undefined);
    const page = (ctx.page = await newPage(b, net, { clock: FRESH }));
    await page.goto(BASE + "?from=boise&hours=4&site=490:ID:SNTL");
    await page.waitForSelector(".refresh");
    await page.waitForTimeout(1200);
    await page.locator(".refresh").click();
    await page.waitForTimeout(7000);
    report(`CC2-2 Refresh while ${stage} loads`, om(net) === 0, { openMeteoRequests: om(net), status: await fstatus(page) });
  });
}

// CC2-3: models turned off while the engine loads; the engine then fails. Chips say "off" (and are disabled) but the
// numbers are the published blend of all 8 models.
await run(async (net, ctx) => {
  net.engine = () => ({ delay: 3000, abort: true });
  const page = (ctx.page = await newPage(b, net, { clock: FRESH }));
  await page.goto(BASE + "?from=boise&hours=4&site=490:ID:SNTL");
  await page.waitForSelector(".chip");
  const head0 = await page.locator(".fc-head strong").innerText();
  for (const m of ["ECMWF", "AIFS", "GFS", "ICON"]) await page.locator(".chip", { hasText: m }).first().click();
  await page.waitForTimeout(5000);
  const chips = await page.locator(".chip").allInnerTexts();
  const disabled = await page.locator(".chip[disabled]").count();
  const blendOf = await page.locator(".fc-head p").innerText();
  const head1 = await page.locator(".fc-head strong").innerText();
  report("CC2-3 chips off but published blend shown", disabled > 0 && chips.some((c) => /off$/.test(c)) && /Blend of 8/.test(blendOf), {
    chips, disabled, blendOf: blendOf.slice(0, 22), next72Before: head0, next72After: head1,
  });
});

// CC2-4: "the last model can't be turned off" is per model, not per day: leaving only HRRR empties the forecast.
await run(async (net, ctx) => {
  const page = (ctx.page = await newPage(b, net, { clock: FRESH }));
  await page.goto(BASE + "?from=boise&hours=4&site=490:ID:SNTL");
  await page.waitForSelector(".chip");
  await page.waitForTimeout(1500); // engine loaded
  for (const m of ["RRFS", "NBM", "ECMWF", "AIFS", "GFS", "ICON", "GEM"]) await page.locator(".chip", { hasText: m }).first().click();
  await page.waitForTimeout(500);
  const days = (await page.locator(".fc-days tbody tr").allInnerTexts()).map((r) => r.replace(/\s+/g, " ").slice(0, 28));
  const head = await page.locator(".fc-head").count();
  const empty = days.filter((d) => /– – –/.test(d)).length;
  report("CC2-4 only HRRR left: empty forecast", empty >= 4 && head === 0, { days, next72Shown: head > 0, hrrrChip: (await page.locator(".chip").first().innerText()) });
});

// CC2-5: sites opened and closed while the engine is still loading each send an Open-Meteo request after it loads,
// though no panel is open any more (an already-aborted signal is ignored by fetchOpenMeteo).
await run(async (net, ctx) => {
  net.engine = () => ({ delay: 3000 });
  const page = (ctx.page = await newPage(b, net, { clock: STALE }));
  await page.goto(BASE + "?from=boise&hours=4");
  await page.waitForSelector(".list li");
  await page.waitForTimeout(2500);
  for (const n of ["Galena", "Bogus", "Galena"]) {
    await openSite(page, n);
    await page.waitForTimeout(700);
  }
  await page.locator("button.close").click();
  const closedAt = Date.now();
  await page.waitForTimeout(9000);
  const after = net.log.filter((l) => l.kind === "om" && l.at >= closedAt).length;
  report("CC2-5 Open-Meteo calls for closed panels", after > 0, { openMeteoRequestsAfterAllClosed: after });
});

// CC2-6: the detail chunk hangs: "Loading…" with no close or back control, and Escape does nothing.
await run(async (net, ctx) => {
  net.chunk = () => "hang";
  const page = (ctx.page = await newPage(b, net, { clock: FRESH }));
  await page.goto(BASE + "?from=boise&hours=4");
  await page.waitForSelector(".list li");
  await openSite(page, "Galena");
  await page.waitForTimeout(1000);
  await page.keyboard.press("Escape");
  await page.waitForTimeout(15_000);
  const controls = (await page.locator("button.close").count()) + (await page.locator("text=Back to the list").count());
  const list = await page.locator(".list").count();
  const loading = (await page.locator(".panel").innerText()).includes("Loading…");
  report("CC2-6 hung chunk: no way back but the hub menu", controls === 0 && list === 0 && loading, { controls, listShown: list > 0, loadingAfter16s: loading });
  for (const r of net.hold) r();
});

// CC2-7: while forecast.json is loading, the forecast ranking says it "isn't available right now".
await run(async (net, ctx) => {
  net.data = (p) => (p === "forecast.json" ? { delay: 5000 } : undefined);
  const page = (ctx.page = await newPage(b, net, { clock: FRESH }));
  await page.goto(BASE + "?from=boise&hours=4&metric=fcst3");
  await page.waitForSelector(".list li");
  const help = await page.locator(".controls p.muted").innerText();
  await page.waitForTimeout(6000);
  const later = await page.locator(".list li .val").first().innerText();
  report("CC2-7 'unavailable' while loading", /isn't available right now/.test(help) && later !== "–", { helpWhileLoading: help.slice(-75), firstValueOnceLoaded: later });
});

// Held checks (coverage).
await run(async (net, ctx) => {
  const page = (ctx.page = await newPage(b, net, { clock: FRESH }));
  await page.goto(BASE + "?from=boise&hours=4");
  await page.waitForSelector(".refresh");
  await page.locator(".refresh").dblclick(); // inside the 400 ms debounce
  await page.waitForTimeout(2000);
  const n1 = net.log.filter((l) => l.kind === "nrcs").length;
  for (let i = 0; i < 3; i++) await page.locator(".refresh").click(); // inside the cooldown
  await page.waitForTimeout(800);
  const n2 = net.log.filter((l) => l.kind === "nrcs").length;
  report("held: double tap at load / taps in cooldown", n1 !== 2 || n2 !== 2, { nrcsAfterDoubleTap: n1, nrcsAfterCooldownTaps: n2, header: await header(page) });
});
await run(async (net, ctx) => {
  net.om = (url) => ({ body: F.openMeteoBody(url, net.nowMs(), Number(new URL(url).searchParams.get("latitude")) > 44 ? 0.3 : 0.01) });
  net.omDelay = 3000;
  const page = (ctx.page = await newPage(b, net, { clock: STALE }));
  await page.goto(BASE + "?from=boise&hours=4&site=490:ID:SNTL");
  await page.waitForSelector(".chip");
  await page.waitForTimeout(1000);
  await page.locator(".refresh").click(); // during the automatic refresh
  await openSite(page, "Bogus"); // before Galena's run returns
  await page.waitForTimeout(5000);
  const bogus = await page.locator(".fc-head strong").innerText();
  await openSite(page, "Galena");
  await page.waitForTimeout(4500);
  const galena = await page.locator(".fc-head strong").innerText();
  report("held: runs stay with their station", !(parseFloat(bogus) > 100 && parseFloat(galena) < 50), { bogus, galena, openMeteo: om(net) });
});
await run(async (net, ctx) => {
  net.nrcs = () => ({ status: 503 });
  const page = (ctx.page = await newPage(b, net, { clock: FRESH }));
  await page.goto(BASE + "?from=boise&hours=4&site=999:ID:SNTL");
  await page.waitForSelector(".refresh");
  await page.waitForTimeout(1500);
  const h1 = await header(page);
  const fc = await page.locator(".forecast p.small").first().innerText();
  net.nrcs = null;
  await page.locator(".refresh").click();
  await page.waitForTimeout(1500);
  report("held: NRCS down then Retry; failed Idaho station", !(/Couldn't reach NRCS/.test(h1) && /isn't available for this station/.test(fc) && /Live hourly/.test(await header(page))), {
    down: h1, forecastText: fc.slice(0, 60), afterRetry: await header(page),
  });
});

console.log(JSON.stringify(results, null, 1));
await b.close();

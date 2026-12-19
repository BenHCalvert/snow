// Live browser timing for Snow Within Reach (measurement only). Usage: node browser.cjs <scenario> <runs> [nothrottle]
const { chromium } = require('/opt/node22/lib/node_modules/playwright');
const BASE = 'http://localhost:4173/';
const [scenario, runsArg, flag] = process.argv.slice(2);
const RUNS = +runsArg || 1, THROTTLE = flag !== 'nothrottle';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const INIT = `(() => {
  window.__m = {}; window.__ev = [];
  const mark = (k) => { if (!(k in window.__m)) window.__m[k] = performance.now(); };
  window.__mark = mark;
  try { performance.setResourceTimingBufferSize(5000); } catch {}
  for (const C of [self.WebGLRenderingContext, self.WebGL2RenderingContext]) {
    if (!C) continue;
    const P = C.prototype, ss = P.shaderSource, at = P.attachShader, up = P.useProgram, de = P.drawElements;
    const circleSh = new WeakSet(), circleProg = new WeakSet(), cur = new WeakMap();
    P.shaderSource = function (sh, src) { if (/circle_center/.test(src)) circleSh.add(sh); return ss.call(this, sh, src); };
    P.attachShader = function (p, sh) { if (circleSh.has(sh)) circleProg.add(p); return at.call(this, p, sh); };
    P.useProgram = function (p) { cur.set(this, p); return up.call(this, p); };
    P.drawElements = function (...a) { const p = cur.get(this); if (p && circleProg.has(p)) mark('circleDraw'); return de.apply(this, a); };
  }
  let lastFresh = '';
  const obs = () => {
    const f = document.querySelector('.freshness span');
    if (f) {
      const t = f.textContent;
      if (t !== lastFresh) { lastFresh = t; window.__ev.push([performance.now(), 'fresh', t]); }
      if (t.includes('Live hourly readings')) mark('liveLabel');
    }
    if (document.querySelector('canvas.maplibregl-canvas')) mark('canvas');
    if (document.querySelector('p.count')) mark('list');
    if (document.querySelector('section.detail .chart svg')) mark('seriesChart');
    if (document.querySelector('table.fc-days')) mark('fcDays');
    const st = document.querySelector('section.forecast p[role=status]');
    if (st && st.textContent !== window.__fcStatus) { window.__fcStatus = st.textContent; window.__ev.push([performance.now(), 'fcstatus', st.textContent]); }
  };
  new MutationObserver(obs).observe(document, { subtree: true, childList: true, characterData: true, attributes: true });
})();`;

function origin(u) { try { return new URL(u).host; } catch { return u.slice(0, 20); } }

async function newRun(browser) {
  const ctx = await browser.newContext({ viewport: { width: 412, height: 823 }, deviceScaleFactor: 1.75, isMobile: true, hasTouch: true,
    userAgent: 'Mozilla/5.0 (Linux; Android 11; moto g power (2022)) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36' });
  await ctx.addInitScript(INIT);
  const page = await ctx.newPage();
  const cdp = await ctx.newCDPSession(page);
  await cdp.send('Network.enable');
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: false });
  if (THROTTLE) {
    await cdp.send('Network.emulateNetworkConditions', { offline: false, latency: 150, downloadThroughput: 204800, uploadThroughput: 96000, connectionType: 'cellular4g' });
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 });
  }
  const reqs = new Map();
  cdp.on('Network.requestWillBeSent', (e) => { if (!e.request.url.startsWith('data:')) reqs.set(e.requestId, { url: e.request.url, ts: e.timestamp, bytes: 0, status: null, seq: reqs.size }); });
  cdp.on('Network.responseReceived', (e) => { const r = reqs.get(e.requestId); if (r) { r.status = e.response.status; r.fromCache = e.response.fromDiskCache || e.response.fromPrefetchCache; } });
  cdp.on('Network.loadingFinished', (e) => { const r = reqs.get(e.requestId); if (r) { r.bytes = e.encodedDataLength; r.end = e.timestamp; } });
  cdp.on('Network.loadingFailed', (e) => { const r = reqs.get(e.requestId); if (r) { r.failed = e.errorText; r.end = e.timestamp; } });
  const consoleMsgs = [];
  page.on('console', (m) => { if (['warning', 'error'].includes(m.type())) consoleMsgs.push(`${m.type()}: ${m.text().slice(0, 200)}`); });
  return { ctx, page, cdp, reqs, consoleMsgs };
}

function summarize(list) {
  const by = {};
  for (const r of list) { const o = origin(r.url); by[o] ??= { n: 0, bytes: 0, failed: 0 }; by[o].n++; by[o].bytes += r.bytes || 0; if (r.failed) by[o].failed++; }
  return by;
}
const snapshot = (reqs) => [...reqs.values()].length;
const since = (reqs, n) => [...reqs.values()].slice(n);

async function waitM(page, key, timeout = 90000) {
  await page.waitForFunction((k) => window.__m && k in window.__m, key, { timeout });
  return page.evaluate((k) => window.__m[k], key);
}
async function rt(page) {
  return page.evaluate(() => performance.getEntriesByType('resource').map((e) => ({ n: e.name, s: Math.round(e.startTime), e: Math.round(e.responseEnd) })));
}
const firstStart = (ents, re) => { const x = ents.filter((e) => re.test(e.n)); return x.length ? Math.min(...x.map((e) => e.s)) : null; };

async function landing(browser, i, extra) {
  const { ctx, page, reqs, consoleMsgs } = await newRun(browser);
  await page.goto(BASE, { waitUntil: 'commit' });
  const out = { run: i };
  out.liveLabel = Math.round(await waitM(page, 'liveLabel'));
  out.circleDraw = Math.round(await waitM(page, 'circleDraw', 30000).catch(() => -1));
  await sleep(3000);
  const ents = await rt(page);
  const m = await page.evaluate(() => window.__m);
  const nav = await page.evaluate(() => { const n = performance.getEntriesByType('navigation')[0]; return { dcl: Math.round(n.domContentLoadedEventEnd), load: Math.round(n.loadEventEnd) }; });
  Object.assign(out, { list: Math.round(m.list), canvas: Math.round(m.canvas), ...nav,
    terrainReq: firstStart(ents, /elevation-tiles-prod/), siteDetailReq: firstStart(ents, /SiteDetail-/), firstNrcs: firstStart(ents, /wcc\.sc\.egov/),
    stationsJsonEnd: Math.max(...ents.filter((e) => /data\/stations\.json/.test(e.n)).map((e) => e.e)),
    nrcsEnd: Math.max(...ents.filter((e) => /wcc\.sc\.egov/.test(e.n)).map((e) => e.e)) });
  out.dataJsonReqs = ['stations', 'hubs', 'meta'].map((f) => [...reqs.values()].filter((r) => r.url.includes(`/data/${f}.json`)).length).join('/');
  out.loadPhase = summarize([...reqs.values()]);
  out.consolePreload = consoleMsgs.filter((x) => /preload/i.test(x));
  out.console = consoleMsgs.slice(0, 5);
  out.fresh = await page.evaluate(() => window.__ev.filter((e) => e[1] === 'fresh').map((e) => [Math.round(e[0]), e[2]]));
  // Refresh after the 60 s cooldown so it really asks NRCS again
  const lastNrcsEnd = out.nrcsEnd;
  const nowP = await page.evaluate(() => performance.now());
  const wait = Math.max(0, lastNrcsEnd + 62000 - nowP);
  await sleep(wait);
  let n0 = snapshot(reqs);
  const r = await page.evaluate(async () => {
    const b = document.querySelector('button.refresh');
    window.__ev = []; const t0 = performance.now(); b.click();
    const t = await new Promise((res) => {
      let saw = false;
      const chk = () => { const s = document.querySelector('.freshness span').textContent; if (s.includes('Getting')) saw = true;
        if (saw && s.includes('Live hourly readings')) { res(performance.now()); return true; } return false; };
      if (chk()) return; const mo = new MutationObserver(() => { if (chk()) mo.disconnect(); });
      mo.observe(document.querySelector('.freshness'), { subtree: true, childList: true, characterData: true });
      setTimeout(() => res(-1), 60000);
    });
    return { ms: t < 0 ? -1 : Math.round(t - t0), label: document.querySelector('.freshness span').textContent };
  });
  await sleep(1500);
  out.refresh1 = { ...r, reqs: summarize(since(reqs, n0)) };
  // second Refresh within 60 s: expect no NRCS
  n0 = snapshot(reqs);
  await page.evaluate(() => document.querySelector('button.refresh').click());
  await sleep(3000);
  out.refresh2 = { reqs: summarize(since(reqs, n0)), label: await page.evaluate(() => document.querySelector('.freshness span').textContent) };
  if (extra) {
    n0 = snapshot(reqs);
    const t0 = Date.now();
    await page.selectOption('select', 'slc');
    await page.waitForFunction(() => /Salt Lake/.test(document.querySelector('p.count')?.textContent || '') && !document.querySelector('.freshness span').textContent.includes('Getting'), null, { timeout: 90000 });
    await sleep(2500);
    out.hubSlc = { ms: Date.now() - t0, count: await page.textContent('p.count'), reqs: summarize(since(reqs, n0)), label: await page.textContent('.freshness span') };
    n0 = snapshot(reqs);
    const t1 = Date.now();
    await page.locator('input[type=range]').fill('8');
    await sleep(1000);
    await page.waitForFunction(() => !document.querySelector('.freshness span').textContent.includes('Getting'), null, { timeout: 90000 });
    await sleep(1500);
    out.slider8 = { ms: Date.now() - t1, count: await page.textContent('p.count'), reqs: summarize(since(reqs, n0)), label: await page.textContent('.freshness span') };
  }
  out.all = summarize([...reqs.values()]);
  await ctx.close();
  return out;
}

async function deeplink(browser, i) {
  const { ctx, page, reqs, consoleMsgs } = await newRun(browser);
  await page.goto(BASE + '?site=490:ID:SNTL', { waitUntil: 'commit' });
  const out = { run: i };
  out.seriesChart = Math.round(await waitM(page, 'seriesChart'));
  out.fcDays = Math.round(await waitM(page, 'fcDays'));
  out.p7 = Math.max(out.seriesChart, out.fcDays);
  out.liveLabel = Math.round(await waitM(page, 'liveLabel').catch(() => -1));
  await page.waitForSelector('.chips button.chip:not([disabled])', { timeout: 90000 });
  const ents = await rt(page);
  for (const [k, re] of [['siteDetailReq', /SiteDetail-/], ['seriesReq', /series\/490_ID/], ['fcDetailReq', /forecast\/490_ID/], ['wasmReq', /snow_engine_bg\.wasm/], ['firstNrcs', /wcc\.sc\.egov/], ['terrainReq', /elevation-tiles-prod/]]) out[k] = firstStart(ents, re);
  out.engineReady = Math.round(await page.evaluate(() => performance.now()));
  out.counts = Object.fromEntries([['SiteDetail', /SiteDetail-/], ['series', /series\/490_ID/], ['fcDetail', /forecast\/490_ID/], ['engineJs', /snow_engine\.js/], ['wasm', /snow_engine_bg\.wasm/], ['openMeteo', /open-meteo\.com/]].map(([k, re]) => [k, [...reqs.values()].filter((r) => re.test(r.url)).length]));
  out.loadPhase = summarize([...reqs.values()]);
  // model toggles: GFS then ICON off
  out.toggles = [];
  for (const name of ['GFS', 'ICON']) {
    const n0 = snapshot(reqs);
    const r = await page.evaluate(async (nm) => {
      const b = [...document.querySelectorAll('.chips button.chip')].find((x) => x.textContent.startsWith(nm));
      const t0 = performance.now(); b.click();
      await new Promise((res) => { const chk = () => b.textContent.includes('off'); if (chk()) return res(); const mo = new MutationObserver(() => { if (chk()) { mo.disconnect(); res(); } }); mo.observe(b, { subtree: true, childList: true, characterData: true }); });
      const tOff = performance.now();
      await new Promise((res) => requestAnimationFrame(() => requestAnimationFrame(res)));
      return { offMs: +(tOff - t0).toFixed(1), paintedMs: +(performance.now() - t0).toFixed(1), chip: b.textContent, pressed: b.getAttribute('aria-pressed') };
    }, name);
    await sleep(2000);
    out.toggles.push({ name, ...r, reqs: since(reqs, n0).length });
  }
  // Refresh with the site open: expect exactly 1 Open-Meteo request
  let n0 = snapshot(reqs);
  const rr = await page.evaluate(async () => {
    window.__ev = []; const t0 = performance.now();
    document.querySelector('button.refresh').click();
    const t = await new Promise((res) => {
      const chk = () => (document.querySelector('section.forecast p[role=status]')?.textContent || '').startsWith('Re-blended');
      if (chk()) return res(performance.now());
      const mo = new MutationObserver(() => { if (chk()) { mo.disconnect(); res(performance.now()); } });
      mo.observe(document.querySelector('section.forecast'), { subtree: true, childList: true, characterData: true });
      setTimeout(() => res(-1), 60000);
    });
    return { ms: t < 0 ? -1 : Math.round(t - t0), status: document.querySelector('section.forecast p[role=status]').textContent };
  });
  await sleep(2000);
  out.refreshSite = { ...rr, reqs: summarize(since(reqs, n0)) };
  n0 = snapshot(reqs);
  await page.evaluate(() => document.querySelector('button.refresh').click());
  await sleep(3000);
  out.refreshSite2 = { reqs: summarize(since(reqs, n0)) };
  // close and reopen the site within the hour: expect no automatic requests
  n0 = snapshot(reqs);
  await page.click('button.close');
  await page.waitForSelector('ol.list');
  await page.locator('ol.list button', { hasText: 'Galena Summit' }).first().click();
  await page.waitForSelector('table.fc-days', { timeout: 60000 });
  await sleep(3000);
  out.reopen = { reqs: summarize(since(reqs, n0)), urls: since(reqs, n0).map((r) => r.url.replace(BASE, '/').slice(0, 80)) };
  out.all = summarize([...reqs.values()]);
  out.console = consoleMsgs.slice(0, 5);
  await ctx.close();
  return out;
}

async function clickOpen(browser, i) {
  const { ctx, page, reqs } = await newRun(browser);
  await page.route(/wcc\.sc\.egov\.usda\.gov/, (r) => r.abort());  // no NRCS calls in this scenario
  await page.goto(BASE, { waitUntil: 'commit' });
  const out = { run: i };
  await waitM(page, 'circleDraw', 60000);
  await page.waitForFunction(() => performance.getEntriesByType('resource').some((e) => /SiteDetail-/.test(e.name) && e.responseEnd > 0), null, { timeout: 60000 });
  await sleep(4000);
  const n0 = snapshot(reqs);
  const t0 = await page.evaluate(() => { const b = [...document.querySelectorAll('ol.list button')].find((x) => x.textContent.includes('Galena Summit')); const t = performance.now(); b.click(); return t; });
  const a = await waitM(page, 'seriesChart'), b = await waitM(page, 'fcDays');
  await sleep(1500);
  Object.assign(out, { seriesMs: Math.round(a - t0), fcDaysMs: Math.round(b - t0), p7: Math.round(Math.max(a, b) - t0), reqs: since(reqs, n0).map((r) => r.url.replace(BASE, '/').slice(0, 60)) });
  await ctx.close();
  return out;
}

(async () => {
  const browser = await chromium.launch({ headless: true, proxy: { server: 'http://127.0.0.1:44031', bypass: 'localhost,127.0.0.1' },
    args: ['--enable-unsafe-swiftshader', '--use-angle=swiftshader', '--ignore-gpu-blocklist'] });
  const results = [];
  for (let i = 1; i <= RUNS; i++) {
    const r = scenario === 'click' ? await clickOpen(browser, i) : scenario === 'landing' ? await landing(browser, i, i === RUNS && flag !== 'noextra' && process.env.EXTRA === '1') : await deeplink(browser, i);
    console.log(JSON.stringify(r));
    results.push(r);
  }
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });

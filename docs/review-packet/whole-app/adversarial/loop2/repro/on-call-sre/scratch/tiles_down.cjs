// F35/T16: OpenFreeMap down at 2am. Does the list still work, and does the map say anything?
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const WEB = process.argv[2];
const st = (i) => ({ t: `${490 + i}:ID:SNTL`, name: `Site ${i}`, st: 'ID', elev: 7000, lat: 43.8 + i * 0.05, lon: -115.5,
  depth: 40 + i, dDepth3: 1, dDepth7: 2, swe: 10, dSwe7: 1, pctMed: 100, tmax3: 30, tmin3: 10, asof: '2026-12-18', stale: false });
const stations = Array.from({ length: 5 }, (_, i) => st(i));
const hubs = [{ id: 'boise', name: 'Boise', lat: 43.6, lon: -116.2, drive: Object.fromEntries(stations.map((s) => [s.t, 2])) }];
const meta = { built: '2026-12-18T21:17+00:00', wy: 2027, stations: 5, reporting: 5 };
(async () => {
  const srv = spawn('npx', ['vite', 'preview', '--port', '4319', '--strictPort'], { cwd: WEB, stdio: 'ignore' });
  await new Promise((r) => setTimeout(r, 3000));
  const browser = await chromium.launch({ args: ['--use-gl=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const page = await browser.newPage();
  const logs = [];
  page.on('console', (m) => logs.push(`${m.type()}: ${m.text()}`.slice(0, 160)));
  let tileHits = 0;
  await page.route('**/data/stations.json', (r) => r.fulfill({ json: stations }));
  await page.route('**/data/hubs.json', (r) => r.fulfill({ json: hubs }));
  await page.route('**/data/meta.json', (r) => r.fulfill({ json: meta }));
  await page.route('**/data/forecast.json', (r) => r.fulfill({ status: 404, body: '' }));
  await page.route('**/awdbRestApi/**', (r) => r.fulfill({ status: 503, body: '' }));
  await page.route(/openfreemap\.org|elevation-tiles-prod/, (r) => { tileHits++; r.fulfill({ status: 503, body: 'down' }); });
  await page.goto('http://localhost:4319/?from=boise&hours=4');
  await page.waitForTimeout(6000);
  const rows = await page.locator('li, tr').filter({ hasText: 'Site' }).count();
  const mapText = await page.locator('.map, [class*=map]').first().innerText().catch(() => '(no map element)');
  const canvas = await page.locator('canvas').count();
  const body = (await page.locator('body').innerText()).replace(/\s+/g, ' ');
  console.log(JSON.stringify({ tileHits, rowsWithSiteName: rows, canvas, mapText: mapText.slice(0, 200),
    mentionsMap: /map (is|isn't|unavailable|couldn)|basemap|tiles/i.test(body), bodyStart: body.slice(0, 400) }, null, 1));
  console.log(logs.filter((l) => /error|warn/i.test(l)).slice(0, 6).join('\n'));
  await page.screenshot({ path: process.argv[3] });
  await browser.close();
  srv.kill();
})().catch((e) => { console.error(e); process.exit(1); });

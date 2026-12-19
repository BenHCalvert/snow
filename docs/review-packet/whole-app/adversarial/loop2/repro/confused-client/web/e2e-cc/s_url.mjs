// Wrong, partial, duplicate and odd URL params; back/forward.
import { launch, makeNet, newPage, BASE } from "./harness.mjs";
const b = await launch();
const T = Date.parse("2026-12-18T08:00:00Z");
const cases = [
  "", "?from=nowhere&hours=abc&metric=bogus&site=x", "?from=Boise", "?from=&hours=&metric=&site=",
  "?from=ketchum&from=boise", "?hours=8&hours=1", "?hours=0", "?hours=-3", "?hours=99", "?hours=1e1", "?hours=0x3", "?hours=2.25",
  "?hours=Infinity", "?hours=%20", "?metric=__proto__", "?metric=hasOwnProperty", "?metric=FCST3", "?from=__proto__",
  "?from=boise&hours=4&site=490%3AID%3ASNTL", "?from=boise&hours=4&site=490:id:sntl", "?from=boise&hours=1&site=490:ID:SNTL",
  "?from=boise&hours=4&site=999:ID:SNTL", "?from=slc&hours=4&metric=fcst3", "?site=490:ID:SNTL&site=978:ID:SNTL&from=boise",
  "?from=boise&hours=4&utm_source=x#map",
];
const rows = [];
for (const q of cases) {
  const net = makeNet();
  const page = await newPage(b, net, { clock: T });
  await page.goto(BASE + q);
  await page.waitForSelector(".freshness", { timeout: 10000 }).catch(() => {});
  await page.waitForTimeout(1500);
  const u = new URL(page.url());
  const detail = await page.locator(".detail h2").innerText({ timeout: 300 }).catch(() => null);
  const count = await page.locator(".count").innerText({ timeout: 300 }).catch(() => null);
  const fc = await page.locator(".forecast p.small").first().innerText({ timeout: 300 }).catch(() => null);
  const body = await page.locator("body").innerText();
  rows.push({ q, url: u.search + u.hash, hub: await page.locator("select").inputValue().catch(() => null),
    slider: await page.locator("input[type=range]").inputValue().catch(() => null), detail, count: count?.slice(0, 70), fc: fc?.slice(0, 90),
    bad: /NaN|undefined|Infinity/.test(body), errors: page.errors.length });
  await page.context().close();
}
// back/forward: open a site, change hub, then history back and forward
{
  const net = makeNet();
  const page = await newPage(b, net, { clock: T });
  await page.goto("about:blank");
  await page.goto(BASE + "?from=boise&hours=4");
  await page.waitForSelector(".list li");
  await page.locator(".list li button", { hasText: "Galena" }).click();
  await page.waitForTimeout(800);
  const opened = page.url();
  await page.goBack();
  await page.waitForTimeout(500);
  const afterBack = page.url();
  await page.goForward();
  await page.waitForTimeout(1500);
  rows.push({ q: "back/forward", opened, afterBack, afterForward: page.url(), detail: await page.locator(".detail h2").innerText({ timeout: 300 }).catch(() => null) });
  await page.context().close();
}
console.log(JSON.stringify(rows, null, 1));
await b.close();

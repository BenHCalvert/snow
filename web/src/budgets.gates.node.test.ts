// Review-packet size budgets (docs/review-packet/whole-app/packet/gates.md): P2, P3, P8. They measure the bundle, so
// they run only when `npm run build` output exists (CI builds it after `npm test`; run this file again after a build
// to enforce P2/P3). The WASM size gates (P8 raw size, C46) belong with the engine build and are not here.
// Excluded from tsc like the other *.node.test.ts files because it uses Node APIs.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { describe, expect, it } from "vitest";

const KB = 1024;
const gz = (b: Buffer) => gzipSync(b, { level: 9 }).length;
const dist = new URL("../dist/", import.meta.url);

describe.skipIf(!existsSync(new URL("index.html", dist)))("Initial bundle (P2, P3, P8)", () => {
  const html = existsSync(new URL("index.html", dist)) ? readFileSync(new URL("index.html", dist), "utf8") : "";
  const entry = [...html.matchAll(/(?:src|href)="\.\/(assets\/[^"]+\.(?:js|css))"/g)].map((m) => m[1]);
  const read = (p: string) => readFileSync(new URL(p, dist));

  // G-W28  P2: "JS <= 350 KB gzip" on the critical path.
  it("P2: critical-path JS is at most 350 KB gzipped", () => {
    const js = entry.filter((p) => p.endsWith(".js")).reduce((n, p) => n + gz(read(p)), 0);
    expect(js).toBeGreaterThan(0);
    expect(Math.round(js / KB)).toBeLessThanOrEqual(350);
  });

  // G-W29  P3: "Recharts and the forecast panel are not on the critical path (lazy) or fit inside P2".
  it("P3: Recharts is lazy-loaded, or the critical path still fits P2", () => {
    const js = entry.filter((p) => p.endsWith(".js"));
    const hasRecharts = js.some((p) => read(p).includes("recharts-wrapper"));
    const size = js.reduce((n, p) => n + gz(read(p)), 0);
    expect(!hasRecharts || size <= 350 * KB).toBe(true);
  });

  // G-W30  P8: the WASM is never fetched on initial load (no preload, no static reference in the entry HTML).
  it("P8: index.html does not preload the engine", () => {
    expect(html).not.toContain("snow_engine");
    expect(readdirSync(new URL("assets/", dist)).filter((f) => f.endsWith(".wasm"))).toEqual([]);
  });
});

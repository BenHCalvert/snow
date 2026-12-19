// Review-packet size budgets (docs/review-packet/whole-app/packet/gates.md): P2, P3, P8. They measure the bundle, so
// they run only when `npm run build` output exists. CI runs this file again after its build with REQUIRE_BUILD=1
// (.github/workflows/deploy.yml, "Front-end size budgets"), which makes a missing build fail instead of skip (M-8).
// Locally, run `npm run build` first, or a stale dist/ is measured. The WASM size gates (P8 raw size, C46) belong with
// the engine build and are not here.
// Excluded from tsc like the other *.node.test.ts files because it uses Node APIs.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { describe, expect, it } from "vitest";

const KB = 1024;
const gz = (b: Buffer) => gzipSync(b, { level: 9 }).length;
const dist = new URL("../dist/", import.meta.url);

const required = process.env.REQUIRE_BUILD === "1";

describe("The size budgets run when CI requires them (M-8)", () => {
  it.runIf(required)("web/dist has a build to measure", () => {
    expect(existsSync(new URL("index.html", dist)), "REQUIRE_BUILD=1 but there is no web/dist/index.html").toBe(true);
  });
});

describe.skipIf(!required && !existsSync(new URL("index.html", dist)))("Initial bundle (P2, P3, P8)", () => {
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

// Upstream good citizen (docs/review-packet/whole-app/adversarial/upstream-good-citizen.md): the NRCS requests the
// page's live fetch sends, and how many run at once (P5, P17). Stubs global fetch; no real service is called.
import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchLive } from "./live";

const triplets = (n: number) => Array.from({ length: n }, (_, i) => `${1000 + i}:ID:SNTL`);

function countingFetch(status = 200) {
  const urls: string[] = [];
  let inflight = 0;
  let maxInflight = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    urls.push(url);
    inflight++;
    maxInflight = Math.max(maxInflight, inflight);
    await new Promise((r) => setTimeout(r, 5));
    inflight--;
    const ids = new URL(url).searchParams.get("stationTriplets")!.split(",");
    return new Response(JSON.stringify(ids.map((t) => ({ stationTriplet: t, data: [] }))), { status });
  }));
  return { urls, max: () => maxInflight };
}

afterEach(() => vi.unstubAllGlobals());

describe("fetchLive fan-out (P5, P17)", () => {
  it.each([
    [45, 2], // Boise 4 h (default view)
    [105, 3], // Salt Lake City 4 h
    [345, 9], // Salt Lake City 8 h, the largest hub table
  ])("%i stations -> %i requests, at most 4 at once", async (n, want) => {
    const c = countingFetch();
    await fetchLive(triplets(n));
    expect(c.urls.length).toBe(want);
    expect(c.max()).toBeLessThanOrEqual(4);
  });

  it("does not retry by itself when NRCS fails (no retry storm)", async () => {
    const c = countingFetch(503);
    const r = await fetchLive(triplets(345));
    expect(c.urls.length).toBe(9);
    expect(r.failed.length).toBe(345);
  });
});

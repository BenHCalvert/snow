// Confused client, loop 2 (review repro, not product code): a request whose signal was aborted before the call
// still goes out. ForecastPanel's refresh awaits loadEngine() before calling fetchOpenMeteo, so a panel closed
// while the engine loads still sends its Open-Meteo request (CC2-5).
import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchOpenMeteo } from "./forecast";
import { getJson } from "./data";

afterEach(() => vi.unstubAllGlobals());

describe("an already-aborted signal", () => {
  it("fetchOpenMeteo does not send the request", async () => {
    const fetch = vi.fn(async (_u: string, init?: RequestInit) => {
      if (init?.signal?.aborted) throw new DOMException("aborted", "AbortError");
      return new Response("{}", { status: 200 });
    });
    vi.stubGlobal("fetch", fetch);
    const ctl = new AbortController();
    ctl.abort();
    const r = await fetchOpenMeteo("https://api.open-meteo.com/v1/forecast?x=1", 20_000, ctl.signal).then(() => "resolved", () => "rejected");
    // Expected: rejected without a live request. Actual at 0e1bc12: the request is sent unaborted and resolves.
    expect({ r, sentUnaborted: fetch.mock.calls.some(([, i]) => !i?.signal?.aborted) }).toEqual({ r: "rejected", sentUnaborted: false });
  });

  it("getJson does not send the request either", async () => {
    const fetch = vi.fn(async (_u: string, init?: RequestInit) => {
      if (init?.signal?.aborted) throw new DOMException("aborted", "AbortError");
      return new Response("{}", { status: 200 });
    });
    vi.stubGlobal("fetch", fetch);
    const ctl = new AbortController();
    ctl.abort();
    const r = await getJson("./data/x.json", ctl.signal).then(() => "resolved", () => "rejected");
    expect({ r, sentUnaborted: fetch.mock.calls.some(([, i]) => !i?.signal?.aborted) }).toEqual({ r: "rejected", sentUnaborted: false });
  });
});

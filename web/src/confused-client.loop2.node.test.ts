// Confused client, loop 2 (CC2-5): a request whose signal was aborted before the call is never sent. ForecastPanel's
// refresh awaits loadEngine() before calling fetchOpenMeteo, so a panel closed while the engine loads must not send
// its Open-Meteo request.
import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchOpenMeteo } from "./forecast";
import { getJson } from "./data";

afterEach(() => vi.unstubAllGlobals());

describe("an already-aborted signal", () => {
  it("fetchOpenMeteo rejects without sending the request", async () => {
    const fetch = vi.fn(async (_u: string, init?: RequestInit) => {
      if (init?.signal?.aborted) throw new DOMException("aborted", "AbortError");
      return new Response("{}", { status: 200 });
    });
    vi.stubGlobal("fetch", fetch);
    const ctl = new AbortController();
    ctl.abort();
    const r = await fetchOpenMeteo("https://api.open-meteo.com/v1/forecast?x=1", 20_000, ctl.signal).then(() => "resolved", () => "rejected");
    expect(r).toBe("rejected");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("getJson rejects without sending the request either", async () => {
    const fetch = vi.fn(async (_u: string, init?: RequestInit) => {
      if (init?.signal?.aborted) throw new DOMException("aborted", "AbortError");
      return new Response("{}", { status: 200 });
    });
    vi.stubGlobal("fetch", fetch);
    const ctl = new AbortController();
    ctl.abort();
    const r = await getJson("./data/x.json", ctl.signal).then(() => "resolved", () => "rejected");
    expect(r).toBe("rejected");
    expect(fetch).not.toHaveBeenCalled();
  });
});

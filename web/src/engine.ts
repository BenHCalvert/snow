// Loads the Rust forecast engine (engine/, compiled to WebAssembly) on demand.
// The build puts the wasm-bindgen output in public/engine/; it is fetched only when the forecast panel needs it.
// If it can't load (old browser, missing build), callers fall back to the precomputed forecast JSON.
import type { Blend, Context, Hourly, Params } from "./forecast";

export type Engine = {
  version: string;
  /** Raw Open-Meteo response text -> the engine's hourly input. */
  fromOpenMeteo(raw: string, offsetSeconds: number): Hourly;
  blend(hourly: Hourly, params: Params, ctx: Context, nowMs: number, disabled: string[]): Blend;
};

/** The wasm-bindgen module's exports (`--target web`). */
export type WasmModule = {
  default: (init?: { module_or_path: string | URL }) => Promise<unknown>;
  version(): string;
  fromOpenMeteo(raw: string, offsetSeconds: number): string;
  blend(hourly: string, params: string, ctx: string, nowMs: number, disabled: string): string;
};

/** Wrap the string-in, string-out WASM API with typed JSON. */
export function wrap(mod: Omit<WasmModule, "default">): Engine {
  return {
    version: mod.version(),
    fromOpenMeteo: (raw, offset) => JSON.parse(mod.fromOpenMeteo(raw, offset)) as Hourly,
    blend: (h, p, c, now, disabled) =>
      JSON.parse(mod.blend(JSON.stringify(h), JSON.stringify(p), JSON.stringify(c), now, disabled.join(","))) as Blend,
  };
}

let loading: Promise<Engine | null> | null = null;

/** Load once; resolves to null (never rejects) if the engine isn't available. */
export function loadEngine(): Promise<Engine | null> {
  loading ??= (async () => {
    try {
      const base = new URL("./engine/", document.baseURI);
      const mod = (await import(/* @vite-ignore */ new URL("snow_engine.js", base).href)) as WasmModule;
      await mod.default({ module_or_path: new URL("snow_engine_bg.wasm", base) });
      return wrap(mod);
    } catch (e) {
      console.warn("Forecast engine unavailable; using the published forecast.", e);
      return null;
    }
  })();
  return loading;
}

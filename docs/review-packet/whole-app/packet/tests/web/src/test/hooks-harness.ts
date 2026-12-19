// A tiny stand-in for React's hook runtime, so review gates can run whole components (state, effects, async
// fetches) in Node without a DOM library. Tests replace React's hooks with these via
//   vi.mock("react", async (orig) => ({ ...(await orig<typeof import("react")>()), ...(await import("./test/hooks-harness")).hooks }))
// and then drive the component through `mount(...)`. Child components are not rendered (their elements stay in the
// tree with their props), so tests can mock heavy children and inspect what they were given.
import type { ReactElement, ReactNode } from "react";
import { vi } from "vitest";

type Deps = readonly unknown[] | undefined;
type Cleanup = void | (() => void);
type Slot = {
  value?: unknown;
  deps?: Deps;
  setter?: (u: unknown) => void;
  run?: () => Cleanup;
  cleanup?: Cleanup;
};

type Mounted<P> = {
  props: P;
  slots: Slot[];
  i: number;
  out: ReactNode;
  dirty: boolean;
  effects: Slot[];
  component: (p: P) => ReactNode;
};

// Kept on globalThis so every copy of this module (vi.resetModules re-imports) shares the current component.
const g = globalThis as unknown as { __hooksHarness?: Mounted<unknown> | null };

const changed = (a: Deps, b: Deps) =>
  a === undefined || b === undefined || a.length !== b.length || a.some((x, i) => !Object.is(x, b[i]));

function cur(): Mounted<unknown> {
  const m = g.__hooksHarness;
  if (!m) throw new Error("hook called outside a harness render");
  return m;
}

function slot(m: Mounted<unknown>): [Slot, boolean] {
  const i = m.i++;
  const fresh = m.slots[i] === undefined;
  if (fresh) m.slots[i] = {};
  return [m.slots[i], fresh];
}

export const hooks = {
  useState<T>(init: T | (() => T)): [T, (u: T | ((p: T) => T)) => void] {
    const m = cur();
    const [s, fresh] = slot(m);
    if (fresh) {
      s.value = typeof init === "function" ? (init as () => T)() : init;
      s.setter = (u: unknown) => {
        const next = typeof u === "function" ? (u as (p: unknown) => unknown)(s.value) : u;
        if (!Object.is(next, s.value)) {
          s.value = next;
          m.dirty = true;
        }
      };
    }
    return [s.value as T, s.setter as (u: T | ((p: T) => T)) => void];
  },
  useRef<T>(init: T): { current: T } {
    const [s, fresh] = slot(cur());
    if (fresh) s.value = { current: init };
    return s.value as { current: T };
  },
  useMemo<T>(fn: () => T, deps: Deps): T {
    const [s, fresh] = slot(cur());
    if (fresh || changed(s.deps, deps)) {
      s.value = fn();
      s.deps = deps;
    }
    return s.value as T;
  },
  useCallback<T>(fn: T, deps: Deps): T {
    return hooks.useMemo(() => fn, deps);
  },
  useEffect(fn: () => Cleanup, deps?: Deps): void {
    const m = cur();
    const [s, fresh] = slot(m);
    if (fresh || changed(s.deps, deps)) {
      s.deps = deps;
      s.run = fn;
      m.effects.push(s);
    }
  },
};

export type Harness = {
  /** The latest rendered tree. */
  readonly tree: ReactNode;
  /** All text in the tree (host elements and strings; child components are not rendered). */
  text(): string;
  /** Re-render until state stops changing. */
  flush(): void;
  /** Let timers and promises run for `ms` (fake timers), re-rendering as state changes. */
  settle(ms?: number): Promise<void>;
  setProps(p: Record<string, unknown>): void;
};

export function mount<P>(component: (p: P) => ReactNode, props: P): Harness {
  const m: Mounted<P> = { props, slots: [], i: 0, out: null, dirty: true, effects: [], component };
  const render = () => {
    g.__hooksHarness = m as Mounted<unknown>;
    m.i = 0;
    m.dirty = false;
    m.effects = [];
    try {
      m.out = m.component(m.props);
    } finally {
      g.__hooksHarness = null;
    }
    for (const s of m.effects) {
      if (typeof s.cleanup === "function") s.cleanup();
      s.cleanup = s.run?.();
    }
  };
  const flush = () => {
    for (let n = 0; m.dirty; n++) {
      if (n > 100) throw new Error("component keeps re-rendering");
      render();
    }
  };
  flush();
  return {
    get tree() {
      return m.out;
    },
    text: () => text(m.out),
    flush,
    async settle(ms = 0) {
      flush();
      // Small steps, re-rendering between them, so timers set by effects of a re-render (debounces) still fire.
      for (let left = ms; left > 0; left -= 50) {
        await vi.advanceTimersByTimeAsync(Math.min(50, left));
        flush();
      }
      for (let k = 0; k < 25; k++) {
        await vi.advanceTimersByTimeAsync(0);
        flush();
      }
    },
    setProps(p) {
      m.props = { ...m.props, ...p } as P;
      m.dirty = true;
      flush();
    },
  };
}

type El = ReactElement<Record<string, unknown> & { children?: ReactNode }>;

const isEl = (n: unknown): n is El => typeof n === "object" && n != null && "props" in n && "type" in n;

export function text(node: ReactNode): string {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(text).join("");
  if (isEl(node)) return typeof node.type === "string" || typeof node.type === "symbol" ? text(node.props.children) : "";
  return "";
}

/** Every element in the tree (including unrendered child-component elements) matching `pred`. */
export function findAll(node: ReactNode, pred: (e: El) => boolean): El[] {
  const out: El[] = [];
  const walk = (n: ReactNode) => {
    if (Array.isArray(n)) n.forEach(walk);
    else if (isEl(n)) {
      if (pred(n)) out.push(n);
      walk(n.props.children);
    }
  };
  walk(node);
  return out;
}

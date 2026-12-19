// Perf review only: the production config with one chunk per npm package, to measure what each dependency
// costs in the initial bundle. Run from web/: npx vite build --config bench/split.vite.config.ts --outDir <dir>
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  root: new URL("..", import.meta.url).pathname,
  plugins: [react()],
  base: "./",
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          const m = id.match(/node_modules\/((?:@[^/]+\/)?[^/]+)/);
          return m ? `pkg-${m[1].replace("/", "_")}` : undefined;
        },
      },
    },
  },
});

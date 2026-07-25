import react from "@vitejs/plugin-react";
// `vitest/config` re-exports vite's defineConfig with the `test` key typed (Phase 3, S0).
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  server: { port: 5173 },
  build: {
    // Hidden source maps (Phase 2, 2K): generated for Sentry upload, NOT referenced from
    // the served bundles. Deploy MUST exclude *.map from the public web root (the frontend
    // Dockerfile drops them); CI can upload them to Sentry before that.
    sourcemap: "hidden",
  },
  test: {
    environment: "jsdom",
    // `globals: false` on purpose: `globals: true` would require adding "vitest/globals" to
    // tsconfig's `types`, which narrows the implicit @types set and can break `tsc -b`.
    // Tests import { describe, it, expect } from "vitest" explicitly instead.
    globals: false,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
    include: ["src/**/*.test.{ts,tsx}"],
  },
});

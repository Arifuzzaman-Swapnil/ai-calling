import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: { port: 5173 },
  build: {
    // Hidden source maps (Phase 2, 2K): generated for Sentry upload, NOT referenced from
    // the served bundles. Deploy MUST exclude *.map from the public web root (the frontend
    // Dockerfile drops them); CI can upload them to Sentry before that.
    sourcemap: "hidden",
  },
});

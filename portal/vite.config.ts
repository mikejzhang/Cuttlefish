/// <reference types="vitest/config" />
// The portal: a single-page app served by the API from dist/ (ADR-0009).
//
// In development, `pnpm dev` serves it on CUTTLEFISH_PORTAL_DEV_PORT and passes API
// calls to the API on CUTTLEFISH_API_PORT, so the session cookie works as in production.
// Both come from the environment, so worktrees can run side by side.
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const apiPort = process.env.CUTTLEFISH_API_PORT ?? "8000";
const api = `http://127.0.0.1:${apiPort}`;

export default defineConfig({
  plugins: [react()],
  server: {
    port: Number(process.env.CUTTLEFISH_PORTAL_DEV_PORT ?? "5173"),
    strictPort: true,
    proxy: { "/api": api, "/auth": api, "/button.js": api },
  },
  build: { outDir: "dist", emptyOutDir: true },
  test: {
    environment: "jsdom",
    setupFiles: ["src/test/setup.ts"],
    restoreMocks: true,
  },
});

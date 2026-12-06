// The "Report a bug" button (target app contract, section 4.1): one self-contained
// script, built after the portal into the same dist/ folder as dist/button.js.
import { defineConfig } from "vite";

export default defineConfig({
  build: {
    outDir: "dist",
    emptyOutDir: false,
    lib: {
      entry: "src/button/main.ts",
      name: "CuttlefishButton",
      formats: ["iife"],
      fileName: () => "button.js",
    },
  },
});

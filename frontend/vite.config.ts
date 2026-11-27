import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const apiOrigin = process.env.CORNMARK_API_ORIGIN ?? "http://localhost:8000";

export default defineConfig(({ command }) => ({
  // Production builds emit assets under /static/ so Django/WhiteNoise can
  // serve them same-origin (ADR 0013); the dev server keeps "/".
  base: command === "build" ? "/static/" : "/",
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      "/api": { target: apiOrigin, changeOrigin: false },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
    // Playwright specs live in e2e/ and run via `pnpm test:e2e`.
    exclude: ["e2e/**", "node_modules/**"],
  },
}));

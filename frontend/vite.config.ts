import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: { chunkSizeWarningLimit: 1500 }, // maplibre-gl alone is ~1 MB
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
});

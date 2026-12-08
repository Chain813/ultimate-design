import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const apiTarget = process.env.UD_API_TARGET || "http://127.0.0.1:8765";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "./",
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": {
        target: apiTarget,
        changeOrigin: true,
      },
      "/static": {
        target: apiTarget,
        changeOrigin: true,
      },
      "/output": {
        target: apiTarget,
        changeOrigin: true,
      },
      "/assets": {
        target: apiTarget,
        changeOrigin: true,
      },
      "/streetview": {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    chunkSizeWarningLimit: 1600,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("node_modules/echarts") || id.includes("node_modules/zrender")) {
            return "vendor-echarts";
          }
          if (id.includes("node_modules/maplibre-gl")) {
            return "vendor-maplibre";
          }
          if (id.includes("node_modules/@deck.gl") || id.includes("node_modules/@luma.gl") || id.includes("node_modules/@loaders.gl")) {
            return "vendor-deckgl";
          }
          if (id.includes("node_modules/react") || id.includes("node_modules/zustand") || id.includes("node_modules/lucide-react")) {
            return "vendor-react";
          }
        },
      },
    },
  },
});

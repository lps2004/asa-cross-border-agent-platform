import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  test: {
    exclude: ["e2e/**", "node_modules/**", "dist/**"],
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          const path = id.replace(/\\/g, "/");
          if (!path.includes("/node_modules/")) return undefined;
          if (path.includes("/node_modules/@tanstack/")) return "query-vendor";
          if (path.includes("/node_modules/@ant-design/")) return "antd-vendor";
          if (
            path.includes("/node_modules/react/")
            || path.includes("/node_modules/react-dom/")
            || path.includes("/node_modules/react-router")
            || path.includes("/node_modules/@remix-run/")
            || path.includes("/node_modules/scheduler/")
          ) return "react-vendor";
          return undefined;
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8030",
        changeOrigin: true,
      },
      "/ready": {
        target: "http://127.0.0.1:8030",
        changeOrigin: true,
      },
      "/health": {
        target: "http://127.0.0.1:8030",
        changeOrigin: true,
      },
    },
  },
});
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the backend runs on :8000; proxying keeps cookies same-origin.
export default defineConfig({
  plugins: [react()],
  // A local single-user app served from disk: one bundle is fine.
  build: { chunkSizeWarningLimit: 1000 },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", changeOrigin: false },
      // The API of a building: /b/<slug>/api/…
      "^/b/[^/]+/api/": { target: "http://127.0.0.1:8000", changeOrigin: false },
    },
  },
});

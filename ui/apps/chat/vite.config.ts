import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = process.env.HARGENT_API ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { "/api": api, "/auth": api, "/setup": api },
  },
  build: {
    // Served by the Hargent FastAPI app (single container).
    outDir: "../../../src/hargent/static",
    emptyOutDir: true,
  },
});

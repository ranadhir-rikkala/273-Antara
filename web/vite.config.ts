import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = process.env.ANTARA_API ?? "http://localhost:8010";
const proxied = ["/agent", "/documents", "/me", "/desk", "/approvals", "/incidents", "/boundary", "/traces", "/auth", "/ops", "/a2ui", "/healthz", "/ui"];

// The built app is served by the FastAPI service from api/static/app (see api/app.py).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(import.meta.dirname, "./src") } },
  build: { outDir: "../api/static/app", emptyOutDir: true, chunkSizeWarningLimit: 1500 },
  server: { port: 5173, proxy: Object.fromEntries(proxied.map((prefix) => [prefix, api])) },
});

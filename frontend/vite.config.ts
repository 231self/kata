import { defineConfig } from "vite";

const backend = process.env.SDLC_API_TARGET ?? "http://127.0.0.1:8000";
const proxy = { "/api": backend, "/docs": backend, "/openapi.json": backend };

export default defineConfig({
  server: { proxy },
  preview: { proxy },
});

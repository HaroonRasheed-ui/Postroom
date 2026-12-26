import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const BACKEND = process.env.VITE_BACKEND_URL || "http://127.0.0.1:8000";
const sslDir = path.join(os.homedir(), ".postroom_dev_ssl");
const keyPath = path.join(sslDir, "key.pem");
const certPath = path.join(sslDir, "cert.pem");
const httpsConfig =
  fs.existsSync(keyPath) && fs.existsSync(certPath)
    ? { key: fs.readFileSync(keyPath), cert: fs.readFileSync(certPath) }
    : undefined;

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    https: httpsConfig,
    proxy: {
      "/api": { target: BACKEND, changeOrigin: false, xfwd: true },
      "/media": { target: BACKEND, changeOrigin: false, xfwd: true },
      "/auth": { target: BACKEND, changeOrigin: false, xfwd: true },
      "/health": { target: BACKEND, changeOrigin: false, xfwd: true },
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});

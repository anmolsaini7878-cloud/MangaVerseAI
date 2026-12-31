import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// The browser talks to ONE origin (this Vite server). `/api` is proxied to the
// FastAPI backend, which always listens on 127.0.0.1 only. This is what lets a
// phone on the same Wi-Fi use the app in LAN mode without ever exposing the
// backend, and it keeps CORS strict. `xfwd` appends the real client address to
// X-Forwarded-For so the backend can tell this computer from other devices.
const backendPort = Number(process.env.MANGAVERSE_BACKEND_PORT || 8000);
const apiProxy = {
  "/api": {
    target: `http://127.0.0.1:${backendPort}`,
    changeOrigin: false,
    xfwd: true,
  },
};

// The page may talk to this app only: even a script that got into it could not
// send anything elsewhere. Development needs Vite's inline start script.
const headers = (dev: boolean) => ({
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "SAMEORIGIN",
  "Referrer-Policy": "same-origin",
  "Content-Security-Policy": [
    "default-src 'self'",
    `script-src 'self' 'wasm-unsafe-eval'${dev ? " 'unsafe-inline'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "media-src 'self' data: blob:",
    "font-src 'self' data:",
    "worker-src 'self' blob:",
    `connect-src 'self' data: blob:${dev ? " ws://localhost:* ws://127.0.0.1:*" : ""}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'self'",
  ].join("; "),
});

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { host: "127.0.0.1", proxy: apiProxy, headers: headers(true) },
  // LAN mode serves this production build (`vite preview`), never the dev
  // server. No source maps are emitted, so the bundle does not ship sources.
  build: { sourcemap: false },
  preview: { proxy: apiProxy, headers: headers(false) },
});

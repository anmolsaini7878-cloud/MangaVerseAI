import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { Router } from "./router";
import LanGate from "./components/LanGate";
import "./index.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <LanGate>
      <Router>
        <App />
      </Router>
    </LanGate>
  </React.StrictMode>
);

// PWA: app-shell-only service worker (never caches /api data). Production
// builds only, so development always loads fresh modules.
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  });
}

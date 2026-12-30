import React from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter";
import "@fontsource-variable/plus-jakarta-sans";
import "./index.css";
import App from "./App";
import { initMotionPrefs } from "./motion/motionPrefs";
import { installInteractions } from "./motion/interactions";
import { startArabicInterface } from "./i18n/arabic";

// Global motion setup runs once, before the first render (not inside StrictMode effects).
initMotionPrefs();
installInteractions();

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);

// Arabic interface (right to left) when the person chose it in the sidebar or on the sign-in page.
startArabicInterface();

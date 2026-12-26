import React, { useEffect, useState } from "react";
import { MOTION_LABEL, cycleMotionMode, getMotionMode, onMotionChange } from "../motion/motionPrefs";

const NEXT_HINT = { full: "Switch to reduced motion", reduced: "Turn motion off", off: "Turn full motion on" };

/** Cycles Full -> Reduced -> Off. `variant="dark"` for dark surfaces (sidebar, auth panel). */
export default function MotionToggle({ collapsed = false, variant = "dark", className = "" }) {
  const [mode, setMode] = useState(getMotionMode);
  useEffect(() => onMotionChange(setMode), []);

  const tone =
    variant === "dark"
      ? "text-side-ink hover:text-accent-on-dark"
      : "text-ink hover:text-brand-text";

  return (
    <button
      type="button"
      onClick={cycleMotionMode}
      title={NEXT_HINT[mode]}
      aria-label={`${MOTION_LABEL[mode]}. ${NEXT_HINT[mode]}`}
      data-motion-toggle={mode}
      className={`bg-transparent py-1 px-0 text-left inline-flex items-center gap-2 text-[0.8125rem] font-semibold transition-colors ${tone} ${className}`}
    >
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
        <circle cx="5" cy="12" r="2" />
        <circle cx="19" cy="6" r="2" />
        <circle cx="19" cy="18" r="2" />
        <path d="M7 11l10-4M7 13l10 4" opacity={mode === "off" ? 0.35 : 1} />
        {mode === "off" && <path d="M3 3l18 18" />}
      </svg>
      {!collapsed && <span>{MOTION_LABEL[mode]}</span>}
    </button>
  );
}

/**
 * Motion preference: permanently "full" across the application.
 */

const listeners = new Set();

export function getStoredMotion() {
  return "full";
}

export function getMotionMode() {
  return "full";
}

export function setMotionMode() {
  document.documentElement.setAttribute("data-motion", "full");
}

export function cycleMotionMode() {
  document.documentElement.setAttribute("data-motion", "full");
  return "full";
}

export function onMotionChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function initMotionPrefs() {
  document.documentElement.setAttribute("data-motion", "full");
  return "full";
}

export const MOTION_LABEL = { full: "Full", reduced: "Full", off: "Full" };

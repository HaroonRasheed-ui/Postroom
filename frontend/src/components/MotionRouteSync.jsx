import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { setRouteIntensity } from "../motion/neuralEngine";

/**
 * Tells the global motion engine which page is showing. The background is never
 * re-created: it blends to the page's intensity and emits a navigation pulse.
 *
 *   auth pages        1.00  rich neural atmosphere
 *   dashboard         0.85  particles + network
 *   history/accounts  0.75
 *   admin/settings    0.55  restrained
 *   create            0.50  calm ambient motion while working
 */
const INTENSITY = [
  [/^\/(login|register|forgot-password|reset-password)/, 1],
  [/^\/dashboard/, 0.85],
  [/^\/(history|accounts)/, 0.75],
  [/^\/(admin|integrations|profile)/, 0.55],
  [/^\/create/, 0.5],
];

export default function MotionRouteSync() {
  const { pathname } = useLocation();
  useEffect(() => {
    const match = INTENSITY.find(([re]) => re.test(pathname));
    setRouteIntensity(match ? match[1] : 0.75);
  }, [pathname]);
  return null;
}

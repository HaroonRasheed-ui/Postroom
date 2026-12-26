import React, { useEffect, useRef } from "react";
import { mountMotionEngine, unmountMotionEngine } from "../motion/neuralEngine";

/**
 * Persistent, app-wide animated background (mounted once in App.jsx, outside the router,
 * so it never restarts on navigation).
 *
 * Back to front:
 *  1. CSS layers (GPU-composited transforms only): moving radial lighting, three drifting
 *     gold/bronze orbs, two slow light beams. They shift with the pointer via --px/--py
 *     (written by the engine) for a depth/parallax effect.
 *  2. <canvas>: the neural engine (nodes, synapses, packets, dust, energy waves,
 *     geometric structures, ripples, cursor glow). See motion/neuralEngine.js.
 *
 * The whole layer is pointer-events:none and z-index 0; app content sits above it.
 * Colours come from html[data-theme]; intensity from the current route (MotionRouteSync).
 */
export default function MotionBackground() {
  const canvasRef = useRef(null);
  const layerRef = useRef(null);

  useEffect(() => {
    if (!canvasRef.current) return undefined;
    const engine = mountMotionEngine(canvasRef.current, layerRef.current);
    return () => unmountMotionEngine(engine);
  }, []);

  return (
    <div ref={layerRef} aria-hidden="true" className="motion-layer pointer-events-none fixed inset-0 z-0 overflow-hidden">
      <div className="motion-parallax motion-depth-1">
        <div className="motion-sweep" />
      </div>
      <div className="motion-parallax motion-depth-2">
        <div className="motion-orb motion-orb-a" />
        <div className="motion-orb motion-orb-b" />
        <div className="motion-orb motion-orb-c" />
      </div>
      <div className="motion-parallax motion-depth-3">
        <div className="motion-beam motion-beam-a" />
        <div className="motion-beam motion-beam-b" />
      </div>
      <canvas ref={canvasRef} className="absolute inset-0 h-full w-full" />
    </div>
  );
}

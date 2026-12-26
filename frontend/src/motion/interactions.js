/**
 * Global micro-interactions installed once (no per-component listeners, no React state):
 * - Cursor spotlight: any element with class "spotlight" receives --mx/--my (pointer
 *   position relative to the element) so CSS can draw a soft gold light under the cursor.
 *   One delegated pointermove listener, throttled to one style write per animation frame.
 */
export function installInteractions() {
  let raf = 0;
  let lastEvent = null;
  let current = null;

  function flush() {
    raf = 0;
    const e = lastEvent;
    if (!e) return;
    const target = e.target instanceof Element ? e.target.closest(".spotlight") : null;
    if (current && current !== target) current.removeAttribute("data-lit");
    current = target;
    if (!target) return;
    const r = target.getBoundingClientRect();
    target.style.setProperty("--mx", `${(e.clientX - r.left).toFixed(0)}px`);
    target.style.setProperty("--my", `${(e.clientY - r.top).toFixed(0)}px`);
    target.setAttribute("data-lit", "");
  }

  function onMove(e) {
    if (e.pointerType === "touch") return;
    lastEvent = e;
    if (!raf) raf = requestAnimationFrame(flush);
  }

  window.addEventListener("pointermove", onMove, { passive: true });
  return () => {
    window.removeEventListener("pointermove", onMove);
    if (raf) cancelAnimationFrame(raf);
  };
}

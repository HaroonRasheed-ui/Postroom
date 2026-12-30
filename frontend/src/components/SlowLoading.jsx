import React, { useEffect, useState } from "react";
import { BTN_GHOST, SPINNER_CLS } from "../ui/classes";

// A loading line that never leaves the user guessing: after a few seconds it says the server is still
// answering, and after 12 seconds it offers to try again.
export default function SlowLoading({ label = "Loading…" }) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const t = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(t);
  }, []);
  return (
    <main className="mx-auto max-w-[1200px] pt-8 pb-16 px-[clamp(1rem,3.2vw,2.5rem)]">
      <div className="flex flex-wrap items-center gap-2.5 py-6 text-sm text-muted" role="status" aria-live="polite">
        <span className={SPINNER_CLS} aria-hidden="true" />
        <span className="text-shimmer">
          {seconds < 4 ? label : seconds < 12 ? "Still loading, the server is answering…" : "This is taking longer than usual."}
        </span>
        {seconds >= 12 && (
          <button type="button" className={`${BTN_GHOST} py-1 px-3 text-xs`} onClick={() => window.location.reload()}>
            Try again
          </button>
        )}
      </div>
    </main>
  );
}

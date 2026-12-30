import React, { useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiPost } from "../../api/client";
import { BTN_GHOST, BTN_PRIMARY, HINT_CLS } from "../../ui/classes";

const LABELS = {
  linkedin_personal: "LinkedIn",
  facebook_page: "Facebook",
  instagram_reels: "Instagram",
  twitter_x: "X",
  tiktok: "TikTok",
};

function defaultWhen() {
  // Tomorrow 09:00 Riyadh time, as a datetime-local value.
  const now = new Date(Date.now() + 24 * 3600 * 1000);
  const d = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Riyadh", year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
  return `${d}T09:00`;
}

/** Put an approved post or video on the calendar (time is entered in Riyadh time). */
export default function ScheduleBox({ kind, draftId, jobId, caption = "", platforms, disabled, onDone }) {
  const [open, setOpen] = useState(false);
  const [when, setWhen] = useState(defaultWhen());
  const [busy, setBusy] = useState(false);
  async function submit() {
    setBusy(true);
    try {
      const { resp, data, ok } = await apiPost("/api/schedule", {
        kind,
        draft_id: draftId || null,
        job_id: jobId || null,
        platforms,
        caption,
        when,
      });
      onDone?.(ok ? data.message : apiError(resp, data, "Could not schedule it."), ok);
      if (ok) setOpen(false);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="mt-2.5">
      {!open ? (
        <button type="button" className={BTN_GHOST} disabled={disabled} onClick={() => setOpen(true)}>
          Schedule for later
        </button>
      ) : (
        <div className="grid gap-2 p-3 rounded-[10px] border border-line bg-sunken/40">
          <label className="m-0">
            Date and time (Riyadh time)
            <input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />
          </label>
          <p className={`${HINT_CLS} m-0`}>
            Goes to {platforms.map((p) => LABELS[p] || p).join(", ")} once at that time. If anything fails you get an
            alert, and nothing is posted twice. See it on the <Link to="/calendar">calendar</Link>.
          </p>
          <div className="flex gap-2">
            <button type="button" className={BTN_PRIMARY} disabled={busy || !when} onClick={submit}>
              {busy ? "Scheduling…" : "Schedule"}
            </button>
            <button type="button" className={BTN_GHOST} onClick={() => setOpen(false)}>
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/** Live links for channels this post is already published on. */
export function LiveLinks({ published }) {
  const entries = Object.entries(published || {});
  if (!entries.length) return null;
  return (
    <div className="mt-2.5 text-[0.8125rem] grid gap-1">
      {entries.map(([plat, info]) => (
        <span key={plat}>
          Live on {LABELS[plat] || plat}
          {info?.url ? (
            <>
              {": "}
              <a href={info.url} target="_blank" rel="noreferrer">
                open post
              </a>
            </>
          ) : null}
        </span>
      ))}
    </div>
  );
}

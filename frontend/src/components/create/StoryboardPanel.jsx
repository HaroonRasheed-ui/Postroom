import React, { useState } from "react";
import { apiError, apiPost } from "../../api/client";
import { BTN_GHOST, BTN_PRIMARY, HINT_CLS } from "../../ui/classes";

/** D-06: the story of a free video, approved before anything renders. Scene words and on-screen text can be
 *  edited; the render follows the approved storyboard exactly and its length is checked afterwards. */
export default function StoryboardPanel({ board, setBoard, request, onApprove, onRewrite, busy }) {
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  if (!board) return null;

  function edit(i, key, value) {
    const scenes = board.scenes.map((s, j) => (j === i ? { ...s, [key]: value } : s));
    setBoard({ ...board, scenes, dirty: true });
  }

  async function recheck() {
    setChecking(true);
    setError("");
    try {
      const { resp, data, ok } = await apiPost("/api/video/storyboard/check", {
        ...request,
        plan_json: board.plan_json,
        scenes: board.scenes.map((s) => ({ say: s.say, on_screen: s.on_screen })),
      });
      if (!ok) {
        setError(apiError(resp, data, "Could not check the storyboard."));
        return null;
      }
      const next = { ...data, dirty: false };
      setBoard(next);
      return next;
    } finally {
      setChecking(false);
    }
  }

  async function approve() {
    const fresh = board.dirty ? await recheck() : board;
    if (fresh) onApprove(fresh);
  }

  const kindLabel = { hook: "Opening", point: "Scene", cta: "Call to action" };
  return (
    <section id="storyboardPanel" className="mb-4 p-4 rounded-[14px] border border-brand bg-surface grid gap-3" aria-label="Storyboard">
      <div>
        <h3 className="m-0 text-[1.0625rem] text-brand-text">Storyboard: approve the story before it renders</h3>
        <p className={`${HINT_CLS} m-0 mt-1`}>
          Change any words below. The video follows exactly what you approve, and its finished length is checked
          against it (within half a second).
        </p>
      </div>
      <ol className="m-0 p-0 list-none grid gap-2.5">
        {board.scenes.map((s, i) => (
          <li key={s.index} className="p-3 rounded-[10px] border border-line bg-sunken/40 grid gap-2">
            <div className="flex flex-wrap gap-2 text-[0.8125rem]">
              <strong>
                {kindLabel[s.kind] || "Scene"} {s.index}
              </strong>
              <span className="text-muted tabular-nums">
                {s.start.toFixed(1)} s to {(s.start + s.seconds).toFixed(1)} s
              </span>
              <span className="text-muted">· {s.source}</span>
            </div>
            <label className="m-0">
              Spoken words
              <textarea dir="auto" rows={2} value={s.say} onChange={(e) => edit(i, "say", e.target.value)} />
            </label>
            <label className="m-0">
              On-screen text
              <input dir="auto" maxLength={80} value={s.on_screen} onChange={(e) => edit(i, "on_screen", e.target.value)} />
            </label>
            {s.visual && <p className={`${HINT_CLS} m-0`}>Picture: {s.visual}</p>}
          </li>
        ))}
      </ol>
      <ul className="m-0 pl-0 list-none grid gap-1 text-[0.875rem]">
        {(board.checks || []).map((c, i) => (
          <li key={i} className={c.ok ? "text-accent-text" : "text-danger"}>
            {c.ok ? "✓" : "!"} {c.text}
          </li>
        ))}
        {board.cost_text && <li className="text-muted">{board.cost_text}</li>}
      </ul>
      {board.dirty && <p className={`${HINT_CLS} m-0`}>You changed the words. Approving checks them again first.</p>}
      {error && <p className="m-0 text-danger text-[0.875rem]">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <button type="button" className={BTN_PRIMARY} disabled={busy || checking || board.blocked} onClick={approve}>
          {checking ? "Checking…" : "Approve storyboard and make the video"}
        </button>
        <button type="button" className={BTN_GHOST} disabled={busy || checking} onClick={recheck}>
          Check again
        </button>
        <button type="button" className={BTN_GHOST} disabled={busy || checking} onClick={onRewrite}>
          Write it again
        </button>
      </div>
      {board.blocked && (
        <p className="m-0 text-danger text-[0.875rem]">Fix the item marked as required, then choose Check again.</p>
      )}
      {!board.all_ok && !board.dirty && !board.blocked && (
        <p className={`${HINT_CLS} m-0`}>Some checks need attention. You can still approve, but fix them for the best result.</p>
      )}
    </section>
  );
}

import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiGet, apiPost } from "../../api/client";
import { BTN_GHOST, HINT_CLS } from "../../ui/classes";

const LABELS = { linkedin: "LinkedIn", facebook_page: "Facebook", instagram_reels: "Instagram", twitter_x: "X", tiktok: "TikTok" };

/** D-04: every channel version written from the same brief, side by side, with the facts each one kept. */
export default function ChannelVersions({ draftId, tick }) {
  const [versions, setVersions] = useState([]);
  const [busyId, setBusyId] = useState(null);
  const [note, setNote] = useState("");
  const [again, setAgain] = useState(0);
  useEffect(() => {
    if (!draftId) return;
    apiGet(`/api/drafts/${draftId}/siblings`, { cache: "no-store" })
      .then(({ data, ok }) => setVersions(ok ? data.versions || [] : []))
      .catch(() => {});
  }, [draftId, tick, again]);

  async function rewrite(id) {
    setBusyId(id);
    setNote("");
    try {
      const { resp, data, ok } = await apiPost("/api/studio/rewrite", { draft_id: id });
      setNote(ok ? data.message : apiError(resp, data, "Could not write it again."));
      if (ok) setAgain((n) => n + 1);
    } finally {
      setBusyId(null);
    }
  }
  if (versions.length < 2) return null;
  return (
    <section className="mt-6">
      <h3 className="m-0 mb-1 text-[1.0625rem] text-brand-text">Versions from this brief</h3>
      <p className={`${HINT_CLS} m-0 mb-3`}>Each channel has its own opening and format; the facts should be the same in all.</p>
      {note && <p className="m-0 mb-2 text-[0.8125rem]" dir="auto">{note}</p>}
      <div className="grid gap-3 grid-cols-[repeat(auto-fill,minmax(220px,1fr))]">
        {versions.map((v) => {
          const kept = (v.facts || []).filter((f) => (typeof f === "string" ? true : f.kept)).length;
          return (
            <article key={v.id} className={`rounded-[12px] border p-3 bg-surface grid gap-2 content-start ${v.is_current ? "border-brand" : "border-line"}`}>
              <div className="flex justify-between gap-2 text-[0.8125rem]">
                <strong>{LABELS[v.platform] || v.platform}</strong>
                <span className="text-muted">{v.approved ? "Approved" : "Not approved"}</span>
              </div>
              {v.has_image && <img src={`/media/${v.id}`} alt="" className="w-full aspect-square object-cover rounded-md bg-sunken" />}
              <p className="m-0 text-[0.8125rem] whitespace-pre-wrap line-clamp-6" dir="auto">{v.caption}</p>
              {(v.facts || []).length > 0 && (
                <p className={`${HINT_CLS} m-0`}>Facts kept: {kept} of {v.facts.length}</p>
              )}
              {(v.facts || []).some((f) => typeof f !== "string" && !f.kept && !f.not_needed) && (
                <p className="m-0 text-[0.75rem] text-danger" dir="auto">
                  Missing: {(v.facts || []).filter((f) => typeof f !== "string" && !f.kept && !f.not_needed).map((f) => f.fact).join("; ")}
                </p>
              )}
              <div className="flex flex-wrap gap-2 items-center">
                {!v.is_current && (
                  <Link to={`/create?platform=${v.platform}&format=image&draft_id=${v.id}`} className="text-[0.8125rem]">
                    Edit this version
                  </Link>
                )}
                {!Object.keys(v.published || {}).length && (
                  <button type="button" className={`${BTN_GHOST} min-h-8 py-1 px-2.5 text-xs`} disabled={busyId !== null}
                    onClick={() => rewrite(v.id)}>
                    {busyId === v.id ? "Writing…" : "Write again"}
                  </button>
                )}
              </div>
            </article>
          );
        })}
      </div>
    </section>
  );
}

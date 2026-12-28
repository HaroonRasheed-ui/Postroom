import React, { useCallback, useEffect, useRef, useState } from "react";
import { apiDelete, apiError, apiGet, readJsonSafe } from "../../api/client";

const SOURCES = [
  { key: "auto", label: "Automatic", hint: "Your clips when you have some, mixed with matching stock footage." },
  { key: "mine", label: "Only my clips", hint: "Every shot comes from your own videos, in the order below." },
  { key: "mix", label: "My clips + stock", hint: "Each scene opens with your clip, then a matching stock shot." },
  { key: "stock", label: "Stock footage", hint: "Real stock video picked for your business." },
];

function fmtSeconds(s) {
  const n = Number(s || 0);
  return n >= 60 ? `${Math.floor(n / 60)}:${String(Math.round(n % 60)).padStart(2, "0")}` : `${n.toFixed(1)}s`;
}

/** The client's own footage for free realistic videos: upload, preview, remove, and which footage to use. */
export default function FootagePanel({ value, onChange }) {
  const [clips, setClips] = useState([]);
  const [maxClips, setMaxClips] = useState(30);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const inputRef = useRef(null);

  const load = useCallback(async () => {
    const { resp, data } = await apiGet("/api/video/footage", { cache: "no-store" });
    if (resp.ok && data?.ok) {
      setClips(data.clips || []);
      setMaxClips(data.max_clips || 30);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const upload = async (fileList) => {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    setBusy(true);
    setMsg("");
    setErr("");
    try {
      const fd = new FormData();
      files.forEach((f) => fd.append("files", f));
      const resp = await fetch("/api/video/footage", { method: "POST", body: fd, credentials: "same-origin" });
      const data = await readJsonSafe(resp);
      if (data?.clips) setClips(data.clips);
      const bad = (data?.errors || []).map((e) => `${e.file}: ${e.message}`).join(" ");
      if (!resp.ok && !data?.saved?.length) setErr(bad || apiError(resp, data, "Could not upload the clips."));
      else {
        setMsg(data?.message || "Clips added.");
        if (bad) setErr(bad);
      }
    } catch {
      setErr("Upload failed. Check your connection and try again.");
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const remove = async (id) => {
    const { resp, data } = await apiDelete(`/api/video/footage/${id}`);
    if (resp.ok && data?.ok) setClips(data.clips || []);
    else setErr(apiError(resp, data, "Could not remove the clip."));
  };

  const active = SOURCES.find((s) => s.key === value) || SOURCES[0];
  const needsClips = (value === "mine" || value === "mix") && !clips.length;

  return (
    <div className="mt-4 p-3.5 rounded-xl border border-line bg-surface-2">
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <strong className="text-[0.875rem]">Footage</strong>
        <span className="text-[0.75rem] text-muted">
          {clips.length}/{maxClips} of your clips
        </span>
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5" role="radiogroup" aria-label="Footage source">
        {SOURCES.map((s) => (
          <button
            key={s.key}
            type="button"
            role="radio"
            aria-checked={value === s.key}
            onClick={() => onChange(s.key)}
            className={`px-3 py-1.5 rounded-full text-[0.8125rem] border ${
              value === s.key
                ? "bg-accent-strong text-white border-accent-strong"
                : "bg-surface border-line-strong hover:border-accent"
            }`}
          >
            {s.label}
          </button>
        ))}
      </div>
      <p className="mt-2 mb-0 text-[0.8125rem] text-muted">{active.hint}</p>
      {needsClips && (
        <p className="mt-2 mb-0 text-[0.8125rem] text-warn">
          Upload at least one clip, or stock footage will be used instead.
        </p>
      )}

      <div className="mt-3 flex items-center gap-2 flex-wrap">
        <button
          type="button"
          className="px-3 py-1.5 rounded-lg text-[0.8125rem] border border-line-strong bg-surface hover:border-accent disabled:opacity-60"
          disabled={busy || clips.length >= maxClips}
          onClick={() => inputRef.current?.click()}
        >
          {busy ? "Uploading..." : "Upload my clips"}
        </button>
        <span className="text-[0.75rem] text-muted">
          MP4, MOV or WEBM, up to 200 MB each. Short clips of your office, team, products or work look best.
        </span>
        <input
          ref={inputRef}
          type="file"
          accept="video/mp4,video/quicktime,video/webm,.mp4,.mov,.m4v,.webm"
          multiple
          hidden
          onChange={(e) => upload(e.target.files)}
        />
      </div>
      {msg && <p className="mt-2 mb-0 text-[0.8125rem] text-ok">{msg}</p>}
      {err && <p className="mt-2 mb-0 text-[0.8125rem] text-danger">{err}</p>}

      {clips.length > 0 && (
        <ul className="mt-3 mb-0 p-0 list-none grid grid-cols-3 max-[720px]:grid-cols-2 gap-2">
          {clips.map((c, i) => (
            <li key={c.id} className="relative rounded-lg overflow-hidden border border-line bg-black">
              <video
                src={`/api/video/footage/${c.id}/file#t=0.6`}
                muted
                playsInline
                preload="metadata"
                className="block w-full aspect-video object-cover"
                onMouseEnter={(e) => e.currentTarget.play().catch(() => {})}
                onMouseLeave={(e) => e.currentTarget.pause()}
              />
              <div className="flex items-center justify-between gap-1 px-2 py-1 bg-surface text-[0.75rem]">
                <span className="truncate" title={c.label}>
                  {i + 1}. {c.label}
                </span>
                <span className="text-muted shrink-0">{fmtSeconds(c.duration)}</span>
              </div>
              <button
                type="button"
                onClick={() => remove(c.id)}
                aria-label={`Remove ${c.label}`}
                className="absolute top-1 right-1 w-6 h-6 rounded-full bg-black/60 text-white text-[0.8rem] leading-none"
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

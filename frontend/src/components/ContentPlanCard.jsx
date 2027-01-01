import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiPost } from "../api/client";
import { PlatformIcon } from "./Icons";
import BusinessLinePicker from "./BusinessLinePicker";
import { BTN_GHOST, BTN_PRIMARY, HINT_CLS, PANEL_CLS } from "../ui/classes";

const CHANNEL_KEY = { linkedin: "linkedin", facebook: "facebook_page", instagram: "instagram_reels", x: "twitter_x", tiktok: "tiktok" };
const CHANNEL_LABEL = { linkedin: "LinkedIn", facebook: "Facebook", instagram: "Instagram", x: "X", tiktok: "TikTok" };
const STORE = "taslim_content_plan";

function loadSaved() {
  try {
    return JSON.parse(localStorage.getItem(STORE) || "null");
  } catch {
    return null;
  }
}

// D-02: a plan of topics from the business profile and saved offers. Topics are suggestions only: the user
// accepts, edits or replaces each one, and nothing is created or charged until an accepted topic is opened.
export default function ContentPlanCard() {
  const saved = loadSaved();
  const [topics, setTopics] = useState(saved?.topics || []);
  const [goal, setGoal] = useState(saved?.goal || "");
  const [language, setLanguage] = useState(saved?.language || "en");
  const [weeks, setWeeks] = useState(saved?.weeks || 2);
  const [perWeek, setPerWeek] = useState(saved?.perWeek || 3);
  const [balance, setBalance] = useState(saved?.balance || "balanced");
  const [channels, setChannels] = useState(saved?.channels || ["linkedin", "facebook", "instagram"]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(null);

  useEffect(() => {
    try {
      localStorage.setItem(STORE, JSON.stringify({ topics, goal, language, weeks, perWeek, balance, channels }));
    } catch {
      // storage unavailable: the plan lasts for this visit
    }
  }, [topics, goal, language, weeks, perWeek, balance, channels]);

  const body = (extra) => ({ weeks, posts_per_week: perWeek, goal, language, channels, balance, ...extra });

  async function plan() {
    setBusy(true);
    setError("");
    try {
      const { resp, data, ok } = await apiPost("/api/content-plan", body({}));
      if (ok) setTopics((data.topics || []).map((t) => ({ ...t, accepted: false })));
      else setError(apiError(resp, data, "Could not plan topics right now."));
    } finally {
      setBusy(false);
    }
  }

  async function replace(i) {
    setBusy(true);
    setError("");
    try {
      const { resp, data, ok } = await apiPost(
        "/api/content-plan",
        body({ count: 1, avoid: topics.map((t) => t.title) })
      );
      const fresh = ok ? (data.topics || [])[0] : null;
      if (fresh) setTopics((list) => list.map((t, j) => (j === i ? { ...fresh, accepted: false } : t)));
      else setError(apiError(resp, data, "Could not suggest another topic."));
    } finally {
      setBusy(false);
    }
  }

  function update(i, patch) {
    setTopics((list) => list.map((t, j) => (j === i ? { ...t, ...patch } : t)));
  }

  const accepted = topics.filter((t) => t.accepted).length;
  return (
    <section className={`${PANEL_CLS} mb-4 grid gap-3`} aria-label="Content plan">
      <div>
        <h2 className="m-0 text-[1.0625rem] text-brand-text">Content plan</h2>
        <p className={`${HINT_CLS} m-0`}>
          Topics from your profile and saved offers. Accept, edit or replace each one; nothing is made or charged until
          you open an accepted topic.
        </p>
      </div>
      <BusinessLinePicker className="max-w-[460px]" />
      <div className="grid grid-cols-[repeat(auto-fill,minmax(170px,1fr))] gap-2.5 items-end">
        <label className="m-0">
          Period
          <select value={weeks} onChange={(e) => setWeeks(Number(e.target.value))}>
            <option value={1}>1 week</option>
            <option value={2}>2 weeks</option>
            <option value={4}>4 weeks</option>
          </select>
        </label>
        <label className="m-0">
          Posts per week
          <select value={perWeek} onChange={(e) => setPerWeek(Number(e.target.value))}>
            {[1, 2, 3, 4, 5].map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>
        <label className="m-0">
          Balance
          <select value={balance} onChange={(e) => setBalance(e.target.value)}>
            <option value="offers">Mostly offers</option>
            <option value="balanced">Offers and helpful posts</option>
            <option value="helpful">Mostly helpful posts</option>
          </select>
        </label>
        <label className="m-0">
          Language
          <select value={language} onChange={(e) => setLanguage(e.target.value)}>
            <option value="en">English</option>
            <option value="ar">Arabic</option>
            <option value="both">English and Arabic</option>
          </select>
        </label>
        <label className="m-0 col-span-full">
          Goal <span>Optional</span>
          <input type="text" dir="auto" value={goal} placeholder="e.g. more bookings on WhatsApp" onChange={(e) => setGoal(e.target.value)} />
        </label>
        <fieldset className="m-0 p-0 border-0 col-span-full">
          <legend className="text-[0.875rem] font-semibold mb-1">Channels</legend>
          <div className="flex flex-wrap gap-4">
            {Object.entries(CHANNEL_LABEL).map(([k, label]) => (
              <label key={k} className="inline-flex items-center gap-2 m-0 font-normal">
                <input type="checkbox" className="!w-auto !min-h-0" checked={channels.includes(k)}
                  onChange={(e) => setChannels(e.target.checked ? [...channels, k] : channels.filter((c) => c !== k))} />
                {label}
              </label>
            ))}
          </div>
        </fieldset>
      </div>
      <div className="flex flex-wrap gap-2 items-center">
        <button type="button" className={topics.length ? BTN_GHOST : BTN_PRIMARY} onClick={plan} disabled={busy || !channels.length}>
          {busy ? "Planning…" : topics.length ? "Suggest a new plan" : "Suggest a plan"}
        </button>
        {topics.length > 0 && (
          <span className={HINT_CLS}>
            {accepted} of {topics.length} accepted
          </span>
        )}
      </div>
      {error && <p className="m-0 text-sm text-danger">{error}</p>}
      {topics.length > 0 && (
        <ol className="grid grid-cols-2 max-[800px]:grid-cols-1 gap-2.5 m-0 p-0 list-none">
          {topics.map((t, i) => {
            const key = CHANNEL_KEY[t.channel] || "linkedin";
            const to = `/create?platform=${key}${t.format === "video" ? "&format=video" : ""}&lang=${language}&brief=${encodeURIComponent(t.brief)}`;
            return (
              <li key={`${t.title}-${i}`} className={`rounded-[12px] border p-3 grid gap-1.5 ${t.accepted ? "border-accent bg-accent-soft/30" : "border-line bg-surface-2"}`}>
                <div className="flex items-center gap-2">
                  <PlatformIcon platform={key} size="xs" />
                  <strong className="text-[0.875rem] text-ink" dir="auto">{t.title}</strong>
                  <span className="text-[0.75rem] text-muted">· {t.format === "video" ? "Video" : "Image"}</span>
                </div>
                {editing === i ? (
                  <textarea dir="auto" rows={3} value={t.brief} onChange={(e) => update(i, { brief: e.target.value })} />
                ) : (
                  <p className={`${HINT_CLS} m-0 text-[0.8125rem]`} dir="auto">{t.brief}</p>
                )}
                {t.fact ? (
                  <p className="m-0 text-[0.75rem] text-muted" dir="auto">Based on: {t.fact}</p>
                ) : (
                  <p className="m-0 text-[0.75rem] text-warn">No saved offer or approved fact behind this topic.</p>
                )}
                <div className="flex flex-wrap gap-2">
                  {t.accepted ? (
                    <Link to={to} className={`${BTN_PRIMARY} py-1 px-3 text-xs no-underline min-h-8`}>
                      Create this {t.format === "video" ? "video" : "post"}
                    </Link>
                  ) : (
                    <button type="button" className={`${BTN_PRIMARY} py-1 px-3 text-xs min-h-8`} onClick={() => update(i, { accepted: true })}>
                      Accept
                    </button>
                  )}
                  <button type="button" className={`${BTN_GHOST} py-1 px-3 text-xs min-h-8`} onClick={() => setEditing(editing === i ? null : i)}>
                    {editing === i ? "Done" : "Edit"}
                  </button>
                  <button type="button" className={`${BTN_GHOST} py-1 px-3 text-xs min-h-8`} disabled={busy} onClick={() => replace(i)}>
                    Replace
                  </button>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

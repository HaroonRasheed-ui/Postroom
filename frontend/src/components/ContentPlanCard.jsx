import React, { useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiPost } from "../api/client";
import { PlatformIcon } from "./Icons";
import { BTN_GHOST, BTN_PRIMARY, HINT_CLS, PANEL_CLS } from "../ui/classes";

const CHANNEL_KEY = { linkedin: "linkedin", facebook: "facebook_page", instagram: "instagram_reels", x: "twitter_x", tiktok: "tiktok" };

// Two-week content plan from the business profile and saved offers. Topics are only suggestions: nothing is
// created or charged until the user opens one and presses Generate.
export default function ContentPlanCard() {
  const [topics, setTopics] = useState([]);
  const [goal, setGoal] = useState("");
  const [language, setLanguage] = useState("en");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function plan() {
    setBusy(true);
    setError("");
    try {
      const { resp, data, ok } = await apiPost("/api/content-plan", { weeks: 2, posts_per_week: 3, goal, language });
      if (ok) setTopics(data.topics || []);
      else setError(apiError(resp, data, "Could not plan topics right now."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={`${PANEL_CLS} mb-4 grid gap-3`} aria-label="Content plan">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="m-0 text-[1.0625rem] text-brand-text">Two-week content plan</h2>
          <p className={`${HINT_CLS} m-0`}>Six topics from your profile and saved offers. Open one to create it.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            dir="auto"
            value={goal}
            placeholder="Goal (optional), e.g. more bookings"
            onChange={(e) => setGoal(e.target.value)}
            className="min-w-[220px]"
          />
          <select value={language} onChange={(e) => setLanguage(e.target.value)} aria-label="Plan language">
            <option value="en">English</option>
            <option value="ar">Arabic</option>
            <option value="both">English and Arabic</option>
          </select>
          <button type="button" className={topics.length ? BTN_GHOST : BTN_PRIMARY} onClick={plan} disabled={busy}>
            {busy ? "Planning…" : topics.length ? "Suggest again" : "Suggest a plan"}
          </button>
        </div>
      </div>
      {error && <p className="m-0 text-sm text-danger">{error}</p>}
      {topics.length > 0 && (
        <ol className="grid grid-cols-2 max-[800px]:grid-cols-1 gap-2.5 m-0 p-0 list-none">
          {topics.map((t, i) => {
            const key = CHANNEL_KEY[t.channel] || "linkedin";
            const to = `/create?platform=${key}${t.format === "video" ? "&format=video" : ""}&lang=${language}&brief=${encodeURIComponent(t.brief)}`;
            return (
              <li key={i} className="rounded-[12px] border border-line bg-surface-2 p-3 grid gap-1.5">
                <div className="flex items-center gap-2">
                  <PlatformIcon platform={key} size="xs" />
                  <strong className="text-[0.875rem] text-ink" dir="auto">{t.title}</strong>
                </div>
                <p className={`${HINT_CLS} m-0 text-[0.8125rem]`} dir="auto">{t.brief}</p>
                {t.fact && <p className="m-0 text-[0.75rem] text-muted" dir="auto">Based on: {t.fact}</p>}
                <div>
                  <Link to={to} className={`${BTN_GHOST} py-1 px-3 text-xs no-underline`}>
                    Create this {t.format === "video" ? "video" : "post"}
                  </Link>
                </div>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

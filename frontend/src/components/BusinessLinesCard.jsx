import React, { useEffect, useState } from "react";
import { apiError, apiGet, apiPost, apiPut } from "../api/client";
import { BTN_GHOST, BTN_PRIMARY, HINT_CLS, PANEL_CLS } from "../ui/classes";

const EMPTY = { id: "", name: "", description: "", services: "", audience: "", keywords: "" };
const FIELDS = [
  ["name", "Line name", "e.g. Zakat services", false],
  ["keywords", "Topics it covers", "e.g. zakat calculation, zakat filing, ZATCA zakat returns", false],
  ["description", "What you do in this line", "e.g. We calculate and file zakat for companies in Saudi Arabia", true],
  ["services", "Services in this line", "e.g. Zakat calculation, zakat return filing, zakat review", true],
  ["audience", "Who it is for", "e.g. Saudi companies with a zakat base above SAR 1 million", false],
];

// One company, several lines of business. A post, plan or video can be made for one line only, so a video about
// zakat does not also talk about audit and bookkeeping.
export default function BusinessLinesCard({ onMessage }) {
  const [lines, setLines] = useState([]);
  const [saving, setSaving] = useState(false);
  const [suggesting, setSuggesting] = useState(false);

  async function suggest() {
    setSuggesting(true);
    try {
      const { resp, data, ok } = await apiPost("/api/profile/business-lines/suggest", {});
      if (ok) {
        const have = new Set(lines.map((l) => l.name.trim().toLowerCase()));
        setLines((list) => [...list, ...(data.business_lines || []).filter((l) => !have.has(l.name.toLowerCase()))]);
        onMessage?.({ message: "Suggested lines added below. Check them and press Save business lines.", kind: "ok" });
      } else {
        onMessage?.({ message: apiError(resp, data, "Could not suggest business lines."), kind: "error" });
      }
    } finally {
      setSuggesting(false);
    }
  }

  useEffect(() => {
    let active = true;
    apiGet("/api/profile/business-lines", { cache: "no-store" }).then(({ ok, data }) => {
      if (active && ok) setLines(data.business_lines || []);
    });
    return () => {
      active = false;
    };
  }, []);

  const update = (i, key) => (e) => {
    const v = e.target.value;
    setLines((list) => list.map((o, k) => (k === i ? { ...o, [key]: v } : o)));
  };

  async function save(e) {
    e.preventDefault();
    setSaving(true);
    try {
      const { resp, data, ok } = await apiPut("/api/profile/business-lines", {
        business_lines: lines.filter((o) => o.name.trim()),
      });
      if (ok) {
        setLines(data.business_lines || []);
        window.dispatchEvent(new CustomEvent("taslim:business-lines", { detail: data.business_lines || [] }));
      }
      onMessage?.({ message: ok ? data.message : apiError(resp, data, "Could not save the business lines."), kind: ok ? "ok" : "error" });
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save} className="max-w-[960px] mt-8">
      <div className="grid grid-cols-[minmax(0,260px)_minmax(0,1fr)] max-[900px]:grid-cols-1 gap-x-10 gap-y-4 py-7 border-t border-line">
        <div className="pl-3.5 border-l-[3px] border-l-accent">
          <h2 className="text-[1.0625rem] mb-1 text-brand-text">Business lines</h2>
          <p className={`${HINT_CLS} m-0`}>
            Add each line of business once (for example Finance advisory, Zakat, Tax). When you create a post, plan or
            video you can pick one line, and it only talks about that line and its offers.
          </p>
        </div>
        <div className={`${PANEL_CLS} grid gap-4`}>
          {lines.length === 0 && (
            <p className={`${HINT_CLS} m-0`}>No business lines yet. Everything is made from the whole company profile.</p>
          )}
          {lines.map((o, i) => (
            <div key={o.id || i} className="grid gap-3 rounded-[12px] border border-line p-3">
              <div className="grid grid-cols-2 max-[700px]:grid-cols-1 gap-3">
                {FIELDS.map(([key, label, ph, long]) => (
                  <label key={key} className={long ? "col-span-2 max-[700px]:col-span-1" : ""}>
                    {label}
                    {long ? (
                      <textarea dir="auto" rows={2} value={o[key] || ""} placeholder={ph} onChange={update(i, key)} />
                    ) : (
                      <input type="text" dir="auto" value={o[key] || ""} placeholder={ph} onChange={update(i, key)} />
                    )}
                  </label>
                ))}
              </div>
              <div>
                <button
                  type="button"
                  className={`${BTN_GHOST} py-1 px-3 text-xs`}
                  onClick={() => setLines((list) => list.filter((_, k) => k !== i))}
                >
                  Remove this line
                </button>
              </div>
            </div>
          ))}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={BTN_GHOST} onClick={() => setLines((list) => [...list, { ...EMPTY }])}>
              Add a business line
            </button>
            <button type="button" className={BTN_GHOST} onClick={suggest} disabled={suggesting}>
              {suggesting ? "Reading your profile…" : "Suggest lines from my profile"}
            </button>
          </div>
          <div className="flex justify-end">
            <button type="submit" className={BTN_PRIMARY} disabled={saving}>
              {saving ? "Saving…" : "Save business lines"}
            </button>
          </div>
        </div>
      </div>
    </form>
  );
}

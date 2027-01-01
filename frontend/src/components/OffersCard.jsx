import React, { useEffect, useState } from "react";
import { apiError, apiGet, apiPut } from "../api/client";
import { BTN_GHOST, BTN_PRIMARY, HINT_CLS, PANEL_CLS } from "../ui/classes";

const EMPTY = { name: "", price: "", valid_until: "", audience: "", call_to_action: "", details: "", line: "" };
const FIELDS = [
  ["name", "Service or offer", "e.g. ZATCA readiness check"],
  ["price", "Price", "e.g. SAR 3,500 or Free"],
  ["valid_until", "Valid until", "e.g. 15 January 2027"],
  ["audience", "Who it is for", "e.g. Riyadh firms with 20 to 100 staff"],
  ["call_to_action", "Call to action", "e.g. Book your free check on WhatsApp"],
  ["details", "Other details", "e.g. 30 minutes, online"],
];

// Services and offers as separate fields, plus approved facts. Posts and videos use these exact prices, dates
// and calls to action, and only approved facts may be claimed.
export default function OffersCard({ onMessage }) {
  const [offers, setOffers] = useState([]);
  const [facts, setFacts] = useState("");
  const [saving, setSaving] = useState(false);
  const [lines, setLines] = useState([]);

  useEffect(() => {
    const load = () =>
      apiGet("/api/profile/business-lines", { cache: "no-store" }).then(({ ok, data }) => ok && setLines(data.business_lines || []));
    load();
    window.addEventListener("taslim:business-lines", load);
    return () => window.removeEventListener("taslim:business-lines", load);
  }, []);

  useEffect(() => {
    let active = true;
    apiGet("/api/profile/offers", { cache: "no-store" }).then(({ ok, data }) => {
      if (!active || !ok) return;
      setOffers((data.offers || []).length ? data.offers : [{ ...EMPTY }]);
      setFacts((data.approved_facts || []).join("\n"));
    });
    return () => {
      active = false;
    };
  }, []);

  const update = (i, key) => (e) => {
    const v = e.target.value;
    setOffers((list) => list.map((o, k) => (k === i ? { ...o, [key]: v } : o)));
  };

  async function save(e) {
    e.preventDefault();
    setSaving(true);
    try {
      const { resp, data, ok } = await apiPut("/api/profile/offers", {
        offers: offers.filter((o) => o.name.trim()),
        approved_facts: facts.split("\n").map((f) => f.trim()).filter(Boolean),
      });
      onMessage?.({ message: ok ? data.message : apiError(resp, data, "Could not save the offers."), kind: ok ? "ok" : "error" });
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save} className="max-w-[960px] mt-8">
      <div className="grid grid-cols-[minmax(0,260px)_minmax(0,1fr)] max-[900px]:grid-cols-1 gap-x-10 gap-y-4 py-7 border-t border-line">
        <div className="pl-3.5 border-l-[3px] border-l-accent">
          <h2 className="text-[1.0625rem] mb-1 text-brand-text">Services, offers and approved facts</h2>
          <p className={`${HINT_CLS} m-0`}>
            Enter each offer once. Posts and videos keep these prices, dates and calls to action exactly, and warn
            you when a brief gives a different price.
          </p>
        </div>
        <div className={`${PANEL_CLS} grid gap-4`}>
          {offers.map((o, i) => (
            <div key={i} className="grid gap-3 rounded-[12px] border border-line p-3">
              <div className="grid grid-cols-2 max-[700px]:grid-cols-1 gap-3">
                {FIELDS.map(([key, label, ph]) => (
                  <label key={key}>
                    {label}
                    <input type="text" dir="auto" value={o[key] || ""} placeholder={ph} onChange={update(i, key)} />
                  </label>
                ))}
              </div>
              {lines.length > 0 && (
                <label>
                  Business line
                  <select value={o.line || ""} onChange={update(i, "line")}>
                    <option value="">Every line</option>
                    {lines.map((l) => (
                      <option key={l.id} value={l.id}>{l.name}</option>
                    ))}
                  </select>
                </label>
              )}
              {o.name && !String(o.price || "").trim() && (
                <p className="m-0 text-[0.8125rem] text-warn">
                  No price: posts and videos will not state one for this service until you add it (write Free if it is free).
                </p>
              )}
              <div>
                <button
                  type="button"
                  className={`${BTN_GHOST} py-1 px-3 text-xs`}
                  onClick={() => setOffers((list) => list.filter((_, k) => k !== i))}
                >
                  Remove this offer
                </button>
              </div>
            </div>
          ))}
          <div>
            <button type="button" className={BTN_GHOST} onClick={() => setOffers((list) => [...list, { ...EMPTY }])}>
              Add an offer
            </button>
          </div>
          <label>
            Approved facts <span>One per line: credentials, results or proof the business has approved</span>
            <textarea
              dir="auto"
              rows={4}
              value={facts}
              placeholder={"e.g. Registered with SOCPA\ne.g. 120 Riyadh clients since 2019"}
              onChange={(e) => setFacts(e.target.value)}
            />
          </label>
          <div className="flex justify-end">
            <button type="submit" className={BTN_PRIMARY} disabled={saving}>
              {saving ? "Saving…" : "Save offers"}
            </button>
          </div>
        </div>
      </div>
    </form>
  );
}

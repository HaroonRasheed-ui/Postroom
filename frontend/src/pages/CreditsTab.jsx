import React, { useCallback, useEffect, useState } from "react";
import { apiError, apiGet, apiPost, apiPut } from "../api/client";
import { BTN_GHOST, BTN_PRIMARY, HINT_CLS, PANEL_CLS, SECTION_TITLE_CLS } from "../ui/classes";
import CostsPanel from "../components/CostsPanel";

const SETTING_FIELDS = [
  { key: "credit_usd", label: "Price of 1 credit (USD)", step: "0.01", hint: "What a client pays per credit." },
  { key: "markup", label: "Markup on AI cost", step: "0.1", hint: "2 = clients pay twice the provider cost." },
  { key: "demo_credits", label: "Demo licence credits", step: "1", hint: "Given once with a Demo licence, whatever the tier. Changing it updates every demo client." },
  { key: "monthly_budget_usd", label: "Monthly AI budget (USD)", step: "1", hint: "Pauses paid work platform wide (videos, paid pictures, motion). 0 = no cap." },
  { key: "low_balance_pct", label: "Low balance alert (%)", step: "1", hint: "Alert client and admin at this % of the plan." },
];

function Stat({ label, value, sub }) {
  return (
    <div className="rounded-[14px] border border-line bg-surface p-3.5">
      <p className="m-0 text-[0.75rem] text-muted">{label}</p>
      <p className="m-0 text-[1.375rem] font-bold tabular-nums text-ink">{value}</p>
      {sub && <p className="m-0 text-[0.75rem] text-muted">{sub}</p>}
    </div>
  );
}

function ClientRow({ w, onChanged, isSuper }) {
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState(null);
  const [form, setForm] = useState({ amount: "", note: "", bucket: "extra" });
  const [msg, setMsg] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const { data, ok } = await apiGet(`/api/admin/clients/${w.company_id}/credits`, { cache: "no-store" });
    if (ok) setDetail(data);
  }, [w.company_id]);

  useEffect(() => {
    if (open) load().catch(() => {});
  }, [open, load]);

  async function give(sign) {
    const amount = Math.abs(Number(form.amount || 0)) * sign;
    if (!amount) return setMsg({ ok: false, text: "Enter a number of credits." });
    setBusy(true);
    const { resp, data, ok } = await apiPost(`/api/admin/clients/${w.company_id}/credits`, { ...form, amount });
    setBusy(false);
    setMsg({ ok, text: ok ? `${sign > 0 ? "Added" : "Removed"} ${Math.abs(amount)} credits.` : apiError(resp, data, "That didn't work.") });
    if (ok) {
      setForm((f) => ({ ...f, amount: "", note: "" }));
      await load();
      onChanged();
    }
  }

  async function resetPlan() {
    setBusy(true);
    const { resp, data, ok } = await apiPost(`/api/admin/clients/${w.company_id}/credits/apply-plan`, {});
    setBusy(false);
    setMsg({ ok, text: ok ? "Plan credits reset to the plan's monthly amount." : apiError(resp, data, "That didn't work.") });
    if (ok) {
      await load();
      onChanged();
    }
  }

  return (
    <div className="border-b border-line last:border-0">
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open}
        className="w-full text-left grid grid-cols-[1fr_auto_auto_auto] max-[720px]:grid-cols-[1fr_auto] gap-4 items-center py-2.5 px-1 hover:bg-surface-2 rounded-lg">
        <span className="font-semibold truncate">{w.company_name}</span>
        <span className="tabular-nums text-[0.875rem]"><strong>{w.available}</strong> <span className="text-muted">available</span></span>
        <span className="tabular-nums text-[0.8125rem] text-muted max-[720px]:hidden">
          plan {w.plan_credits}/{w.plan_allowance} · extra {w.extra_credits}
        </span>
        <span className="tabular-nums text-[0.8125rem] text-muted max-[720px]:hidden">{w.charged_period} used (30 d)</span>
      </button>
      {open && (
        <div className="grid gap-3 px-1 pb-4">
          {isSuper && (
            <div className="grid gap-2 sm:grid-cols-[7rem_13rem_1fr_auto_auto] items-end">
              <label className="text-[0.8125rem]">Credits
                <input type="number" min={1} value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
              </label>
              <label className="text-[0.8125rem]">Type
                <select value={form.bucket} onChange={(e) => setForm({ ...form, bucket: e.target.value })}>
                  <option value="extra">Extra (never expire)</option>
                  <option value="plan">Plan (reset monthly)</option>
                </select>
              </label>
              <label className="text-[0.8125rem]">Note
                <input type="text" value={form.note} placeholder="e.g. Paid invoice #104" onChange={(e) => setForm({ ...form, note: e.target.value })} />
              </label>
              <button type="button" disabled={busy} className={BTN_PRIMARY} onClick={() => give(1)}>Add</button>
              <button type="button" disabled={busy} className={BTN_GHOST} onClick={() => give(-1)}>Remove</button>
            </div>
          )}
          {isSuper && (
            <button type="button" disabled={busy} className={`${BTN_GHOST} w-fit`} onClick={resetPlan}>
              Reset plan credits to the plan amount
            </button>
          )}
          {msg && <p className={`m-0 text-[0.8125rem] ${msg.ok ? "text-ok" : "text-danger"}`}>{msg.text}</p>}
          <div className="grid gap-1">
            <p className="m-0 text-[0.6875rem] font-semibold uppercase tracking-[0.12em] text-muted">History</p>
            {!detail && <p className={HINT_CLS}>Loading…</p>}
            {detail && detail.ledger.length === 0 && <p className={`${HINT_CLS} m-0`}>No credit activity yet.</p>}
            {detail && detail.ledger.slice(0, 25).map((r) => (
              <div key={r.id} className="grid grid-cols-[7rem_1fr_auto_auto] gap-3 text-[0.8125rem] py-1 border-b border-line/60 last:border-0">
                <span className="text-muted">{String(r.created_at || "").slice(0, 10)}</span>
                <span className="truncate">{r.label}{r.note ? <span className="text-muted"> · {r.note}</span> : null}</span>
                <span className={`tabular-nums font-semibold ${r.delta < 0 ? "" : "text-ok"}`}>{r.delta > 0 ? `+${r.delta}` : r.delta}</span>
                <span className="tabular-nums text-muted">= {r.balance_after}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export default function CreditsTab({ isSuper, onBanner }) {
  const [d, setD] = useState(null);
  const [settings, setSettings] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const { data, ok } = await apiGet("/api/admin/credits?days=30", { cache: "no-store" });
    if (ok && data?.ok) {
      setD(data);
      setSettings((s) => s || Object.fromEntries(Object.entries(data.settings).map(([k, v]) => [k, String(v)])));
    }
  }, []);

  useEffect(() => {
    load().catch(() => {});
  }, [load]);

  if (!d || !settings) return <section className={PANEL_CLS}><p className={HINT_CLS}>Loading credits…</p></section>;

  const cost = d.provider_spend_month_usd;
  const margin = d.revenue_usd - d.client_cost_usd;

  async function saveSettings() {
    setBusy(true);
    const body = Object.fromEntries(Object.entries(settings).map(([k, v]) => [k, Number(v)]));
    const { resp, data, ok } = await apiPut("/api/admin/credit-settings", body);
    setBusy(false);
    onBanner({ message: ok ? "Credit settings saved." : apiError(resp, data, "Settings weren't saved."), kind: ok ? "success" : "error" });
    if (ok) {
      setSettings(Object.fromEntries(Object.entries(data.settings).map(([k, v]) => [k, String(v)])));
      load();
    }
  }

  async function decide(r, approve) {
    const amount = Number(document.getElementById(`cr-amt-${r.id}`)?.value || r.amount);
    const { resp, data, ok } = await apiPost(`/api/admin/credit-requests/${r.id}/decide`, { approve, amount });
    onBanner({
      message: ok ? (approve ? `${amount} credits added for ${r.company_name}.` : "Request declined.") : apiError(resp, data, "That didn't work."),
      kind: ok ? "success" : "error",
    });
    load();
  }

  return (
    <div className="grid gap-4">
      <div className="grid grid-cols-4 max-[900px]:grid-cols-2 gap-3">
        <Stat label="Credits charged (30 days)" value={d.credits_charged} sub={`≈ $${d.revenue_usd.toFixed(2)} client value`} />
        <Stat label="All AI orders (this month)" value={`$${cost.toFixed(2)}`}
          sub={d.budget_usd > 0 ? `Budget $${d.budget_usd.toFixed(0)} · ${Math.round((cost / d.budget_usd) * 100)}% used` : "No monthly budget set"} />
        <Stat label="Margin (30 days)" value={`$${margin.toFixed(2)}`}
          sub={`Client value minus $${d.client_cost_usd.toFixed(2)} provider cost of the same videos`} />
        <Stat label="Waiting requests" value={d.requests.length} sub="Clients asking for credits" />
      </div>

      {d.requests.length > 0 && (
        <section className={`${PANEL_CLS} grid gap-2`}>
          <h2 className={SECTION_TITLE_CLS}>Credit requests</h2>
          {d.requests.map((r) => (
            <div key={r.id} className="flex flex-wrap items-center gap-3 border-b border-line last:border-0 py-2">
              <span className="font-semibold">{r.company_name}</span>
              <span className="text-[0.875rem]">asks for <strong>{r.amount}</strong> credits{r.note ? ` · ${r.note}` : ""}</span>
              {isSuper && (
                <span className="ml-auto flex items-center gap-2">
                  <input id={`cr-amt-${r.id}`} type="number" min={1} defaultValue={r.amount} className="w-24" aria-label="Credits to give" />
                  <button type="button" className={BTN_PRIMARY} onClick={() => decide(r, true)}>Give</button>
                  <button type="button" className={BTN_GHOST} onClick={() => decide(r, false)}>Decline</button>
                </span>
              )}
            </div>
          ))}
        </section>
      )}

      {isSuper && <CostsPanel onBanner={onBanner} />}

      <section className={`${PANEL_CLS} grid gap-1`}>
        <h2 className={SECTION_TITLE_CLS}>Client balances</h2>
        <p className={`${HINT_CLS} m-0 mb-2`}>Click a client to add or remove credits and see every movement.</p>
        {d.wallets.length === 0 && <p className={`${HINT_CLS} m-0`}>No client has credits yet. Assign a licence to give plan credits.</p>}
        {d.wallets.map((w) => <ClientRow key={w.company_id} w={w} onChanged={load} isSuper={isSuper} />)}
      </section>

      <section className={`${PANEL_CLS} grid gap-3`}>
        <h2 className={SECTION_TITLE_CLS}>How credits work</h2>
        <p className={`${HINT_CLS} m-0`}>
          Each plan gives monthly credits (set per tier in Team & system › Tier limits). A video reserves its credits when it
          starts, charges the real cost when it finishes and returns the rest. Admin accounts never use credits.
        </p>
        <div className="grid grid-cols-3 max-[900px]:grid-cols-1 gap-3">
          {SETTING_FIELDS.map((f) => (
            <label key={f.key} className="text-[0.8125rem]">
              {f.label}
              <input type="number" min={0} step={f.step} value={settings[f.key]} disabled={!isSuper}
                onChange={(e) => setSettings({ ...settings, [f.key]: e.target.value })} />
              <span className={`${HINT_CLS} block`}>{f.hint}</span>
            </label>
          ))}
          <label className="text-[0.8125rem]">
            Failed videos
            <select value={settings.refund_on_failure} disabled={!isSuper}
              onChange={(e) => setSettings({ ...settings, refund_on_failure: e.target.value })}>
              <option value="1">Refund all credits (recommended)</option>
              <option value="0">Charge what the AI provider billed</option>
            </select>
          </label>
        </div>
        {isSuper && (
          <button type="button" disabled={busy} className={`${BTN_PRIMARY} w-fit`} onClick={saveSettings}>
            Save settings
          </button>
        )}
        <p className={`${HINT_CLS} m-0`}>
          Example: a 15 second realistic video costs about $1.05 at the provider; at {Number(settings.markup || 2)}x markup and
          ${Number(settings.credit_usd || 0.1).toFixed(2)} per credit it uses{" "}
          {Math.ceil((1.05 * Number(settings.markup || 2)) / Number(settings.credit_usd || 0.1))} credits.
        </p>
      </section>
    </div>
  );
}

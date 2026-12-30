import React, { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { apiError, apiGet, apiPost } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { UiIcon } from "./Icons";

/**
 * Client's AI credits in the top bar: balance at a glance, and a panel with the breakdown, recent activity and
 * a one-step request for more credits. Hidden for staff and for accounts that never spend credits.
 */
export default function CreditsChip({ buttonClass }) {
  const { company, isAdmin, isSuperAdmin, impersonating } = useAuth();
  const staff = (isAdmin || isSuperAdmin) && !impersonating;
  const [data, setData] = useState(null);
  const [open, setOpen] = useState(false);
  const [ask, setAsk] = useState({ amount: "50", note: "", busy: false, msg: null });
  const wrapRef = useRef(null);
  const location = useLocation();

  const load = useCallback(async () => {
    const { data: d, ok } = await apiGet("/api/me/credits", { cache: "no-store" });
    if (ok && d?.ok) setData(d);
  }, []);

  useEffect(() => {
    if (!company || staff) return undefined;
    load().catch(() => {});
    const t = window.setInterval(() => load().catch(() => {}), 60000);
    return () => window.clearInterval(t);
  }, [company, staff, load, location.pathname]);

  useEffect(() => {
    if (!open) return undefined;
    load().catch(() => {});
    const onDown = (e) => wrapRef.current && !wrapRef.current.contains(e.target) && setOpen(false);
    const onKey = (e) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, load]);

  if (!company || staff || !data || data.wallet?.exempt) return null;
  const w = data.wallet;
  const pct = w.plan_allowance ? Math.min(100, Math.round((w.plan_credits / w.plan_allowance) * 100)) : 0;

  async function sendRequest() {
    setAsk((a) => ({ ...a, busy: true, msg: null }));
    const { resp, data: d, ok } = await apiPost("/api/me/credit-request", { amount: Number(ask.amount || 0), note: ask.note });
    setAsk((a) => ({
      ...a,
      busy: false,
      msg: ok
        ? { ok: true, text: "Request sent. You'll be notified when your admin adds the credits." }
        : { ok: false, text: apiError(resp, d, "The request couldn't be sent.") },
    }));
    if (ok) load().catch(() => {});
  }

  return (
    <div ref={wrapRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="dialog"
        aria-expanded={open}
        title="AI credits"
        className={`${buttonClass} !inline-flex !w-auto items-center px-3 gap-1.5 tabular-nums ${w.low ? "!border-[#f59e0b] !text-[#a16207]" : ""}`}
      >
        <UiIcon name="sparkle" size={15} />
        <span className="text-[0.8125rem] font-semibold">{w.available}</span>
        <span className="text-[0.75rem] text-muted max-[640px]:hidden">credits</span>
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="AI credits"
          className="animate-drop-in absolute right-0 top-[calc(100%+10px)] z-50 w-[min(360px,calc(100vw-2rem))] rounded-[18px] border border-line bg-[var(--canvas)] shadow-pop overflow-hidden"
        >
          <div className="px-4 py-3.5 border-b border-line" style={{ background: "linear-gradient(120deg, color-mix(in srgb, var(--sec) 14%, transparent), transparent)" }}>
            <p className="m-0 text-[0.75rem] text-muted">AI credits available</p>
            <p className="m-0 font-display font-bold text-[1.75rem] text-ink tabular-nums leading-tight">{w.available}</p>
            {w.plan_allowance > 0 && (
              <div className="mt-2">
                <div className="h-1.5 rounded-full bg-surface-2 overflow-hidden">
                  <div className="h-full gold-fill" style={{ width: `${pct}%` }} />
                </div>
                <p className="m-0 mt-1 text-[0.75rem] text-muted">
                  {w.plan_credits} of {w.plan_allowance} plan credits left
                  {w.next_refill_at ? ` · renews ${new Date(w.next_refill_at).toLocaleDateString()}` : ""}
                </p>
              </div>
            )}
            {w.allowance_rule && <p className="m-0 mt-1.5 text-[0.75rem] text-muted">{w.allowance_rule}</p>}
          </div>
          <div className="px-4 py-3 grid grid-cols-3 gap-2 text-center border-b border-line">
            <div>
              <p className="m-0 text-[1rem] font-bold tabular-nums">{w.extra_credits}</p>
              <p className="m-0 text-[0.6875rem] text-muted">Extra (never expire)</p>
            </div>
            <div>
              <p className="m-0 text-[1rem] font-bold tabular-nums">{w.held}</p>
              <p className="m-0 text-[0.6875rem] text-muted">Reserved now</p>
            </div>
            <div>
              <p className="m-0 text-[1rem] font-bold tabular-nums">{w.used_this_month}</p>
              <p className="m-0 text-[0.6875rem] text-muted">Used this month</p>
            </div>
          </div>
          <p className="m-0 px-4 pt-3 text-[0.75rem] text-muted">
            Talking presenters, AI generated scenes and modern 3D animation use credits. Free styles never do. A failed
            video costs nothing.
          </p>
          <div className="px-4 py-3 grid gap-1.5">
            <p className="m-0 text-[0.6875rem] font-semibold uppercase tracking-[0.12em] text-muted">Recent activity</p>
            {(data.ledger || []).length === 0 && <p className="m-0 text-[0.8125rem] text-muted">Nothing yet.</p>}
            {(data.ledger || []).slice(0, 6).map((r) => (
              <div key={r.id} className="flex justify-between gap-3 text-[0.8125rem]">
                <span className="truncate text-ink-2">{r.label}</span>
                <span className={`tabular-nums font-semibold ${r.delta < 0 ? "text-ink" : "text-ok"}`}>
                  {r.delta > 0 ? `+${r.delta}` : r.delta}
                </span>
              </div>
            ))}
          </div>
          <div className="px-4 pb-4 grid gap-2 border-t border-line pt-3">
            {data.pending_request ? (
              <p className="m-0 text-[0.8125rem] text-ink-2">
                You asked for {data.pending_request.amount} credits. Waiting for your admin.
              </p>
            ) : (
              <>
                <p className="m-0 text-[0.8125rem] font-semibold">Need more credits?</p>
                <div className="flex gap-2">
                  <input
                    type="number"
                    min={1}
                    value={ask.amount}
                    onChange={(e) => setAsk((a) => ({ ...a, amount: e.target.value }))}
                    aria-label="Credits"
                    className="w-20"
                  />
                  <input
                    type="text"
                    value={ask.note}
                    placeholder="What for? (optional)"
                    onChange={(e) => setAsk((a) => ({ ...a, note: e.target.value }))}
                    className="flex-1 min-w-0"
                  />
                </div>
                <button type="button" disabled={ask.busy} onClick={sendRequest} className="gold-fill border rounded-[10px] px-3 py-2 font-semibold">
                  Ask my admin
                </button>
              </>
            )}
            {ask.msg && (
              <p className={`m-0 text-[0.8125rem] ${ask.msg.ok ? "text-ok" : "text-danger"}`}>{ask.msg.text}</p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

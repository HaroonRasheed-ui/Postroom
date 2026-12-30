import React, { useCallback, useEffect, useState } from "react";
import { apiError, apiGet, apiPut } from "../api/client";
import { BTN_GHOST, HINT_CLS, PANEL_CLS, SECTION_TITLE_CLS, statusPillClass } from "../ui/classes";

const money = (v) => `$${Number(v || 0).toFixed(2)}`;
const TONE = { ready: "ok", check_account: "err", not_connected: "", waiting_platform: "warn", not_proven: "warn" };

/** A-01: real provider cost per client this month, credits charged and refunded, monthly limits, channel readiness.
 *  Names and figures only, never client content. */
export default function CostsPanel({ onBanner }) {
  const [d, setD] = useState(null);
  const [limits, setLimits] = useState({});
  const load = useCallback(async () => {
    const { data, ok } = await apiGet("/api/admin/costs", { cache: "no-store" });
    if (ok) {
      setD(data);
      setLimits(Object.fromEntries((data.clients || []).map((c) => [c.company_id, String(c.limit_usd || "")])));
    }
  }, []);
  useEffect(() => {
    load().catch(() => {});
  }, [load]);

  async function saveLimit(c) {
    const { resp, data, ok } = await apiPut(`/api/admin/clients/${c.company_id}/cost-limit`, {
      limit_usd: Number(limits[c.company_id] || 0),
    });
    onBanner?.({ message: ok ? data.message : apiError(resp, data, "Limit not saved."), kind: ok ? "success" : "error" });
    if (ok) load();
  }

  if (!d) return <section className={PANEL_CLS}><p className={HINT_CLS}>Loading costs…</p></section>;
  const pl = d.platform_limit_usd;
  return (
    <>
      <section className={`${PANEL_CLS} grid gap-2`}>
        <h2 className={SECTION_TITLE_CLS}>Costs and limits this month</h2>
        <p className={`${HINT_CLS} m-0`}>
          Provider cost is what Taslim pays: paid pictures, AI and motion clips, presenter videos. Total{" "}
          <strong>{money(d.total.total)}</strong> (videos {money(d.total.videos)}, pictures {money(d.total.images)})
          {pl > 0 ? ` of a ${money(pl)} platform budget.` : ". No platform budget set."}{" "}
          {d.jobs_without_recorded_cost > 0
            ? `${d.jobs_without_recorded_cost} finished video(s) have no recorded cost yet and are counted at their estimate.`
            : "Every finished video has a recorded cost."}{" "}
          At a limit, paid videos stop, pictures use the free models and motion is skipped.
        </p>
        <div className="overflow-x-auto">
          <table className="w-full text-[0.8125rem]">
            <thead>
              <tr className="text-left text-muted">
                <th className="py-1.5 pr-3">Client</th>
                <th className="pr-3">Videos</th>
                <th className="pr-3">Pictures</th>
                <th className="pr-3">Provider cost</th>
                <th className="pr-3">Credits charged</th>
                <th className="pr-3">Refunded</th>
                <th className="pr-3">Monthly limit (USD)</th>
              </tr>
            </thead>
            <tbody>
              {d.clients.map((c) => (
                <tr key={c.company_id} className="border-t border-line">
                  <td className="py-1.5 pr-3 font-semibold">{c.company_name}</td>
                  <td className="pr-3 tabular-nums">{c.videos}</td>
                  <td className="pr-3 tabular-nums">{c.images}</td>
                  <td className="pr-3 tabular-nums">
                    {money(c.provider_cost_usd)}
                    {c.limit_usd > 0 && c.provider_cost_usd >= c.limit_usd && (
                      <span className={`${statusPillClass("err")} ml-1.5`}>Limit reached</span>
                    )}
                  </td>
                  <td className="pr-3 tabular-nums">{c.credits_charged}</td>
                  <td className="pr-3 tabular-nums">{c.credits_refunded}</td>
                  <td className="pr-3">
                    <span className="flex gap-1.5 items-center">
                      <input type="number" min={0} step="1" className="w-24 min-h-8" placeholder="No limit"
                        value={limits[c.company_id] ?? ""} aria-label={`Monthly limit for ${c.company_name}`}
                        onChange={(e) => setLimits({ ...limits, [c.company_id]: e.target.value })} />
                      <button type="button" className={`${BTN_GHOST} min-h-8 py-1 px-2.5 text-xs`} onClick={() => saveLimit(c)}>
                        Save
                      </button>
                    </span>
                  </td>
                </tr>
              ))}
              {d.clients.length === 0 && (
                <tr>
                  <td colSpan={7} className={`${HINT_CLS} py-2`}>No costs recorded this month yet.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className={`${PANEL_CLS} grid gap-2`}>
        <h2 className={SECTION_TITLE_CLS}>Channel readiness</h2>
        {d.domain_warning && <p className="m-0 text-danger text-[0.875rem]">{d.domain_warning}</p>}
        <p className={`${HINT_CLS} m-0`}>
          A channel is called automatic only after the account matches the business, the platform has approved the app
          and a real post went out with a live link.
        </p>
        {d.readiness.length === 0 && <p className={`${HINT_CLS} m-0`}>No client has a connected channel yet.</p>}
        {d.readiness.map((r) => (
          <div key={r.company_id} className="border-t border-line pt-2">
            <strong className="text-[0.875rem]">{r.company_name}</strong>
            <div className="flex flex-wrap gap-2 mt-1">
              {r.channels.map((ch) => (
                <span key={ch.label} className="text-[0.8125rem]">
                  {ch.label}: <span className={statusPillClass(TONE[ch.state] || "")}>{ch.method}</span>
                  {ch.account_matches === false && <span className="text-danger"> (account {ch.account_name} looks wrong)</span>}
                </span>
              ))}
            </div>
          </div>
        ))}
      </section>
    </>
  );
}

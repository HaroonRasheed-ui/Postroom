import React, { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { apiError, apiGet, apiPost } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { UiIcon } from "./Icons";

/**
 * The one place notifications live: the bell in the top bar opens this panel.
 *  - Staff (admin / super admin): sign-ups, plan requests, expiring licenses, client decisions.
 *  - Clients: posts waiting for approval (approve / reject right here), data-access requests, updates.
 */

function fmtWhen(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const mins = Math.round((Date.now() - d.getTime()) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const hrs = Math.round(mins / 60);
  if (hrs < 24) return `${hrs} h ago`;
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

const TONE = {
  licenses: "bg-[#fff4de] text-[#9a5b00]",
  approvals: "bg-[rgba(99,102,241,0.12)] text-[#4338ca]",
  content: "bg-[#e7f6ee] text-[#0f7a4d]",
  access: "bg-[rgba(244,63,94,0.12)] text-[#be123c]",
  credits: "bg-[rgba(245,158,11,0.14)] text-[#a16207]",
  other: "bg-[rgba(100,116,139,0.14)] text-[#475569]",
};

export default function NotificationsPopover({ buttonClass }) {
  const { company, isAdmin, isSuperAdmin, impersonating } = useAuth();
  const staff = (isAdmin || isSuperAdmin) && !impersonating;
  const [open, setOpen] = useState(false);
  const [count, setCount] = useState(0);
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState(null);
  const [msg, setMsg] = useState(null);
  const [expanded, setExpanded] = useState(null);
  const wrapRef = useRef(null);
  const location = useLocation();

  const loadCount = useCallback(async () => {
    const { data: d, ok } = await apiGet(staff ? "/api/admin/inbox/unread-count" : "/api/notifications/unread-count", {
      cache: "no-store",
    });
    if (ok) setCount(staff ? d.unread || 0 : (d.unread || 0) + (d.pending_approvals || 0));
  }, [staff]);

  const loadList = useCallback(async () => {
    const { data: d, ok } = await apiGet(staff ? "/api/admin/inbox" : "/api/notifications", { cache: "no-store" });
    if (!ok) return;
    if (staff) {
      setData({ items: d.items || [], catalog: d.catalog || null });
    } else {
      setData({
        items: (d.notifications || []).map((n) => ({ ...n, label: n.title, group: n.kind === "license" ? "licenses" : "other" })),
        approvals: (d.approvals || []).filter((a) => a.status === "pending"),
        access: (d.data_access || []).filter((a) => a.status === "pending"),
        changes: (d.change_requests || []).filter((a) => a.status === "pending"),
      });
    }
  }, [staff]);

  useEffect(() => {
    if (!company && !staff) return undefined;
    loadCount().catch(() => {});
    const t = window.setInterval(() => loadCount().catch(() => {}), 30000);
    return () => window.clearInterval(t);
  }, [company, staff, loadCount, location.pathname]);

  useEffect(() => {
    if (open) loadList().catch(() => {});
  }, [open, loadList]);

  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false);
    };
    const onKey = (e) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    const openIt = () => setOpen(true);
    window.addEventListener("postroom:open-notifications", openIt);
    return () => window.removeEventListener("postroom:open-notifications", openIt);
  }, []);

  if (!company && !staff) return null;

  async function markRead(ids) {
    await apiPost(staff ? "/api/admin/inbox/read" : "/api/notifications/read", { ids });
    await Promise.all([loadList(), loadCount()]);
  }

  async function decide(kind, id, approve) {
    setBusy(`${kind}${id}`);
    setMsg(null);
    try {
      const url =
        kind === "post"
          ? `/api/approvals/${id}/decide`
          : kind === "change"
            ? `/api/change-requests/${id}/decide`
            : `/api/data-access/${id}/decide`;
      const { resp, data: d, ok } = await apiPost(url, { approve, note: "" });
      setMsg({
        ok,
        text: ok
          ? kind === "post"
            ? approve
              ? d.status === "published" ? "Approved and published." : "Approved."
              : "Rejected."
            : kind === "change"
              ? approve ? "Change approved and saved." : "Change declined."
              : approve ? "Access allowed for 24 hours." : "Access denied."
          : apiError(resp, d, "That didn't work."),
      });
      await Promise.all([loadList(), loadCount()]);
    } finally {
      setBusy(null);
    }
  }

  // Clicking a notification opens its details right here (no page change) and marks it read.
  function toggleItem(n) {
    setMsg(null);
    setExpanded((cur) => (cur === n.id ? null : n.id));
    if (!Number(n.is_read)) markRead([n.id]);
  }

  async function adminAction(key, url, body, okText) {
    setBusy(key);
    setMsg(null);
    try {
      const { resp, data: d, ok } = await apiPost(url, body);
      setMsg({ ok, text: ok ? okText : apiError(resp, d, "That didn't work.") });
      if (ok) await Promise.all([loadList(), loadCount()]);
    } finally {
      setBusy(null);
    }
  }

  function renewSamePlan(n) {
    const lic = n.context?.license || {};
    const tier = (data?.catalog?.tiers || []).find((t) => t.code === lic.tier);
    const period = (data?.catalog?.periods || []).find((p) => p.code === lic.period);
    if (!tier || !period) return;
    const end = new Date(lic.expires_at);
    const now = new Date();
    const base = end > now ? end : now;
    const next = new Date(base.getTime() + period.days * 86400000);
    adminAction(
      `renew${n.id}`,
      `/api/admin/licenses/${n.company_id}`,
      {
        package_id: tier.id,
        billing_period: period.code,
        starts_at: end > now ? String(lic.starts_at).slice(0, 10) : now.toISOString().slice(0, 10),
        expires_at: next.toISOString().slice(0, 10),
        note: "Renewed from notifications",
      },
      `Renewed: ${tier.label} · ${period.label}, until ${next.toLocaleDateString()}.`
    );
  }

  function Details({ n }) {
    const c = n.context || {};
    const lic = c.license || {};
    const pr = n.group === "credits" ? null : c.plan_request;
    const crq = n.group === "credits" ? c.credit_request : null;
    return (
      <div className="mt-2 ml-5 grid gap-2 rounded-[12px] border border-line bg-surface p-3 text-[0.8125rem]">
        {staff ? (
          <>
            <div className="grid grid-cols-2 gap-x-3 gap-y-1">
              <span className="text-muted">Client</span>
              <span className="font-semibold text-ink">{n.company_name}</span>
              <span className="text-muted">Account</span>
              <span className="text-ink">{String(c.approval_status || "").replace("_", " ") || "—"}</span>
              <span className="text-muted">License</span>
              <span className="text-ink">
                {lic.has_license ? `${lic.tier_label} · ${lic.period_label}` : "No plan"}
              </span>
              {lic.has_license && (
                <>
                  <span className="text-muted">Ends</span>
                  <span className="text-ink">
                    {String(lic.expires_at || "").slice(0, 10)}
                    {lic.status === "active" ? ` · ${lic.days_remaining} days left` : ` · ${lic.status}`}
                  </span>
                </>
              )}
              {pr && (
                <>
                  <span className="text-muted">Requested</span>
                  <span className="text-ink">{pr.tier_label} · {pr.period_label}</span>
                </>
              )}
              {c.credits && !c.credits.exempt && (
                <>
                  <span className="text-muted">AI credits</span>
                  <span className="text-ink tabular-nums">
                    {c.credits.available} left{c.credits.plan_allowance ? ` · plan gives ${c.credits.plan_allowance}/month` : ""}
                  </span>
                </>
              )}
              {crq && (
                <>
                  <span className="text-muted">Asks for</span>
                  <span className="text-ink">{crq.amount} credits{crq.note ? ` · ${crq.note}` : ""}</span>
                </>
              )}
            </div>
            {crq && (
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <input
                  type="number"
                  min={1}
                  defaultValue={crq.amount}
                  id={`crq-amt-${n.id}`}
                  aria-label="Credits to give"
                  className="w-24 rounded-[9px] border border-line-strong bg-surface px-2 py-1.5"
                />
                <button type="button" disabled={busy === `crq${n.id}`}
                  onClick={() => {
                    const amt = Number(document.getElementById(`crq-amt-${n.id}`)?.value || crq.amount);
                    adminAction(`crq${n.id}`, `/api/admin/credit-requests/${crq.id}/decide`, { approve: true, amount: amt },
                      `${amt} credits added for ${n.company_name}.`);
                  }}
                  className="gold-fill border rounded-[9px] px-3 py-1.5 font-semibold">
                  Give credits
                </button>
                <button type="button" disabled={busy === `crq${n.id}`}
                  onClick={() => adminAction(`crq${n.id}`, `/api/admin/credit-requests/${crq.id}/decide`, { approve: false }, "Request declined.")}
                  className="rounded-[9px] border border-line-strong bg-surface px-3 py-1.5 font-semibold text-ink">
                  Decline
                </button>
              </div>
            )}
            <div className="flex flex-wrap gap-2 pt-1">
              {c.approval_status === "pending_approval" && !pr && (
                <button type="button" disabled={busy === `acc${n.id}`}
                  onClick={() => adminAction(`acc${n.id}`, `/api/admin/users/${n.company_id}/approve`, {}, "Account approved.")}
                  className="gold-fill border rounded-[9px] px-3 py-1.5 font-semibold">
                  Approve account
                </button>
              )}
              {pr && (
                <>
                  <button type="button" disabled={busy === `plan${n.id}`}
                    onClick={() => adminAction(`plan${n.id}`, `/api/admin/plan-requests/${pr.id}/decide`, { approve: true },
                      `Approved: ${pr.tier_label} · ${pr.period_label}.`)}
                    className="gold-fill border rounded-[9px] px-3 py-1.5 font-semibold">
                    Approve {pr.tier_label} · {pr.period_label}
                  </button>
                  <button type="button" disabled={busy === `plan${n.id}`}
                    onClick={() => adminAction(`plan${n.id}`, `/api/admin/plan-requests/${pr.id}/decide`, { approve: false }, "Request declined.")}
                    className="rounded-[9px] border border-line-strong bg-surface px-3 py-1.5 font-semibold text-ink">
                    Decline
                  </button>
                </>
              )}
              {n.group === "licenses" && lic.has_license && lic.period && (
                <button type="button" disabled={busy === `renew${n.id}`} onClick={() => renewSamePlan(n)}
                  className="gold-fill border rounded-[9px] px-3 py-1.5 font-semibold">
                  Renew same plan
                </button>
              )}
            </div>
          </>
        ) : (
          <p className="m-0 text-ink leading-snug">{n.message}</p>
        )}
      </div>
    );
  }

  const items = data?.items || [];
  const approvals = data?.approvals || [];
  const access = data?.access || [];
  const changes = data?.changes || [];
  const unreadIds = items.filter((n) => !Number(n.is_read)).map((n) => n.id);
  const empty = data && !items.length && !approvals.length && !access.length && !changes.length;

  return (
    <div ref={wrapRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="dialog"
        aria-expanded={open}
        title="Notifications"
        aria-label={count ? `${count} new notifications` : "Notifications"}
        className={`${buttonClass} relative ${open ? "border-brand-line text-brand-text" : ""}`}
      >
        <UiIcon name="bell" size={16} />
        {count > 0 && (
          <span className="absolute -top-1 -right-1 min-w-[1.15rem] h-[1.15rem] px-1 rounded-full bg-[#f43f5e] text-white text-[0.625rem] font-bold grid place-items-center ring-2 ring-[var(--canvas)]">
            {count > 99 ? "99+" : count}
          </span>
        )}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Notifications"
          className="animate-drop-in absolute right-0 top-[calc(100%+10px)] z-50 w-[min(420px,calc(100vw-2rem))] rounded-[18px] border border-line bg-[var(--canvas)] shadow-pop overflow-hidden"
        >
          <div className="flex items-center justify-between gap-2 px-4 py-3 border-b border-line" style={{ background: "linear-gradient(120deg, color-mix(in srgb, var(--sec) 14%, transparent), transparent)" }}>
            <div>
              <p className="m-0 font-display font-bold text-ink">Notifications</p>
              <p className="m-0 text-[0.75rem] text-muted">
                {staff ? "Sign-ups, plan requests, licenses and client decisions" : "Approvals and updates for your account"}
              </p>
            </div>
            <button
              type="button"
              disabled={!unreadIds.length}
              onClick={() => markRead([])}
              className="text-[0.75rem] font-semibold text-brand-text bg-transparent disabled:opacity-40 hover:underline"
            >
              Mark all read
            </button>
          </div>

          {msg && (
            <p className={`m-0 px-4 py-2 text-[0.8125rem] font-medium ${msg.ok ? "bg-ok-soft text-ok" : "bg-danger-soft text-danger"}`}>{msg.text}</p>
          )}

          <div className="max-h-[min(70vh,560px)] overflow-y-auto">
            {!data && <p className="m-0 px-4 py-6 text-center text-[0.8125rem] text-muted">Loading…</p>}
            {empty && (
              <div className="px-4 py-10 text-center grid gap-1 justify-items-center">
                <span className="grid place-items-center w-11 h-11 rounded-full bg-ok-soft text-ok">
                  <UiIcon name="check" size={18} />
                </span>
                <p className="m-0 font-semibold text-ink">All caught up</p>
                <p className="m-0 text-[0.8125rem] text-muted">New notifications will appear here.</p>
              </div>
            )}

            {approvals.length > 0 && (
              <section className="px-3 pt-3">
                <p className="m-0 px-1 mb-2 text-[0.6875rem] font-semibold uppercase tracking-[0.12em] text-muted">Waiting for your approval</p>
                {approvals.map((a) => (
                  <div key={`a${a.id}`} className="mb-2 rounded-[14px] border border-brand-line bg-brand-soft/60 p-3 grid gap-2">
                    <div className="flex gap-3">
                      {a.item_type === "draft" ? (
                        <img src={a.preview_url} alt="" className="w-14 h-14 rounded-[10px] object-cover border border-line bg-surface shrink-0" />
                      ) : (
                        <a href={a.preview_url} target="_blank" rel="noreferrer" className="grid place-items-center w-14 h-14 rounded-[10px] bg-[#0b1020] text-white shrink-0" title="Watch the video">
                          <UiIcon name="video" size={18} />
                        </a>
                      )}
                      <div className="min-w-0">
                        <p className="m-0 text-[0.8125rem] font-semibold text-ink">
                          {a.item_type === "draft" ? "Image post" : "Video"} for {(a.platforms || []).join(", ") || "your channels"}
                        </p>
                        <p className="m-0 text-[0.75rem] text-muted line-clamp-2">{a.caption || "No caption"}</p>
                        <p className="m-0 text-[0.6875rem] text-muted">From {a.requested_by_name} · {fmtWhen(a.created_at)}</p>
                      </div>
                    </div>
                    <div className="flex gap-2">
                      <button type="button" disabled={busy === `post${a.id}`} onClick={() => decide("post", a.id, true)}
                        className="gold-fill border rounded-[9px] px-3 py-1.5 text-[0.8125rem] font-semibold flex-1">
                        Approve &amp; publish
                      </button>
                      <button type="button" disabled={busy === `post${a.id}`} onClick={() => decide("post", a.id, false)}
                        className="rounded-[9px] border border-line-strong bg-surface px-3 py-1.5 text-[0.8125rem] font-semibold text-ink">
                        Reject
                      </button>
                    </div>
                  </div>
                ))}
              </section>
            )}

            {access.length > 0 && (
              <section className="px-3 pt-3">
                <p className="m-0 px-1 mb-2 text-[0.6875rem] font-semibold uppercase tracking-[0.12em] text-muted">Access requests</p>
                {access.map((r) => (
                  <div key={`r${r.id}`} className="mb-2 rounded-[14px] border border-line bg-surface p-3 grid gap-2">
                    <p className="m-0 text-[0.8125rem] text-ink">
                      <strong>{r.admin_name}</strong> asked to see your confidential data{r.reason ? `: ${r.reason}` : "."}
                    </p>
                    <div className="flex gap-2">
                      <button type="button" disabled={busy === `access${r.id}`} onClick={() => decide("access", r.id, true)}
                        className="gold-fill border rounded-[9px] px-3 py-1.5 text-[0.8125rem] font-semibold flex-1">
                        Allow for 24 hours
                      </button>
                      <button type="button" disabled={busy === `access${r.id}`} onClick={() => decide("access", r.id, false)}
                        className="rounded-[9px] border border-line-strong bg-surface px-3 py-1.5 text-[0.8125rem] font-semibold text-ink">
                        Deny
                      </button>
                    </div>
                  </div>
                ))}
              </section>
            )}

            {changes.length > 0 && (
              <section className="px-3 pt-3">
                <p className="m-0 px-1 mb-2 text-[0.6875rem] font-semibold uppercase tracking-[0.12em] text-muted">Account changes to approve</p>
                {changes.map((r) => (
                  <div key={`c${r.id}`} className="mb-2 rounded-[14px] border border-line bg-surface p-3 grid gap-2">
                    <p className="m-0 text-[0.8125rem] text-ink">
                      <strong>{r.admin_name}</strong> wants to change:
                    </p>
                    <ul className="m-0 pl-4 text-[0.8125rem] text-ink">
                      {(r.changes || []).map((ch) => (
                        <li key={ch.field}>
                          {ch.label} → <strong>{String(ch.value || "(empty)")}</strong>
                        </li>
                      ))}
                    </ul>
                    <p className="m-0 text-[0.75rem] text-muted">Nothing changes until you approve.</p>
                    <div className="flex gap-2">
                      <button type="button" disabled={busy === `change${r.id}`} onClick={() => decide("change", r.id, true)}
                        className="gold-fill border rounded-[9px] px-3 py-1.5 text-[0.8125rem] font-semibold flex-1">
                        Approve change
                      </button>
                      <button type="button" disabled={busy === `change${r.id}`} onClick={() => decide("change", r.id, false)}
                        className="rounded-[9px] border border-line-strong bg-surface px-3 py-1.5 text-[0.8125rem] font-semibold text-ink">
                        Decline
                      </button>
                    </div>
                  </div>
                ))}
              </section>
            )}

            {items.length > 0 && (
              <ul className="list-none m-0 p-2">
                {items.slice(0, 40).map((n) => {
                  const isNew = !Number(n.is_read);
                  return (
                    <li key={n.id}>
                      <button
                        type="button"
                        onClick={() => toggleItem(n)}
                        aria-expanded={expanded === n.id}
                        className={`w-full text-left flex gap-3 rounded-[12px] px-2.5 py-2.5 transition-colors hover:bg-surface-2 ${isNew ? "bg-brand-soft/50" : "bg-transparent"}`}
                      >
                        <span className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${isNew ? "bg-[var(--sec)]" : "bg-transparent"}`} />
                        <span className="min-w-0 flex-1">
                          <span className="flex items-center gap-2 flex-wrap">
                            <span className={`rounded-full px-2 py-0.5 text-[0.6875rem] font-semibold ${TONE[n.group] || TONE.other}`}>{n.label}</span>
                            <span className="text-[0.6875rem] text-muted">
                              {staff && n.company_name ? `${n.company_name} · ` : ""}
                              {fmtWhen(n.created_at)}
                            </span>
                          </span>
                          <span className={`block mt-1 text-[0.8125rem] text-ink leading-snug ${expanded === n.id ? "" : "line-clamp-2"}`}>{n.message}</span>
                        </span>
                        <span aria-hidden="true" className={`mt-1 text-muted transition-transform ${expanded === n.id ? "rotate-180" : ""}`}>▾</span>
                      </button>
                      {expanded === n.id && <Details n={n} />}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

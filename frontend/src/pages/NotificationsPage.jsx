import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiGet, apiPost } from "../api/client";
import FlashBanner from "../components/FlashBanner";
import { PlatformIcon, UiIcon } from "../components/Icons";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import {
  BTN_GHOST,
  BTN_PRIMARY,
  HINT_CLS,
  PAGE_HEAD_CLS,
  PANEL_CLS,
  SECTION_TITLE_CLS,
  SPINNER_CLS,
  statusPillClass,
} from "../ui/classes";

const PLATFORM_LABEL = {
  linkedin: "LinkedIn",
  linkedin_personal: "LinkedIn",
  facebook_page: "Facebook",
  instagram_reels: "Instagram",
  tiktok: "TikTok",
  twitter_x: "X",
};

const KIND_ICON = { content_approval: "check", license: "license", data_access: "lock" };

function when(iso) {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  } catch {
    return iso;
  }
}

function statusTone(status) {
  if (status === "published" || status === "approved" || status === "granted") return "ok";
  if (status === "pending") return "warn";
  if (status === "rejected" || status === "denied") return "err";
  return "";
}

function ApprovalCard({ item, onDecide, busy }) {
  const [note, setNote] = useState("");
  const pending = item.status === "pending";
  const isVideo = item.item_type === "video_job";
  return (
    <article className={`${PANEL_CLS} grid grid-cols-[minmax(0,240px)_minmax(0,1fr)] max-[760px]:grid-cols-1 gap-5`}>
      <div className="rounded-[12px] overflow-hidden border border-line bg-sunken aspect-square grid place-items-center">
        {isVideo ? (
          <video src={item.preview_url} controls playsInline className="w-full h-full object-cover" />
        ) : (
          <img src={item.preview_url} alt="Post preview" className="w-full h-full object-cover" loading="lazy" />
        )}
      </div>
      <div className="grid content-start gap-3 min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <span className={statusPillClass(statusTone(item.status))}>{item.status}</span>
          <span className={HINT_CLS}>
            Prepared by <strong className="text-ink">{item.requested_by_name || "Taslim team"}</strong> · {when(item.created_at)}
          </span>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {(item.platforms || []).map((p) => (
            <span key={p} className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface-2 px-2.5 py-1 text-xs font-semibold">
              <PlatformIcon platform={p} size="xs" /> {PLATFORM_LABEL[p] || p}
            </span>
          ))}
          <span className="inline-flex items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-xs text-muted">
            <UiIcon name={isVideo ? "video" : "image"} size={13} /> {isVideo ? "Video" : "Image post"}
          </span>
        </div>
        <p className="m-0 whitespace-pre-wrap text-[0.9375rem] leading-relaxed max-h-56 overflow-auto pr-1" data-no-translate>{item.caption}</p>
        {pending ? (
          <>
            <label className="mt-1">
              Note for the team (optional)
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Please change the last line" />
            </label>
            <div className="flex flex-wrap gap-2">
              <button type="button" className={BTN_PRIMARY} disabled={busy} onClick={() => onDecide(item, true, note)}>
                {busy ? <span className={SPINNER_CLS} aria-hidden="true" /> : <UiIcon name="check" size={15} />}
                Approve and publish
              </button>
              <button type="button" className={BTN_GHOST} disabled={busy} onClick={() => onDecide(item, false, note)}>
                Reject
              </button>
            </div>
          </>
        ) : (
          <div className={HINT_CLS}>
            {item.client_note ? <>Your note: “{item.client_note}”. </> : null}
            {item.decided_at ? <>Decided {when(item.decided_at)}.</> : null}
            {(item.result?.results || []).map((r, i) => (
              <div key={i} className="mt-1">
                {PLATFORM_LABEL[r.platform] || r.platform}: {r.ok ? "published" : r.message || r.status}
              </div>
            ))}
          </div>
        )}
      </div>
    </article>
  );
}

export default function NotificationsPage() {
  useDocumentTitle("Inbox & Approvals");
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [banner, setBanner] = useState(null);
  const [busyId, setBusyId] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { resp, data: d, ok } = await apiGet("/api/notifications", { cache: "no-store" });
      if (!ok) {
        setBanner({ message: apiError(resp, d, "Could not load your inbox."), kind: "error" });
        return;
      }
      setData(d);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function decideApproval(item, approve, note) {
    setBusyId(`a${item.id}`);
    setBanner(null);
    try {
      const { resp, data: d, ok } = await apiPost(`/api/approvals/${item.id}/decide`, { approve, note });
      if (!ok) {
        setBanner({ message: apiError(resp, d, "Could not save your decision."), kind: "error" });
        return;
      }
      const msg = !approve
        ? "Rejected. The team has been told."
        : d.status === "published"
          ? "Approved and published."
          : `Approved. ${(d.result?.results || []).map((r) => r.message).filter(Boolean).join(" ") || "The team will publish it."}`;
      setBanner({ message: msg, kind: approve ? "ok" : "info" });
      await load();
    } finally {
      setBusyId(null);
    }
  }

  async function decideAccess(req, approve) {
    setBusyId(`d${req.id}`);
    try {
      const { resp, data: d, ok } = await apiPost(`/api/data-access/${req.id}/decide`, { approve, hours: 24 });
      if (!ok) {
        setBanner({ message: apiError(resp, d, "Could not save your answer."), kind: "error" });
        return;
      }
      setBanner({ message: approve ? "Access granted for 24 hours." : "Access denied.", kind: "ok" });
      await load();
    } finally {
      setBusyId(null);
    }
  }

  async function markAllRead() {
    await apiPost("/api/notifications/read", { ids: [] });
    await load();
  }

  const approvals = data?.approvals || [];
  const pendingApprovals = approvals.filter((a) => a.status === "pending");
  const pastApprovals = approvals.filter((a) => a.status !== "pending").slice(0, 8);
  const accessPending = (data?.data_access || []).filter((r) => r.status === "pending");

  return (
    <>
      <header className={PAGE_HEAD_CLS}>
        <div>
          <h1 className="m-0">Inbox & Approvals</h1>
          <p className="m-0 text-side-muted text-[0.8125rem]">
            Posts waiting for your approval, plan updates and access requests from the Taslim team.
          </p>
        </div>
        {data?.unread ? (
          <button type="button" onClick={markAllRead} className="text-side-ink text-xs font-semibold bg-white/5 border border-side-line rounded-[7px] px-3 py-1">
            Mark all as read
          </button>
        ) : null}
      </header>
      <FlashBanner flash={banner} />

      {loading && !data ? (
        <p className={HINT_CLS}>
          <span className={SPINNER_CLS} aria-hidden="true" /> Loading…
        </p>
      ) : (
        <div className="grid gap-6">
          <section>
            <h2 className={SECTION_TITLE_CLS}>
              Waiting for your approval {pendingApprovals.length ? `(${pendingApprovals.length})` : ""}
            </h2>
            {pendingApprovals.length === 0 ? (
              <div className={`${PANEL_CLS} flex items-center gap-3`}>
                <UiIcon name="check" size={18} />
                <span className={HINT_CLS}>You're all caught up. Nothing is waiting for your approval.</span>
              </div>
            ) : (
              <div className="grid gap-4">
                {pendingApprovals.map((a) => (
                  <ApprovalCard key={a.id} item={a} busy={busyId === `a${a.id}`} onDecide={decideApproval} />
                ))}
              </div>
            )}
          </section>

          {accessPending.length > 0 && (
            <section>
              <h2 className={SECTION_TITLE_CLS}>Access requests</h2>
              <div className="grid gap-3">
                {accessPending.map((r) => (
                  <div key={r.id} className={`${PANEL_CLS} flex flex-wrap items-center justify-between gap-3`}>
                    <div className="flex items-start gap-3 min-w-0">
                      <span className="grid place-items-center w-9 h-9 rounded-full bg-warn-soft text-warn shrink-0">
                        <UiIcon name="lock" size={16} />
                      </span>
                      <div className="min-w-0">
                        <p className="m-0 font-semibold">{r.admin_name || "Taslim admin"} asked to view your confidential data</p>
                        <p className={`${HINT_CLS} m-0`}>
                          Connected accounts and unpublished drafts · Reason: {r.reason || "support"} · {when(r.created_at)}
                        </p>
                      </div>
                    </div>
                    <div className="flex gap-2">
                      <button type="button" className={BTN_PRIMARY} disabled={busyId === `d${r.id}`} onClick={() => decideAccess(r, true)}>
                        Allow for 24 hours
                      </button>
                      <button type="button" className={BTN_GHOST} disabled={busyId === `d${r.id}`} onClick={() => decideAccess(r, false)}>
                        Deny
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section>
            <h2 className={SECTION_TITLE_CLS}>Activity</h2>
            <div className={`${PANEL_CLS} p-0 overflow-hidden`}>
              {(data?.notifications || []).length === 0 ? (
                <p className={`${HINT_CLS} p-5 m-0`}>No notifications yet.</p>
              ) : (
                <ul className="m-0 p-0 list-none divide-y divide-[var(--line)]">
                  {data.notifications.map((n) => (
                    <li key={n.id} className={`flex items-start gap-3 px-5 py-3.5 ${n.is_read ? "" : "bg-brand-soft/60"}`}>
                      <span className="grid place-items-center w-8 h-8 rounded-full border border-brand-line bg-surface shrink-0 text-brand-text">
                        <UiIcon name={KIND_ICON[n.kind] || "bell"} size={14} />
                      </span>
                      <div className="min-w-0 flex-1">
                        <p className="m-0 font-semibold text-[0.9375rem]">
                          {n.title} {!n.is_read && <span className="ml-1 inline-block w-2 h-2 rounded-full bg-accent align-middle" />}
                        </p>
                        {n.message ? <p className={`${HINT_CLS} m-0`}>{n.message}</p> : null}
                      </div>
                      <span className={`${HINT_CLS} whitespace-nowrap`}>{when(n.created_at)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          {pastApprovals.length > 0 && (
            <section>
              <h2 className={SECTION_TITLE_CLS}>Recent decisions</h2>
              <div className="grid gap-4">
                {pastApprovals.map((a) => (
                  <ApprovalCard key={a.id} item={a} busy={false} onDecide={() => {}} />
                ))}
              </div>
            </section>
          )}
          <p className={HINT_CLS}>
            Your plan and two-step verification are in <Link to="/profile#plan">Settings</Link>.
          </p>
        </div>
      )}
    </>
  );
}

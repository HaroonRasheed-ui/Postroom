import React, { useCallback, useEffect, useState } from "react";
import { apiError, apiGet, apiPatch, apiPost } from "../api/client";
import FlashBanner from "../components/FlashBanner";
import { useAuth } from "../context/AuthContext";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import { BTN_GHOST, BTN_PRIMARY, CARD_CLS, SPINNER_CLS } from "../ui/classes";

export default function AdminDashboardPage() {
  useDocumentTitle("Admin Console");
  const { flash, showFlash, clearFlash, isSuperAdmin } = useAuth();
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState("users");
  const [overview, setOverview] = useState(null);
  const [users, setUsers] = useState([]);
  const [packages, setPackages] = useState([]);
  const [auditLogs, setAuditLogs] = useState([]);
  const [usageEvents, setUsageEvents] = useState([]);
  const [notifications, setNotifications] = useState([]);
  const [workerStatus, setWorkerStatus] = useState(null);
  const [workerBusy, setWorkerBusy] = useState(false);

  const [showCreate, setShowCreate] = useState(false);
  const [newUser, setNewUser] = useState({
    email: "",
    username: "",
    contact_number: "",
    password: "",
    company_name: "",
    account_type: "company",
    free_generation_enabled: false,
    package_id: "",
  });

  const [subModalUser, setSubModalUser] = useState(null);
  const [subForm, setSubForm] = useState({ package_id: "", duration_days: "", note: "" });
  const [companyDataModal, setCompanyDataModal] = useState(null);
  const [editingCompany, setEditingCompany] = useState(false);
  const [editCompanyForm, setEditCompanyForm] = useState({});
  const [savingCompany, setSavingCompany] = useState(false);
  const [rbacUsers, setRbacUsers] = useState([]);
  const [userContentModal, setUserContentModal] = useState(null);
  const [platformContent, setPlatformContent] = useState(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const reqs = [
        apiGet("/api/admin/overview"),
        apiGet("/api/admin/users"),
        apiGet("/api/admin/packages"),
        apiGet("/api/admin/audit-logs"),
        apiGet("/api/admin/usage"),
        apiGet("/api/admin/worker/status"),
        apiGet("/api/admin/notifications"),
        apiGet("/api/admin/rbac/users"),
      ];
      if (isSuperAdmin) {
        reqs.push(apiGet("/api/admin/platform-content"));
      }
      const [ov, us, pk, au, ug, wk, nf, ru, pc] = await Promise.all(reqs);
      if (ov.ok) setOverview(ov.data);
      if (us.ok) setUsers(us.data.users || []);
      if (pk.ok) setPackages(pk.data.packages || []);
      if (au.ok) setAuditLogs(au.data.logs || []);
      if (ug.ok) setUsageEvents(ug.data.events || []);
      if (wk.ok) setWorkerStatus(wk.data);
      if (nf.ok) setNotifications(nf.data.notifications || []);
      if (ru.ok) setRbacUsers(ru.data.users || []);
      if (pc?.ok) setPlatformContent(pc.data);
    } catch {
      showFlash("Failed to load admin console data.", "error");
    } finally {
      setLoading(false);
    }
  }, [showFlash, isSuperAdmin]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  async function handleAction(url, body = {}, okMsg = "Updated.") {
    clearFlash();
    const { resp, data, ok } = await apiPost(url, body);
    if (!ok) {
      showFlash(apiError(resp, data, "Action failed."), "error");
      return;
    }
    showFlash(okMsg, "ok");
    await loadAll();
  }

  async function handleCreateUser(e) {
    e.preventDefault();
    clearFlash();
    const payload = {
      ...newUser,
      package_id: newUser.package_id ? Number(newUser.package_id) : null,
    };
    const { resp, data, ok } = await apiPost("/api/admin/users", payload);
    if (!ok) {
      showFlash(apiError(resp, data, "Could not create user."), "error");
      return;
    }
    showFlash("User created.", "ok");
    setShowCreate(false);
    setNewUser({
      email: "",
      username: "",
      contact_number: "",
      password: "",
      company_name: "",
      account_type: "company",
      free_generation_enabled: false,
      package_id: "",
    });
    await loadAll();
  }

  async function handleAssignSubscription(e) {
    e.preventDefault();
    if (!subModalUser) return;
    await handleAction(
      `/api/admin/users/${subModalUser.id}/subscription`,
      {
        package_id: Number(subForm.package_id),
        duration_days: subForm.duration_days ? Number(subForm.duration_days) : null,
        note: subForm.note,
      },
      "Subscription assigned / renewed."
    );
    setSubModalUser(null);
  }

  async function handleUpdatePackage(pkg) {
    const days = window.prompt(`Duration days for ${pkg.name}:`, String(pkg.duration_days));
    if (days === null) return;
    const plats = window.prompt(`Max platforms for ${pkg.name}:`, String(pkg.max_platforms));
    if (plats === null) return;
    const { resp, data, ok } = await apiPatch(`/api/admin/packages/${pkg.id}`, {
      code: pkg.code,
      name: pkg.name,
      max_platforms: Number(plats),
      duration_days: Number(days),
      allow_free_generation: Boolean(pkg.allow_free_generation),
      allow_paid_ai: Boolean(pkg.allow_paid_ai),
      is_active: Boolean(pkg.is_active),
    });
    if (!ok) {
      showFlash(apiError(resp, data, "Failed to update package."), "error");
      return;
    }
    showFlash(`${pkg.name} updated.`, "ok");
    await loadAll();
  }

  async function handleToggleWorkerPause() {
    if (!workerStatus || workerBusy) return;
    setWorkerBusy(true);
    clearFlash();
    const endpoint = workerStatus.paused ? "/api/admin/worker/resume" : "/api/admin/worker/pause";
    try {
      const { resp, data, ok } = await apiPost(endpoint, {});
      if (!ok) {
        showFlash(apiError(resp, data, "Could not update video worker state."), "error");
        return;
      }
      setWorkerStatus(data);
      showFlash(data.paused ? "Video worker claims paused." : "Video worker claims resumed.", "ok");
      await loadAll();
    } catch {
      showFlash("Network error updating video worker state.", "error");
    } finally {
      setWorkerBusy(false);
    }
  }

  return (
    <div className="grid gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="m-0 mb-1 text-[11px] font-bold uppercase tracking-[0.14em] text-brand-text">
            {isSuperAdmin ? "Master Administration" : "Administration"}
          </p>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="m-0 font-display text-2xl font-bold tracking-[-0.02em] text-ink">
              {isSuperAdmin ? "Super Admin Console" : "Admin Console"}
            </h1>
            {isSuperAdmin && (
              <span className="rounded-full border border-amber-400/50 bg-amber-400/15 px-2.5 py-0.5 text-[11px] font-bold uppercase tracking-wider text-amber-600">
                Master Access
              </span>
            )}
          </div>
        </div>
        <button type="button" className={BTN_PRIMARY} onClick={() => setShowCreate((v) => !v)}>
          {showCreate ? "Close Form" : "+ Create User"}
        </button>
      </div>

      <FlashBanner flash={flash} onDismiss={clearFlash} />

      {overview && (
        <div className="grid grid-cols-5 gap-3 max-[900px]:grid-cols-2">
          {[
            { label: "Total Users", val: overview.total_users, cls: "card-cinematic-champagne border-t-[3px]! border-t-[#E8C878]!" },
            { label: "Pending Approvals", val: overview.pending_approvals, cls: "card-cinematic-bronze border-t-[3px]! border-t-[#80602F]!" },
            { label: "Active Licences", val: overview.active_subscriptions, cls: "card-cinematic-mocha border-t-[3px]! border-t-[#B87345]!" },
            { label: "Expiring <= 7d", val: overview.expiring_soon, cls: "card-cinematic-espresso border-t-[3px]! border-t-[#F8DFA0]!" },
            { label: "Suspended", val: overview.suspended_users, cls: "card-cinematic-chocolate border-t-[3px]! border-t-[#493020]!" },
          ].map((kpi) => (
            <div key={kpi.label} className={`card-luxury-base ${kpi.cls} p-3.5! shadow-card`}>
              <div className="text-xs font-semibold text-muted">{kpi.label}</div>
              <div className="mt-1 font-display text-2xl font-bold text-ink">{kpi.val}</div>
            </div>
          ))}
        </div>
      )}

      {workerStatus && (
        <div className={`card-luxury-base card-cinematic-ivory flex flex-wrap items-center justify-between gap-3 p-3.5! shadow-card`}>
          <div className="flex flex-wrap items-center gap-3">
            <span className="text-xs font-bold uppercase tracking-wider text-muted">Video Worker</span>
            <span
              className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                workerStatus.paused ? "bg-amber-100 text-amber-800" : "bg-emerald-100 text-emerald-800"
              }`}
            >
              {workerStatus.paused ? "Paused" : "Running"}
            </span>
            <span className="text-xs text-muted">
              Active: <strong className="text-ink">{workerStatus.active_count}</strong> · Queued:{" "}
              <strong className="text-ink">{workerStatus.queued_count}</strong>
            </span>
          </div>
          <button
            type="button"
            className={workerStatus.paused ? BTN_PRIMARY : BTN_GHOST}
            disabled={workerBusy}
            onClick={handleToggleWorkerPause}
          >
            {workerBusy ? "Updating…" : workerStatus.paused ? "Resume Worker" : "Pause New Claims"}
          </button>
        </div>
      )}

      {showCreate && (
        <form onSubmit={handleCreateUser} className={`${CARD_CLS} grid gap-3`}>
          <h2 className="m-0 text-base font-bold text-ink">Create User from Admin</h2>
          <div className="grid grid-cols-3 gap-3 max-[800px]:grid-cols-1">
            <input required type="email" placeholder="Email" value={newUser.email} onChange={(e) => setNewUser({ ...newUser, email: e.target.value })} />
            <input placeholder="Username" value={newUser.username} onChange={(e) => setNewUser({ ...newUser, username: e.target.value })} />
            <input placeholder="WhatsApp (+966...)" value={newUser.contact_number} onChange={(e) => setNewUser({ ...newUser, contact_number: e.target.value })} />
            <input required minLength={8} type="password" placeholder="Password (8+ chars)" value={newUser.password} onChange={(e) => setNewUser({ ...newUser, password: e.target.value })} />
            <input required placeholder="Name / Company Name" value={newUser.company_name} onChange={(e) => setNewUser({ ...newUser, company_name: e.target.value })} />
            <select value={newUser.account_type} onChange={(e) => setNewUser({ ...newUser, account_type: e.target.value })}>
              <option value="company">Company</option>
              <option value="individual">Individual</option>
            </select>
            <select value={newUser.package_id} onChange={(e) => setNewUser({ ...newUser, package_id: e.target.value })}>
              <option value="">No initial package</option>
              {packages.map((p) => (
                <option key={p.id} value={p.id}>{p.name} ({p.max_platforms} plat / {p.duration_days}d)</option>
              ))}
            </select>
            <label className="inline-flex items-center gap-2 text-sm font-medium text-ink">
              <input type="checkbox" checked={newUser.free_generation_enabled} onChange={(e) => setNewUser({ ...newUser, free_generation_enabled: e.target.checked })} />
              Enable Free Generation
            </label>
          </div>
          <div>
            <button type="submit" className={BTN_PRIMARY}>Create Approved User</button>
          </div>
        </form>
      )}

      {subModalUser && (
        <form onSubmit={handleAssignSubscription} className={`${CARD_CLS} grid gap-3 border-brand`}>
          <h2 className="m-0 text-base font-bold text-ink">
            Assign / Renew Licence — {subModalUser.company_name} ({subModalUser.email})
          </h2>
          <div className="grid grid-cols-3 gap-3 max-[800px]:grid-cols-1">
            <select required value={subForm.package_id} onChange={(e) => setSubForm({ ...subForm, package_id: e.target.value })}>
              <option value="">Select Package</option>
              {packages.map((p) => (
                <option key={p.id} value={p.id}>{p.name} ({p.max_platforms} platforms, {p.duration_days}d)</option>
              ))}
            </select>
            <input type="number" min={1} placeholder="Override days (optional)" value={subForm.duration_days} onChange={(e) => setSubForm({ ...subForm, duration_days: e.target.value })} />
            <input placeholder="Renewal note" value={subForm.note} onChange={(e) => setSubForm({ ...subForm, note: e.target.value })} />
          </div>
          <div className="flex gap-2">
            <button type="submit" className={BTN_PRIMARY}>Save Licence</button>
            <button type="button" className={BTN_GHOST} onClick={() => setSubModalUser(null)}>Cancel</button>
          </div>
        </form>
      )}

      <div className="flex flex-wrap gap-2">
        {[
          { id: "users", label: "Users & Licences" },
          ...(isSuperAdmin
            ? [
                {
                  id: "content",
                  label: `All Content & Posts (${
                    (platformContent?.summary?.total_video_jobs || 0) +
                    (platformContent?.summary?.total_publications || 0)
                  })`,
                },
              ]
            : []),
          { id: "rbac", label: `RBAC Users (${rbacUsers.length})` },
          {
            id: "notifications",
            label: `Notifications (${notifications.filter((n) => !n.is_read).length})`,
          },
          { id: "packages", label: "Packages" },
          { id: "usage", label: "AI Usage" },
          { id: "audit", label: "Audit Logs" },
        ].map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setTab(t.id)}
            className={`rounded-lg px-3.5 py-1.5 text-sm font-semibold ${
              tab === t.id ? "bg-brand text-brand-ink shadow-sm" : "bg-surface border border-line text-muted hover:text-ink hover:bg-surface-2"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {loading ? (
        <div className="flex items-center gap-2 text-sm text-muted py-6">
          <span className={SPINNER_CLS} /> Loading admin data…
        </div>
      ) : tab === "content" && isSuperAdmin ? (
        <div className="grid gap-4">
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
            {[
              { label: "Video Jobs", val: platformContent?.summary?.total_video_jobs ?? 0 },
              { label: "Drafts", val: platformContent?.summary?.total_drafts ?? 0 },
              { label: "Total Posts", val: platformContent?.summary?.total_publications ?? 0 },
              { label: "Published", val: platformContent?.summary?.published_count ?? 0 },
              { label: "Failed", val: platformContent?.summary?.failed_count ?? 0 },
            ].map((k) => (
              <div key={k.label} className={`${CARD_CLS} p-3`}>
                <div className="text-[11px] font-semibold uppercase tracking-wider text-muted">{k.label}</div>
                <div className="text-xl font-bold text-ink mt-0.5">{k.val}</div>
              </div>
            ))}
          </div>

          <div className={`${CARD_CLS} overflow-x-auto`}>
            <h3 className="m-0 mb-3 text-sm font-bold text-ink">All Platform Publications</h3>
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-line text-muted">
                  <th className="py-2 pr-3">User / Company</th>
                  <th className="py-2 pr-3">Platform</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Post / Caption / Error</th>
                  <th className="py-2">Date</th>
                </tr>
              </thead>
              <tbody>
                {(platformContent?.publications || []).map((p, idx) => (
                  <tr key={`${p.source}-${p.id}-${idx}`} className="border-b border-line/60">
                    <td className="py-2 pr-3">
                      <div className="font-semibold text-ink">{p.company_name || `Company #${p.company_id}`}</div>
                      <div className="text-muted">{p.company_email}</div>
                    </td>
                    <td className="py-2 pr-3 uppercase font-semibold">{p.platform}</td>
                    <td className="py-2 pr-3">
                      <span
                        className={`rounded-full px-2 py-0.5 font-semibold ${
                          String(p.status).toUpperCase().includes("PUBLISHED")
                            ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                            : String(p.status).toUpperCase() === "FAILED"
                              ? "bg-red-500/15 text-red-700 dark:text-red-300"
                              : "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                        }`}
                      >
                        {p.status}
                      </span>
                    </td>
                    <td className="py-2 pr-3 max-w-md">
                      {p.caption && <div className="truncate text-ink">{p.caption}</div>}
                      {p.platform_post_url && (
                        <a href={p.platform_post_url} target="_blank" rel="noopener noreferrer" className="text-brand underline break-all">
                          {p.platform_post_url}
                        </a>
                      )}
                      {p.error_message && <div className="text-red-600 dark:text-red-400">{p.error_message}</div>}
                    </td>
                    <td className="py-2 text-muted">{String(p.published_at || p.created_at || "").slice(0, 19)}</td>
                  </tr>
                ))}
                {(platformContent?.publications || []).length === 0 && (
                  <tr>
                    <td colSpan={5} className="py-4 text-center text-muted">No publications recorded yet.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>

          <div className={`${CARD_CLS} overflow-x-auto`}>
            <h3 className="m-0 mb-3 text-sm font-bold text-ink">All Generated Videos</h3>
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-line text-muted">
                  <th className="py-2 pr-3">ID</th>
                  <th className="py-2 pr-3">User / Company</th>
                  <th className="py-2 pr-3">Platform</th>
                  <th className="py-2 pr-3">Mode / Provider</th>
                  <th className="py-2 pr-3">Prompt / Caption</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2">Created</th>
                </tr>
              </thead>
              <tbody>
                {(platformContent?.video_jobs || []).map((v) => (
                  <tr key={v.id} className="border-b border-line/60">
                    <td className="py-2 pr-3 font-mono">#{v.id}</td>
                    <td className="py-2 pr-3">
                      <div className="font-semibold text-ink">{v.company_name || `Company #${v.company_id}`}</div>
                      <div className="text-muted">{v.company_email}</div>
                    </td>
                    <td className="py-2 pr-3 uppercase font-semibold">{v.target_platform}</td>
                    <td className="py-2 pr-3">{v.video_mode} · {v.provider}</td>
                    <td className="py-2 pr-3 max-w-sm truncate">{v.caption || v.prompt || "—"}</td>
                    <td className="py-2 pr-3 font-semibold">{v.status}</td>
                    <td className="py-2 text-muted">{String(v.created_at || "").slice(0, 19)}</td>
                  </tr>
                ))}
                {(platformContent?.video_jobs || []).length === 0 && (
                  <tr>
                    <td colSpan={7} className="py-4 text-center text-muted">No video jobs recorded yet.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : tab === "users" ? (
        <div className={`${CARD_CLS} overflow-x-auto`}>
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-line text-muted">
                <th className="py-2 pr-3">ID / User</th>
                <th className="py-2 pr-3">Type</th>
                <th className="py-2 pr-3">Status</th>
                <th className="py-2 pr-3">Free Gen</th>
                <th className="py-2 pr-3">Package / Platforms</th>
                <th className="py-2 pr-3">Licence Expiry</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => {
                const sub = u.subscription || {};
                return (
                  <tr key={u.id} className="border-b border-line/60">
                    <td className="py-2.5 pr-3">
                      <div className="flex flex-wrap items-center gap-1.5 font-semibold text-ink">
                        <span>#{u.id} {u.company_name}</span>
                        {u.is_super_admin ? (
                          <span className="rounded-full bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-bold uppercase text-amber-600">
                            Super Admin
                          </span>
                        ) : u.is_admin ? (
                          <span className="rounded-full bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-bold uppercase text-emerald-600">
                            Admin
                          </span>
                        ) : null}
                      </div>
                      <div className="text-muted">{u.email} {u.username ? `(@${u.username})` : ""}</div>
                    </td>
                    <td className="py-2.5 pr-3 capitalize">{u.account_type || "company"}</td>
                    <td className="py-2.5 pr-3">
                      <span className="rounded-full bg-surface-2 px-2 py-0.5 font-semibold">{u.approval_status}</span>
                    </td>
                    <td className="py-2.5 pr-3">
                      <button
                        type="button"
                        onClick={() => handleAction(`/api/admin/users/${u.id}/free-generation`, { enabled: !u.free_generation_enabled }, "Free generation updated.")}
                        className={`rounded px-2 py-0.5 font-semibold ${u.free_generation_enabled ? "bg-emerald-100 text-emerald-800" : "bg-slate-200 text-slate-700"}`}
                      >
                        {u.free_generation_enabled ? "Enabled" : "Disabled"}
                      </button>
                    </td>
                    <td className="py-2.5 pr-3">
                      {sub.package_name ? `${sub.package_name} (${sub.connected_platform_count}/${sub.max_platforms})` : `None (${sub.connected_platform_count || 0})`}
                    </td>
                    <td className="py-2.5 pr-3">
                      {sub.has_subscription ? `${sub.status} (${sub.days_remaining}d left)` : "—"}
                    </td>
                    <td className="py-2.5 flex flex-wrap gap-1.5">
                      {u.approval_status === "pending_approval" && (
                        <>
                          <button type="button" className="rounded bg-emerald-600 px-2 py-1 text-white font-semibold" onClick={() => handleAction(`/api/admin/users/${u.id}/approve`, {}, "User approved.")}>Approve</button>
                          <button type="button" className="rounded bg-rose-600 px-2 py-1 text-white font-semibold" onClick={() => handleAction(`/api/admin/users/${u.id}/reject`, { reason: "Rejected by Admin" }, "User rejected.")}>Reject</button>
                        </>
                      )}
                      {u.approval_status === "approved" && !u.is_super_admin && (isSuperAdmin || !u.is_admin) && (
                        <button type="button" className="rounded bg-amber-600 px-2 py-1 text-white font-semibold" onClick={() => handleAction(`/api/admin/users/${u.id}/suspend`, { reason: "Suspended by Admin" }, "User suspended.")}>Suspend</button>
                      )}
                      {u.approval_status === "suspended" && (
                        <button type="button" className="rounded bg-emerald-600 px-2 py-1 text-white font-semibold" onClick={() => handleAction(`/api/admin/users/${u.id}/reactivate`, {}, "User reactivated.")}>Reactivate</button>
                      )}
                      {isSuperAdmin && !u.is_super_admin && (
                        <button
                          type="button"
                          className="rounded border border-brand-line px-2 py-1 font-semibold text-brand-text hover:bg-brand-soft"
                          onClick={() =>
                            handleAction(
                              `/api/admin/users/${u.id}/admin-role`,
                              { is_admin: !u.is_admin },
                              u.is_admin ? "Admin role removed." : "Promoted to Admin."
                            )
                          }
                        >
                          {u.is_admin ? "Remove Admin" : "Make Admin"}
                        </button>
                      )}
                      <button
                        type="button"
                        className="rounded border border-line px-2 py-1 font-semibold text-ink hover:bg-surface-2"
                        onClick={() => {
                          setSubModalUser(u);
                          setSubForm({ package_id: String(sub.package_id || packages[0]?.id || ""), duration_days: "", note: "" });
                        }}
                      >
                        Licence / Renew
                      </button>
                      {isSuperAdmin && (
                        <>
                          <button
                            type="button"
                            className="rounded border border-line px-2 py-1 font-semibold text-ink hover:bg-surface-2"
                            onClick={async () => {
                              const res = await apiGet(`/api/admin/companies/${u.id}/data`);
                              if (res.ok) {
                                setCompanyDataModal(res.data);
                                setEditingCompany(false);
                                setEditCompanyForm({
                                  company_name: res.data.profile?.company_name || "",
                                  username: res.data.profile?.username || "",
                                  contact_number: res.data.profile?.contact_number || "",
                                  website: res.data.profile?.website || "",
                                  what_they_do: res.data.profile?.what_they_do || "",
                                  audience: res.data.profile?.audience || "",
                                  offer: res.data.profile?.offer || "",
                                  proof: res.data.profile?.proof || "",
                                  voice: res.data.profile?.voice || "",
                                  brand_colors: res.data.profile?.brand_colors || "#0B2436",
                                  free_generation_enabled: Boolean(res.data.profile?.free_generation_enabled),
                                });
                              } else {
                                setBanner({
                                  message: apiError(res.resp, res.data, "Could not load company data."),
                                  kind: "error",
                                });
                              }
                            }}
                          >
                            View Data
                          </button>
                          <button
                            type="button"
                            className="rounded border border-line px-2 py-1 font-semibold text-ink hover:bg-surface-2"
                            onClick={async () => {
                              const res = await apiPost(`/api/admin/impersonate/${u.id}`, {});
                              if (res.ok) window.location.assign("/dashboard");
                            }}
                          >
                            Impersonate
                          </button>
                        </>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : tab === "rbac" ? (
        <div className={`${CARD_CLS} overflow-x-auto`}>
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-line text-muted">
                <th className="py-2 pr-3">Email</th>
                <th className="py-2 pr-3">Role</th>
                <th className="py-2 pr-3">Company</th>
                <th className="py-2 pr-3">Active</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody>
              {rbacUsers.map((ru) => (
                <tr key={ru.id} className="border-b border-line/60">
                  <td className="py-2 pr-3">{ru.email}</td>
                  <td className="py-2 pr-3">{ru.role}</td>
                  <td className="py-2 pr-3">{ru.company_id ?? "Platform"}</td>
                  <td className="py-2 pr-3">{ru.is_active ? "Active" : "Inactive"}</td>
                  <td className="py-2 flex flex-wrap gap-1.5">
                    {isSuperAdmin && (
                      <button
                        type="button"
                        className="rounded border border-line px-2 py-1 font-semibold text-ink hover:bg-surface-2"
                        onClick={async () => {
                          const res = await apiGet(`/api/admin/users/${ru.id}/content`);
                          if (res.ok) setUserContentModal(res.data);
                        }}
                      >
                        User Content
                      </button>
                    )}
                    <button
                      type="button"
                      className="rounded border border-line px-2 py-1 font-semibold text-ink hover:bg-surface-2"
                      onClick={() =>
                        handleAction(
                          `/api/admin/rbac/users/${ru.id}/${ru.is_active ? "deactivate" : "activate"}`,
                          {},
                          ru.is_active ? "User deactivated." : "User activated."
                        )
                      }
                    >
                      {ru.is_active ? "Deactivate" : "Activate"}
                    </button>
                    <button
                      type="button"
                      className="rounded border border-line px-2 py-1 font-semibold text-ink hover:bg-surface-2"
                      onClick={() =>
                        handleAction(`/api/admin/rbac/users/${ru.id}/reset-password`, {}, "Temporary password reset issued.")
                      }
                    >
                      Force Reset
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : tab === "notifications" ? (
        <div className={`${CARD_CLS} grid gap-2`}>
          {notifications.length === 0 ? (
            <p className="m-0 text-sm text-muted">No admin notifications yet.</p>
          ) : (
            notifications.map((n) => (
              <div
                key={n.id}
                className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-xs ${
                  n.is_read ? "border-line bg-surface" : "border-amber-300 bg-amber-50/70"
                }`}
              >
                <div>
                  <div className="font-semibold text-ink">{n.message}</div>
                  <div className="text-muted">
                    {n.event_type} · Company #{n.company_id} · {String(n.created_at || "").slice(0, 19)}
                  </div>
                </div>
                {!n.is_read && (
                  <button
                    type="button"
                    className={BTN_GHOST}
                    onClick={() => handleAction(`/api/admin/notifications/${n.id}/read`, {}, "Marked as read.")}
                  >
                    Mark Read
                  </button>
                )}
              </div>
            ))
          )}
        </div>
      ) : tab === "packages" ? (
        <div className="grid grid-cols-3 gap-3 max-[800px]:grid-cols-1">
          {packages.map((p) => (
            <div key={p.id} className={`${CARD_CLS} grid gap-2`}>
              <div className="flex items-center justify-between">
                <h3 className="m-0 text-base font-bold text-ink">{p.name}</h3>
                <code className="text-xs text-muted">{p.code}</code>
              </div>
              <div className="text-sm text-muted">
                Max Platforms: <strong>{p.max_platforms}</strong> &middot; Duration: <strong>{p.duration_days} days</strong>
              </div>
              <div className="text-xs text-muted">
                Free Gen: {p.allow_free_generation ? "Yes" : "No"} &middot; Paid AI: {p.allow_paid_ai ? "Yes" : "No"}
              </div>
              {isSuperAdmin ? (
                <button type="button" className={BTN_GHOST} onClick={() => handleUpdatePackage(p)}>
                  Edit Quota / Duration
                </button>
              ) : (
                <span className="text-[11px] text-muted">Master settings editable by Super Admin only.</span>
              )}
            </div>
          ))}
        </div>
      ) : tab === "usage" ? (
        <div className={`${CARD_CLS} overflow-x-auto`}>
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-line text-muted">
                <th className="py-2 pr-3">Time</th>
                <th className="py-2 pr-3">Tenant</th>
                <th className="py-2 pr-3">Type</th>
                <th className="py-2 pr-3">Provider / Model</th>
                <th className="py-2">Est. Cost</th>
              </tr>
            </thead>
            <tbody>
              {usageEvents.map((ev) => (
                <tr key={ev.id} className="border-b border-line/60">
                  <td className="py-2 pr-3">{String(ev.created_at || "").slice(0, 19)}</td>
                  <td className="py-2 pr-3">{ev.company_name || `#${ev.company_id}`}</td>
                  <td className="py-2 pr-3">{ev.resource_type}</td>
                  <td className="py-2 pr-3">{ev.provider} {ev.model ? `(${ev.model})` : ""}</td>
                  <td className="py-2">${Number(ev.estimated_cost_usd || 0).toFixed(4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className={`${CARD_CLS} overflow-x-auto`}>
          <div className="flex items-center justify-end mb-2">
            <a
              href="/api/admin/audit-logs/export"
              className={BTN_GHOST}
            >
              Export Audit CSV
            </a>
          </div>
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-line text-muted">
                <th className="py-2 pr-3">Time</th>
                <th className="py-2 pr-3">Admin</th>
                <th className="py-2 pr-3">Action</th>
                <th className="py-2 pr-3">Target ID</th>
                <th className="py-2">After</th>
              </tr>
            </thead>
            <tbody>
              {auditLogs.map((l) => (
                <tr key={l.id} className="border-b border-line/60">
                  <td className="py-2 pr-3">{String(l.created_at || "").slice(0, 19)}</td>
                  <td className="py-2 pr-3">{l.actor_email || `#${l.actor_admin_id}`}</td>
                  <td className="py-2 pr-3 font-semibold">{l.action}</td>
                  <td className="py-2 pr-3">{l.target_company_id ?? "—"}</td>
                  <td className="py-2 font-mono text-[11px]">{l.after_json}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {companyDataModal && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md overflow-y-auto flex items-start justify-center p-4 sm:p-6"
          onClick={(e) => {
            if (e.target === e.currentTarget) setCompanyDataModal(null);
          }}
        >
          <div className="bg-[#faf3e6] dark:bg-[#19120e] border border-line rounded-2xl shadow-2xl max-w-5xl w-full my-4 max-h-[calc(100vh-3rem)] overflow-y-auto p-6 grid gap-5">
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-line pb-3">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="m-0 text-lg font-bold text-ink">
                    {companyDataModal.profile?.company_name}
                  </h3>
                  <span className="rounded-full px-2.5 py-0.5 text-[11px] font-semibold bg-emerald-500/15 text-emerald-700 dark:text-emerald-300">
                    {companyDataModal.profile?.approval_status || "approved"}
                  </span>
                  <span className="rounded-full px-2.5 py-0.5 text-[11px] font-semibold bg-surface-2 border border-line text-ink">
                    {companyDataModal.profile?.account_type || "company"}
                  </span>
                </div>
                <p className="m-0 mt-1 text-xs text-muted">
                  {companyDataModal.profile?.email}
                  {companyDataModal.profile?.username ? ` · @${companyDataModal.profile.username}` : ""}
                  {companyDataModal.profile?.created_at
                    ? ` · Registered ${String(companyDataModal.profile.created_at).slice(0, 19)}`
                    : ""}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  className={BTN_GHOST}
                  onClick={() => setEditingCompany((v) => !v)}
                >
                  {editingCompany ? "Cancel Edit" : "Edit Details"}
                </button>
                <button type="button" className={BTN_GHOST} onClick={() => setCompanyDataModal(null)}>
                  Close
                </button>
              </div>
            </div>

            {editingCompany && (
              <form
                className="rounded-xl border border-brand bg-surface-2 p-4 grid gap-3 text-xs"
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (savingCompany) return;
                  setSavingCompany(true);
                  clearFlash();
                  try {
                    const { resp, data, ok } = await apiPatch(
                      `/api/admin/users/${companyDataModal.profile.id}`,
                      editCompanyForm
                    );
                    if (!ok) {
                      showFlash(apiError(resp, data, "Could not update company details."), "error");
                      return;
                    }
                    const refreshed = await apiGet(`/api/admin/companies/${companyDataModal.profile.id}/data`);
                    if (refreshed.ok) setCompanyDataModal(refreshed.data);
                    setEditingCompany(false);
                    showFlash("Company & brand details updated.", "ok");
                    await loadAll();
                  } finally {
                    setSavingCompany(false);
                  }
                }}
              >
                <div className="font-bold text-ink text-sm">Edit Company &amp; Brand Details</div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <label>
                    Company Name
                    <input value={editCompanyForm.company_name || ""} onChange={(e) => setEditCompanyForm({ ...editCompanyForm, company_name: e.target.value })} />
                  </label>
                  <label>
                    Username
                    <input value={editCompanyForm.username || ""} onChange={(e) => setEditCompanyForm({ ...editCompanyForm, username: e.target.value })} />
                  </label>
                  <label>
                    Contact Number
                    <input value={editCompanyForm.contact_number || ""} onChange={(e) => setEditCompanyForm({ ...editCompanyForm, contact_number: e.target.value })} />
                  </label>
                  <label>
                    Website
                    <input value={editCompanyForm.website || ""} onChange={(e) => setEditCompanyForm({ ...editCompanyForm, website: e.target.value })} />
                  </label>
                  <label>
                    Brand Colors (hex)
                    <input value={editCompanyForm.brand_colors || ""} onChange={(e) => setEditCompanyForm({ ...editCompanyForm, brand_colors: e.target.value })} />
                  </label>
                  <label className="flex items-center gap-2 mt-4">
                    <input type="checkbox" checked={Boolean(editCompanyForm.free_generation_enabled)} onChange={(e) => setEditCompanyForm({ ...editCompanyForm, free_generation_enabled: e.target.checked })} />
                    <span>Free Generation Enabled</span>
                  </label>
                </div>
                <label>
                  What they do
                  <textarea rows={2} value={editCompanyForm.what_they_do || ""} onChange={(e) => setEditCompanyForm({ ...editCompanyForm, what_they_do: e.target.value })} />
                </label>
                <label>
                  Audience
                  <textarea rows={2} value={editCompanyForm.audience || ""} onChange={(e) => setEditCompanyForm({ ...editCompanyForm, audience: e.target.value })} />
                </label>
                <label>
                  Offer
                  <textarea rows={2} value={editCompanyForm.offer || ""} onChange={(e) => setEditCompanyForm({ ...editCompanyForm, offer: e.target.value })} />
                </label>
                <label>
                  Brand Voice
                  <textarea rows={2} value={editCompanyForm.voice || ""} onChange={(e) => setEditCompanyForm({ ...editCompanyForm, voice: e.target.value })} />
                </label>
                <div className="flex gap-2">
                  <button type="submit" className={BTN_PRIMARY} disabled={savingCompany}>
                    {savingCompany ? "Saving…" : "Save Changes"}
                  </button>
                </div>
              </form>
            )}

            <div className="grid grid-cols-2 sm:grid-cols-6 gap-2.5 text-xs">
              {[
                {
                  label: "Licence",
                  val: companyDataModal.subscription?.has_subscription
                    ? `${companyDataModal.subscription.status} (${companyDataModal.subscription.days_remaining}d)`
                    : "None",
                },
                { label: "Drafts", val: (companyDataModal.drafts || []).length },
                { label: "Videos", val: (companyDataModal.video_jobs || []).length },
                {
                  label: "Publications",
                  val:
                    (companyDataModal.publications || []).length +
                    (companyDataModal.video_publications || []).length,
                },
                { label: "Connected", val: (companyDataModal.connected_accounts || []).length },
                { label: "AI Usage", val: (companyDataModal.monthly_usage || []).length },
              ].map((k) => (
                <div key={k.label} className="rounded-xl border border-line bg-surface-2 p-2.5">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-muted">{k.label}</div>
                  <div className="text-sm font-bold text-ink mt-0.5">{k.val}</div>
                </div>
              ))}
            </div>

            <div className="rounded-xl border border-line bg-surface-2 p-4 grid gap-2 text-xs">
              <div className="font-bold text-ink text-sm">Registration &amp; Business Profile</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-1.5">
                <div><strong>Contact:</strong> {companyDataModal.profile?.contact_number || "—"}</div>
                <div><strong>Website:</strong> {companyDataModal.profile?.website || "—"}</div>
                <div><strong>What they do:</strong> {companyDataModal.profile?.what_they_do || "—"}</div>
                <div><strong>Audience:</strong> {companyDataModal.profile?.audience || "—"}</div>
                <div><strong>Offer:</strong> {companyDataModal.profile?.offer || "—"}</div>
                <div><strong>Voice:</strong> {companyDataModal.profile?.voice || "—"}</div>
                <div><strong>Brand Kit:</strong> {companyDataModal.brand_kit?.display_name || "Default"} ({companyDataModal.brand_kit?.primary_colour || companyDataModal.profile?.brand_colors || "—"})</div>
                <div><strong>Free Generation:</strong> {companyDataModal.profile?.free_generation_enabled ? "Enabled" : "Disabled"}</div>
              </div>
            </div>

            <div className="rounded-xl border border-line bg-surface-2 p-4 grid gap-2 text-xs">
              <div className="font-bold text-ink text-sm">Connected Social Accounts (Tokens Hidden)</div>
              {(companyDataModal.connected_accounts || []).length === 0 ? (
                <div className="text-muted">No social accounts connected.</div>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {(companyDataModal.connected_accounts || []).map((a, idx) => (
                    <div key={idx} className="rounded-lg border border-line bg-surface px-3 py-1.5">
                      <span className="font-semibold uppercase text-ink">{a.platform}</span>
                      {" · "}
                      <span>{a.account_name || a.account_id}</span>
                      {" · "}
                      <span className={a.status === "connected" ? "text-emerald-600 font-semibold" : "text-amber-600 font-semibold"}>
                        {a.status}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="rounded-xl border border-line bg-surface-2 p-4 grid gap-2 text-xs overflow-x-auto">
              <div className="font-bold text-ink text-sm">
                Generated Videos ({(companyDataModal.video_jobs || []).length}) &amp; Drafts ({(companyDataModal.drafts || []).length})
              </div>
              {(companyDataModal.video_jobs || []).length === 0 && (companyDataModal.drafts || []).length === 0 ? (
                <div className="text-muted">No videos or drafts generated yet.</div>
              ) : (
                <table className="w-full border-collapse text-left">
                  <thead>
                    <tr className="border-b border-line text-muted">
                      <th className="py-1.5 pr-3">Type</th>
                      <th className="py-1.5 pr-3">Platform</th>
                      <th className="py-1.5 pr-3">Prompt / Caption</th>
                      <th className="py-1.5 pr-3">Status</th>
                      <th className="py-1.5">Created</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(companyDataModal.video_jobs || []).map((v) => (
                      <tr key={`vj-${v.id}`} className="border-b border-line/50">
                        <td className="py-1.5 pr-3 font-semibold">Video #{v.id}</td>
                        <td className="py-1.5 pr-3 uppercase">{v.target_platform}</td>
                        <td className="py-1.5 pr-3 max-w-md truncate">{v.caption || v.prompt || "—"}</td>
                        <td className="py-1.5 pr-3 font-semibold">{v.status}</td>
                        <td className="py-1.5 text-muted">{String(v.created_at || "").slice(0, 19)}</td>
                      </tr>
                    ))}
                    {(companyDataModal.drafts || []).map((d) => (
                      <tr key={`dr-${d.id}`} className="border-b border-line/50">
                        <td className="py-1.5 pr-3 font-semibold">Draft #{d.id}</td>
                        <td className="py-1.5 pr-3 uppercase">{d.platform}</td>
                        <td className="py-1.5 pr-3 max-w-md truncate">{d.caption || d.topic || "—"}</td>
                        <td className="py-1.5 pr-3 font-semibold">{d.status}</td>
                        <td className="py-1.5 text-muted">{String(d.created_at || "").slice(0, 19)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <div className="rounded-xl border border-line bg-surface-2 p-4 grid gap-2 text-xs overflow-x-auto">
              <div className="font-bold text-ink text-sm">
                Publications ({(companyDataModal.publications || []).length + (companyDataModal.video_publications || []).length})
              </div>
              {(companyDataModal.publications || []).length === 0 && (companyDataModal.video_publications || []).length === 0 ? (
                <div className="text-muted">No publications recorded yet.</div>
              ) : (
                <table className="w-full border-collapse text-left">
                  <thead>
                    <tr className="border-b border-line text-muted">
                      <th className="py-1.5 pr-3">Platform</th>
                      <th className="py-1.5 pr-3">Status</th>
                      <th className="py-1.5 pr-3">Post URL / Error</th>
                      <th className="py-1.5">Date</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...(companyDataModal.publications || []), ...(companyDataModal.video_publications || [])].map((p, idx) => (
                      <tr key={`pub-${p.id}-${idx}`} className="border-b border-line/50">
                        <td className="py-1.5 pr-3 uppercase font-semibold">{p.platform}</td>
                        <td className="py-1.5 pr-3 font-semibold">{p.status}</td>
                        <td className="py-1.5 pr-3 max-w-md">
                          {p.platform_post_url && (
                            <a href={p.platform_post_url} target="_blank" rel="noopener noreferrer" className="text-brand underline break-all">
                              {p.platform_post_url}
                            </a>
                          )}
                          {p.error_message && <div className="text-red-600 dark:text-red-400">{p.error_message}</div>}
                          {!p.platform_post_url && !p.error_message && (p.platform_post_id || "—")}
                        </td>
                        <td className="py-1.5 text-muted">{String(p.published_at || p.created_at || "").slice(0, 19)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </div>
      )}
      {userContentModal && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md overflow-y-auto flex items-start justify-center p-4 sm:p-6"
          onClick={(e) => {
            if (e.target === e.currentTarget) setUserContentModal(null);
          }}
        >
          <div className="bg-[#faf3e6] dark:bg-[#19120e] border border-line rounded-2xl shadow-2xl max-w-3xl w-full my-4 max-h-[calc(100vh-3rem)] overflow-y-auto p-6 grid gap-3">
            <div className="flex items-center justify-between border-b border-line pb-2">
              <h3 className="m-0 text-base font-bold text-ink">
                User Content History: {userContentModal.user?.email}
              </h3>
              <button type="button" className={BTN_GHOST} onClick={() => setUserContentModal(null)}>
                Close
              </button>
            </div>
            <div className="text-xs grid gap-2">
              <div><strong>Drafts:</strong> {(userContentModal.drafts || []).length}</div>
              <div><strong>Video Jobs:</strong> {(userContentModal.video_jobs || []).length}</div>
              <div><strong>Content Items:</strong> {(userContentModal.content_items || []).length}</div>
              <div><strong>Publications:</strong> {(userContentModal.publications || []).length}</div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

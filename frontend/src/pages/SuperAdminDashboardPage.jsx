import { channelLabel, localTime } from "../lib/labels";
import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiGet } from "../api/client";
import FlashBanner from "../components/FlashBanner";
import { useAuth } from "../context/AuthContext";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import {
  BTN_GHOST,
  CARD_CLS,
  PAGE_HEAD_CLS,
  PAGE_HEAD_GHOST,
  PAGE_HEAD_PRIMARY,
  PANEL_CLS,
  SPINNER_CLS,
} from "../ui/classes";

const PLATFORMS = [
  { value: "all", label: "All Platforms" },
  { value: "linkedin", label: "LinkedIn" },
  { value: "facebook_page", label: "Facebook" },
  { value: "instagram_reels", label: "Instagram" },
  { value: "tiktok", label: "TikTok" },
  { value: "twitter_x", label: "X (Twitter)" },
];

const STATUS_BADGE = {
  published: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-300 border-emerald-500/30",
  generated: "bg-sky-500/15 text-sky-600 dark:text-sky-300 border-sky-500/30",
  draft: "bg-amber-500/15 text-amber-600 dark:text-amber-300 border-amber-500/30",
  scheduled: "bg-indigo-500/15 text-indigo-600 dark:text-indigo-300 border-indigo-500/30",
  failed: "bg-red-500/15 text-red-600 dark:text-red-300 border-red-500/30",
};

export default function SuperAdminDashboardPage() {
  useDocumentTitle("Super Admin Dashboard");
  const { flash } = useAuth();

  const [filters, setFilters] = useState({
    company_id: "",
    date_range: "30d",
    date_from: "",
    date_to: "",
    platform: "all",
    content_type: "all",
    status: "all",
    search: "",
    sort_by: "generated",
    sort_dir: "desc",
    page: 1,
    per_page: 8,
  });

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  // Individual Client Detail View state
  const [selectedClientId, setSelectedClientId] = useState(null);
  const [clientFilters, setClientFilters] = useState({
    date_range: "30d",
    date_from: "",
    date_to: "",
    platform: "all",
    content_type: "all",
    status: "all",
    page: 1,
  });
  const [clientDetail, setClientDetail] = useState(null);
  const [clientLoading, setClientLoading] = useState(false);

  const loadAnalytics = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const qs = new URLSearchParams();
      if (filters.company_id) qs.set("company_id", filters.company_id);
      qs.set("date_range", filters.date_range);
      if (filters.date_range === "custom") {
        if (filters.date_from) qs.set("date_from", filters.date_from);
        if (filters.date_to) qs.set("date_to", filters.date_to);
      }
      qs.set("platform", filters.platform);
      qs.set("content_type", filters.content_type);
      qs.set("status", filters.status);
      if (filters.search.trim()) qs.set("search", filters.search.trim());
      qs.set("sort_by", filters.sort_by);
      qs.set("sort_dir", filters.sort_dir);
      qs.set("page", String(filters.page));
      qs.set("per_page", String(filters.per_page));

      const { resp, data: json, ok } = await apiGet(`/api/admin/analytics?${qs.toString()}`, { cache: "no-store" });
      if (!ok) {
        setError(apiError(resp, json, "Failed to load Super Admin analytics."));
      } else {
        setData(json);
      }
    } catch {
      setError("Can't reach the server. Refresh to try again.");
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    loadAnalytics();
  }, [loadAnalytics]);

  const loadClientDetail = useCallback(async () => {
    if (!selectedClientId) return;
    setClientLoading(true);
    try {
      const qs = new URLSearchParams();
      qs.set("date_range", clientFilters.date_range);
      if (clientFilters.date_range === "custom") {
        if (clientFilters.date_from) qs.set("date_from", clientFilters.date_from);
        if (clientFilters.date_to) qs.set("date_to", clientFilters.date_to);
      }
      qs.set("platform", clientFilters.platform);
      qs.set("content_type", clientFilters.content_type);
      qs.set("status", clientFilters.status);
      qs.set("page", String(clientFilters.page));
      qs.set("per_page", "10");
      const { ok, data: json } = await apiGet(`/api/admin/clients/${selectedClientId}/analytics?${qs.toString()}`, { cache: "no-store" });
      if (ok) setClientDetail(json);
    } finally {
      setClientLoading(false);
    }
  }, [selectedClientId, clientFilters]);

  useEffect(() => {
    loadClientDetail();
  }, [loadClientDetail]);

  const ov = data?.overview || {};
  const timeline = data?.timeline || [];
  const platBreakdown = data?.platform_breakdown || [];
  const clients = data?.clients || [];
  const pagination = data?.pagination || { page: 1, total_pages: 1, total: 0 };
  const maxTimeline = Math.max(1, ...timeline.map((t) => Math.max(t.generated || 0, t.published || 0, t.failed || 0)));
  const maxPlat = Math.max(1, ...platBreakdown.map((p) => (p.generated || 0) + (p.published || 0) + (p.failed || 0)));

  function toggleSort(col) {
    setFilters((prev) => ({
      ...prev,
      page: 1,
      sort_by: col,
      sort_dir: prev.sort_by === col && prev.sort_dir === "desc" ? "asc" : "desc",
    }));
  }

  return (
    <div className="grid gap-4">
      <header className={PAGE_HEAD_CLS}>
        <div className="col-start-1 relative">
          <span className="text-[11px] font-bold uppercase tracking-wider text-accent-on-dark">Platform Administration</span>
          <h1 className="mb-0 text-side-ink">Super Admin Analytics</h1>
        </div>
        <div className="col-start-2 row-start-1 self-center flex flex-wrap gap-2 relative max-[720px]:col-start-1 max-[720px]:row-auto">
          <Link to="/admin" className={PAGE_HEAD_PRIMARY}>Manage Users &amp; Licences</Link>
          <Link to="/integrations" className={PAGE_HEAD_GHOST}>Platform Setup</Link>
        </div>
      </header>

      <FlashBanner flash={error ? { message: error, kind: "error" } : flash} />

      {/* Top Filter Toolbar */}
      <section className={`${PANEL_CLS} !p-3.5 grid gap-2.5`} aria-label="Super Admin Analytics Filters">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-[1.4fr_1fr_1fr_1fr_1fr_auto] gap-2 items-center text-xs">
          <select
            aria-label="Filter by client"
            value={filters.company_id}
            onChange={(e) => setFilters((p) => ({ ...p, company_id: e.target.value, page: 1 }))}
            className="w-full rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-ink"
          >
            <option value="">All Clients ({data?.client_options?.length || 0})</option>
            {(data?.client_options || []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.company_name} ({c.email})
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by date range"
            value={filters.date_range}
            onChange={(e) => setFilters((p) => ({ ...p, date_range: e.target.value, page: 1 }))}
            className="w-full rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-ink"
          >
            <option value="7d">Last 7 days</option>
            <option value="30d">Last 30 days</option>
            <option value="90d">Last 90 days</option>
            <option value="all">All time</option>
            <option value="custom">Custom range</option>
          </select>

          <select
            aria-label="Filter by platform"
            value={filters.platform}
            onChange={(e) => setFilters((p) => ({ ...p, platform: e.target.value, page: 1 }))}
            className="w-full rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-ink"
          >
            {PLATFORMS.map((pl) => (
              <option key={pl.value} value={pl.value}>{pl.label}</option>
            ))}
          </select>

          <select
            aria-label="Filter by content type"
            value={filters.content_type}
            onChange={(e) => setFilters((p) => ({ ...p, content_type: e.target.value, page: 1 }))}
            className="w-full rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-ink"
          >
            <option value="all">All Content Types</option>
            <option value="video">Videos</option>
            <option value="image">Image / Text Posts</option>
            <option value="draft">Drafts</option>
          </select>

          <select
            aria-label="Filter by publishing status"
            value={filters.status}
            onChange={(e) => setFilters((p) => ({ ...p, status: e.target.value, page: 1 }))}
            className="w-full rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-ink"
          >
            <option value="all">All Statuses</option>
            <option value="generated">Generated</option>
            <option value="draft">Draft</option>
            <option value="scheduled">Scheduled</option>
            <option value="published">Published</option>
            <option value="failed">Failed</option>
          </select>

          <button
            type="button"
            className={`${BTN_GHOST} min-h-8 px-3 py-1 text-xs`}
            onClick={() =>
              setFilters({
                company_id: "",
                date_range: "30d",
                date_from: "",
                date_to: "",
                platform: "all",
                content_type: "all",
                status: "all",
                search: "",
                sort_by: "generated",
                sort_dir: "desc",
                page: 1,
                per_page: 8,
              })
            }
          >
            Reset
          </button>
        </div>

        {filters.date_range === "custom" && (
          <div className="flex flex-wrap items-center gap-2 text-xs pt-1">
            <span className="text-muted font-semibold">From:</span>
            <input
              type="date"
              value={filters.date_from}
              onChange={(e) => setFilters((p) => ({ ...p, date_from: e.target.value, page: 1 }))}
              className="rounded-lg border border-line bg-surface-2 px-2.5 py-1 text-ink"
            />
            <span className="text-muted font-semibold">To:</span>
            <input
              type="date"
              value={filters.date_to}
              onChange={(e) => setFilters((p) => ({ ...p, date_to: e.target.value, page: 1 }))}
              className="rounded-lg border border-line bg-surface-2 px-2.5 py-1 text-ink"
            />
          </div>
        )}
      </section>

      {/* Compact KPI Row (8 metrics) */}
      <section className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-2">
        {[
          { label: "Total Clients", val: ov.total_clients ?? 0, sub: "Registered" },
          { label: "Active Clients", val: ov.active_clients ?? 0, sub: "Approved" },
          { label: "Generated", val: ov.total_generated ?? 0, sub: "Unique items" },
          { label: "Videos", val: ov.total_videos ?? 0, sub: "Video jobs" },
          { label: "Posts", val: ov.total_posts ?? 0, sub: "Image / text" },
          { label: "Published", val: ov.total_published ?? 0, sub: "Delivered" },
          { label: "Failed", val: ov.total_failed ?? 0, sub: "Errors" },
          { label: "Pending Drafts", val: ov.total_drafts ?? 0, sub: "Unpublished" },
        ].map((k) => (
          <div key={k.label} className={`${CARD_CLS} p-2.5`}>
            <div className="text-[10px] font-bold uppercase tracking-wider text-muted truncate">{k.label}</div>
            <div className="text-lg font-bold text-ink mt-0.5 tabular-nums">{k.val}</div>
            <div className="text-[10px] text-muted truncate">{k.sub}</div>
          </div>
        ))}
      </section>

      {/* Compact Analytics Charts */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-3.5">
        <div className={`${PANEL_CLS} !p-4 grid gap-3`}>
          <div className="flex items-center justify-between">
            <h2 className="m-0 text-sm font-bold text-ink">Content &amp; Publishing Activity</h2>
            <div className="flex items-center gap-3 text-[11px] text-muted">
              <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-brand" /> Generated</span>
              <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-emerald-500" /> Published</span>
              <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-red-500" /> Failed</span>
            </div>
          </div>
          {timeline.length === 0 ? (
            <div className="py-6 text-center text-xs text-muted">No activity in the selected range.</div>
          ) : (
            <div className="flex items-end gap-1.5 h-36 pt-2 overflow-x-auto">
              {timeline.slice(-20).map((t) => (
                <div key={t.date} className="flex-1 min-w-[18px] flex flex-col items-center gap-1" title={`${t.date}: ${t.generated} gen, ${t.published} pub, ${t.failed} fail`}>
                  <div className="w-full flex items-end justify-center gap-0.5 h-24">
                    <div className="w-2 rounded-t bg-brand/85" style={{ height: `${Math.max(4, Math.round((t.generated / maxTimeline) * 100))}%` }} />
                    <div className="w-2 rounded-t bg-emerald-500/85" style={{ height: `${Math.max(4, Math.round((t.published / maxTimeline) * 100))}%` }} />
                    {t.failed > 0 && (
                      <div className="w-2 rounded-t bg-red-500/85" style={{ height: `${Math.max(4, Math.round((t.failed / maxTimeline) * 100))}%` }} />
                    )}
                  </div>
                  <span className="text-[9px] text-muted tabular-nums">{t.date.slice(5)}</span>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className={`${PANEL_CLS} !p-4 grid gap-3`}>
          <h2 className="m-0 text-sm font-bold text-ink">Platform Distribution</h2>
          {platBreakdown.length === 0 ? (
            <div className="py-6 text-center text-xs text-muted">No platform activity matching filters.</div>
          ) : (
            <div className="grid gap-2.5">
              {platBreakdown.map((p) => {
                const total = (p.generated || 0) + (p.published || 0) + (p.failed || 0);
                const pct = Math.max(4, Math.round((total / maxPlat) * 100));
                return (
                  <div key={p.platform} className="grid gap-1 text-xs">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-ink">{channelLabel(p.platform)}</span>
                      <span className="text-muted tabular-nums">
                        {p.generated} gen · <span className="text-emerald-600 dark:text-emerald-400">{p.published} pub</span>
                        {p.failed > 0 ? <span className="text-red-500"> · {p.failed} fail</span> : null}
                      </span>
                    </div>
                    <div className="h-2 rounded-full bg-surface-2 overflow-hidden">
                      <div className="h-full rounded-full bg-brand transition-all duration-300" style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </section>

      {/* Client Performance Table */}
      <section className={`${PANEL_CLS} !p-4 grid gap-3`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="m-0 text-sm font-bold text-ink">Client Performance ({pagination.total})</h2>
          <input
            type="search"
            placeholder="Search client name or email..."
            value={filters.search}
            onChange={(e) => setFilters((p) => ({ ...p, search: e.target.value, page: 1 }))}
            className="w-64 max-w-full rounded-lg border border-line bg-surface-2 px-3 py-1.5 text-xs text-ink"
          />
        </div>

        {loading && !data ? (
          <div className="flex items-center gap-2 py-6 justify-center text-xs text-muted">
            <span className={SPINNER_CLS} /> Loading analytics…
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-line text-muted">
                  {[
                    { key: "company_name", label: "Client" },
                    { key: "generated", label: "Generated" },
                    { key: "videos", label: "Videos" },
                    { key: "posts", label: "Posts" },
                    { key: "published", label: "Published" },
                    { key: "drafts", label: "Drafts" },
                    { key: "failed", label: "Failed" },
                  ].map((col) => (
                    <th key={col.key} className="py-2 pr-3">
                      <button type="button" onClick={() => toggleSort(col.key)} className="font-semibold text-muted hover:text-ink bg-transparent p-0 border-0 cursor-pointer">
                        {col.label} {filters.sort_by === col.key ? (filters.sort_dir === "asc" ? "↑" : "↓") : ""}
                      </button>
                    </th>
                  ))}
                  <th className="py-2 pr-3">Platforms</th>
                  <th className="py-2 pr-3">
                    <button type="button" onClick={() => toggleSort("last_activity")} className="font-semibold text-muted hover:text-ink bg-transparent p-0 border-0 cursor-pointer">
                      Last Activity
                    </button>
                  </th>
                  <th className="py-2">Actions</th>
                </tr>
              </thead>
              <tbody>
                {clients.map((c) => (
                  <tr key={c.id} className="border-b border-line/60 hover:bg-surface-2/60 transition-colors">
                    <td className="py-2.5 pr-3">
                      <div className="font-semibold text-ink">{c.company_name}</div>
                      <div className="text-[11px] text-muted">{c.email}</div>
                    </td>
                    <td className="py-2.5 pr-3 font-semibold tabular-nums">{c.generated}</td>
                    <td className="py-2.5 pr-3 tabular-nums">{c.videos ?? 0}</td>
                    <td className="py-2.5 pr-3 tabular-nums">{c.posts ?? 0}</td>
                    <td className="py-2.5 pr-3 font-semibold text-emerald-600 dark:text-emerald-400 tabular-nums">{c.published}</td>
                    <td className="py-2.5 pr-3 tabular-nums">{c.drafts}</td>
                    <td className="py-2.5 pr-3 font-semibold text-red-600 dark:text-red-400 tabular-nums">{c.failed}</td>
                    <td className="py-2.5 pr-3">
                      <div className="flex flex-wrap gap-1">
                        {(c.platforms || []).map((pl) => (
                          <span key={pl} className="rounded bg-surface-2 border border-line px-1.5 py-0.5 text-[10px]">{channelLabel(pl)}</span>
                        ))}
                        {(c.platforms || []).length === 0 && <span className="text-muted">—</span>}
                      </div>
                    </td>
                    <td className="py-2.5 pr-3 text-muted tabular-nums">{c.last_activity ? localTime(c.last_activity) : "—"}</td>
                    <td className="py-2.5">
                      <button
                        type="button"
                        className="rounded-lg border border-line bg-surface-2 px-2.5 py-1 text-[11px] font-semibold text-ink hover:border-brand cursor-pointer"
                        onClick={() => {
                          setSelectedClientId(c.id);
                          setClientFilters((p) => ({ ...p, page: 1 }));
                        }}
                      >
                        View details
                      </button>
                    </td>
                  </tr>
                ))}
                {clients.length === 0 && (
                  <tr>
                    <td colSpan={8} className="py-6 text-center text-muted">No matching clients found.</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}

        {pagination.total_pages > 1 && (
          <div className="flex items-center justify-between pt-2 text-xs text-muted">
            <span>Page {pagination.page} of {pagination.total_pages}</span>
            <div className="flex gap-2">
              <button
                type="button"
                className={`${BTN_GHOST} min-h-7 px-2.5 py-1 text-xs`}
                disabled={pagination.page <= 1}
                onClick={() => setFilters((p) => ({ ...p, page: Math.max(1, p.page - 1) }))}
              >
                Prev
              </button>
              <button
                type="button"
                className={`${BTN_GHOST} min-h-7 px-2.5 py-1 text-xs`}
                disabled={pagination.page >= pagination.total_pages}
                onClick={() => setFilters((p) => ({ ...p, page: p.page + 1 }))}
              >
                Next
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Individual Client Detail Analytics Modal */}
      {selectedClientId && (
        <div
          className="fixed inset-0 z-50 bg-black/75 backdrop-blur-md overflow-y-auto flex items-start justify-center p-4 sm:p-6"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setSelectedClientId(null);
              setClientDetail(null);
            }
          }}
        >
          <div className="bg-[#faf3e6] dark:bg-[#19120e] border border-line rounded-2xl shadow-2xl max-w-5xl w-full my-4 max-h-[calc(100vh-3rem)] overflow-y-auto p-5 grid gap-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
              <div>
                <h2 className="m-0 text-lg font-bold text-ink">
                  {clientDetail?.client?.company_name || `Client #${selectedClientId}`}
                </h2>
                <div className="text-xs text-muted">
                  {clientDetail?.client?.email} · {clientDetail?.subscription?.has_subscription ? `Licence: ${clientDetail.subscription.status} (${clientDetail.subscription.days_remaining}d left)` : "No active licence"}
                </div>
              </div>
              <button
                type="button"
                className={BTN_GHOST}
                onClick={() => {
                  setSelectedClientId(null);
                  setClientDetail(null);
                }}
              >
                Close
              </button>
            </div>

            {/* Client Detail Filters */}
            <div className="grid grid-cols-1 sm:grid-cols-4 gap-2 text-xs">
              <select
                value={clientFilters.date_range}
                onChange={(e) => setClientFilters((p) => ({ ...p, date_range: e.target.value, page: 1 }))}
                className="rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-ink"
              >
                <option value="7d">Last 7 days</option>
                <option value="30d">Last 30 days</option>
                <option value="90d">Last 90 days</option>
                <option value="all">All time</option>
              </select>
              <select
                value={clientFilters.platform}
                onChange={(e) => setClientFilters((p) => ({ ...p, platform: e.target.value, page: 1 }))}
                className="rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-ink"
              >
                {PLATFORMS.map((pl) => (
                  <option key={pl.value} value={pl.value}>{pl.label}</option>
                ))}
              </select>
              <select
                value={clientFilters.content_type}
                onChange={(e) => setClientFilters((p) => ({ ...p, content_type: e.target.value, page: 1 }))}
                className="rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-ink"
              >
                <option value="all">All Types</option>
                <option value="video">Videos</option>
                <option value="image">Posts</option>
                <option value="draft">Drafts</option>
              </select>
              <select
                value={clientFilters.status}
                onChange={(e) => setClientFilters((p) => ({ ...p, status: e.target.value, page: 1 }))}
                className="rounded-lg border border-line bg-surface-2 px-2.5 py-1.5 text-ink"
              >
                <option value="all">All Statuses</option>
                <option value="generated">Generated</option>
                <option value="draft">Draft</option>
                <option value="published">Published</option>
                <option value="failed">Failed</option>
              </select>
            </div>

            {clientLoading && !clientDetail ? (
              <div className="py-8 text-center text-xs text-muted">Loading client analytics…</div>
            ) : clientDetail ? (
              <>
                <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-xs">
                  {[
                    { label: "Generated", val: clientDetail.summary?.total_generated ?? 0 },
                    { label: "Published", val: clientDetail.summary?.total_published ?? 0 },
                    { label: "Failed", val: clientDetail.summary?.total_failed ?? 0 },
                    { label: "Drafts", val: clientDetail.summary?.total_drafts ?? 0 },
                    { label: "Success Rate", val: `${clientDetail.summary?.success_rate ?? 0}%` },
                  ].map((s) => (
                    <div key={s.label} className="rounded-xl border border-line bg-surface-2 p-2.5">
                      <div className="text-[10px] font-bold uppercase text-muted">{s.label}</div>
                      <div className="text-base font-bold text-ink mt-0.5">{s.val}</div>
                    </div>
                  ))}
                </div>

                <div className="overflow-x-auto rounded-xl border border-line bg-surface-2 p-3">
                  <table className="w-full border-collapse text-left text-xs">
                    <thead>
                      <tr className="border-b border-line text-muted">
                        <th className="py-1.5 pr-3">Type</th>
                        <th className="py-1.5 pr-3">Platform</th>
                        <th className="py-1.5 pr-3">Status</th>
                        <th className="py-1.5 pr-3">Details / URL / Error</th>
                        <th className="py-1.5">Timestamp</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(clientDetail.items || []).map((it) => (
                        <tr key={it.uid} className="border-b border-line/50">
                          <td className="py-1.5 pr-3 uppercase font-semibold">{it.kind}</td>
                          <td className="py-1.5 pr-3">{channelLabel(it.platform)}</td>
                          <td className="py-1.5 pr-3">
                            <span className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${STATUS_BADGE[it.status] || ""}`}>
                              {it.status}
                            </span>
                            {it.deleted_by_user && (
                              <span className="ml-1.5 rounded-full border border-red-500/35 bg-red-500/15 px-2 py-0.5 text-[10px] font-semibold text-red-600 dark:text-red-300">
                                Deleted by user
                              </span>
                            )}
                          </td>
                          <td className="py-1.5 pr-3 max-w-md">
                            {it.title && <div className="truncate text-ink">{it.title}</div>}
                            {it.post_url && (
                              <a href={it.post_url} target="_blank" rel="noopener noreferrer" className="text-brand underline break-all">
                                {it.post_url}
                              </a>
                            )}
                            {it.error_message && <div className="text-red-500">{it.error_message}</div>}
                          </td>
                          <td className="py-1.5 text-muted tabular-nums">{localTime(it.published_at || it.created_at || "")}</td>
                        </tr>
                      ))}
                      {(clientDetail.items || []).length === 0 && (
                        <tr>
                          <td colSpan={5} className="py-4 text-center text-muted">No matching records for this client.</td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </>
            ) : null}
          </div>
        </div>
      )}
    </div>
  );
}

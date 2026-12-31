import React, { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiGet } from "../api/client";
import ContentPlanCard from "../components/ContentPlanCard";
import FlashBanner from "../components/FlashBanner";
import { PlatformIcon, UiIcon } from "../components/Icons";
import { useAuth } from "../context/AuthContext";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import SuperAdminDashboardPage from "./SuperAdminDashboardPage";
import {
  BTN_GHOST,
  HINT_CLS,
  PAGE_HEAD_CLS,
  PAGE_HEAD_GHOST,
  PAGE_HEAD_PRIMARY,
  PANEL_CLS,
  SECTION_TITLE_CLS,
} from "../ui/classes";

const PLATFORM_BAR_COLOR = {
  linkedin: "bg-[#0a66c2]",
  facebook_page: "bg-[#1877f2]",
  instagram_reels: "bg-[linear-gradient(180deg,#f58529_0%,#dd2a7b_55%,#8134af_100%)]",
  tiktok: "bg-[#111111] mono-edge",
  twitter_x: "bg-[#0f1419] mono-edge",
};

const PLATFORM_FILTERS = [
  { key: "all", label: "All Platforms" },
  { key: "linkedin", label: "LinkedIn" },
  { key: "facebook_page", label: "Facebook" },
  { key: "instagram_reels", label: "Instagram" },
  { key: "tiktok", label: "TikTok" },
  { key: "twitter_x", label: "X (Twitter)" },
];

const QUICK_CHANNELS = [
  { key: "linkedin", label: "LinkedIn" },
  { key: "instagram_reels", label: "Instagram" },
  { key: "facebook_page", label: "Facebook" },
  { key: "tiktok", label: "TikTok" },
  { key: "twitter_x", label: "X" },
];

export default function DashboardPage() {
  useDocumentTitle("Dashboard");
  const { flash, isSuperAdmin, company } = useAuth();
  if (isSuperAdmin) {
    return <SuperAdminDashboardPage />;
  }
  const [license, setLicense] = useState(null);
  const [inbox, setInbox] = useState(0);
  const hour = new Date().getHours();
  const greeting = hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening";
  useEffect(() => {
    apiGet("/api/me/license", { cache: "no-store" }).then(({ data, ok }) => ok && setLicense(data.license || data)).catch(() => {});
    apiGet("/api/notifications/unread-count", { cache: "no-store" })
      .then(({ data, ok }) => ok && setInbox((data.unread || 0) + (data.pending_approvals || 0)))
      .catch(() => {});
  }, []);
  const [data, setData] = useState(null);
  const [adminOverview, setAdminOverview] = useState(null);
  const [adminContent, setAdminContent] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [selectedPlatform, setSelectedPlatform] = useState("all");
  const [monthRange, setMonthRange] = useState(1);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const reqs = [apiGet("/api/dashboard", { cache: "no-store" })];
        if (isSuperAdmin) {
          reqs.push(apiGet("/api/admin/overview", { cache: "no-store" }));
          reqs.push(apiGet("/api/admin/platform-content", { cache: "no-store" }));
        }
        const [dashRes, ovRes, pcRes] = await Promise.all(reqs);
        if (!active) return;
        const { resp, data: json, ok } = dashRes;
        if (!ok) {
          setError(apiError(resp, json, "Could not load dashboard."));
        } else {
          setData(json);
        }
        if (ovRes?.ok) setAdminOverview(ovRes.data);
        if (pcRes?.ok) setAdminContent(pcRes.data);
      } catch {
        if (active) setError("Can't reach the server. Refresh to try again.");
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    return () => {
      active = false;
    };
  }, [isSuperAdmin]);

  const platformStats = useMemo(() => data?.platform_stats || [], [data]);
  const monthlyStats = useMemo(() => data?.monthly_stats || [], [data]);

  const totals = useMemo(() => {
    const totalCreated = platformStats.reduce((s, p) => s + (p.created_count || 0), 0);
    const totalUploaded = platformStats.reduce((s, p) => s + (p.uploaded_count || 0), 0);
    const connected = data?.connected_video_count || 0;
    return { totalCreated, totalUploaded, connected };
  }, [platformStats, data]);

  const maxGraphValue = useMemo(() => {
    const maxVal = platformStats.reduce(
      (m, p) => Math.max(m, p.created_count || 0, p.uploaded_count || 0),
      0
    );
    return Math.max(4, maxVal);
  }, [platformStats]);

  const monthlySeries = useMemo(() => {
    const slice = monthRange === 1 ? monthlyStats.slice(-1) : monthRange === 6 ? monthlyStats.slice(-6) : monthlyStats;
    return slice.map((m) => {
      if (selectedPlatform === "all") {
        return {
          ...m,
          uploaded: m.uploaded_count || 0,
          created: m.created_count || 0,
        };
      }
      const plat = m.by_platform?.[selectedPlatform] || {};
      return {
        ...m,
        uploaded: plat.uploaded_count || 0,
        created: plat.created_count || 0,
      };
    });
  }, [monthlyStats, monthRange, selectedPlatform]);

  const maxMonthlyValue = useMemo(() => {
    const maxVal = monthlySeries.reduce(
      (m, item) => Math.max(m, item.created, item.uploaded),
      0
    );
    return Math.max(4, maxVal);
  }, [monthlySeries]);

  const monthlyHighlights = useMemo(() => {
    const current = monthlySeries[monthlySeries.length - 1] || {
      full_label: "This Month",
      uploaded: 0,
      created: 0,
    };
    const previous = monthlySeries[monthlySeries.length - 2] || {
      full_label: "Last Month",
      uploaded: 0,
      created: 0,
    };
    const peak = monthlySeries.reduce(
      (best, cur) =>
        cur.uploaded + cur.created > best.uploaded + best.created ? cur : best,
      monthlySeries[0] || { full_label: "—", uploaded: 0, created: 0 }
    );
    const totalUploadedRange = monthlySeries.reduce((s, m) => s + m.uploaded, 0);
    const totalCreatedRange = monthlySeries.reduce((s, m) => s + m.created, 0);
    return { current, previous, peak, totalUploadedRange, totalCreatedRange };
  }, [monthlySeries]);

  const selectedPlatformLabel =
    PLATFORM_FILTERS.find((p) => p.key === selectedPlatform)?.label || "All Platforms";

  return (
    <>
      <header className="glass-head relative overflow-hidden rounded-[22px] text-white border border-white/15 shadow-[0_24px_50px_-28px_var(--sec)] p-[clamp(1.25rem,3vw,2rem)] mb-4 grid grid-cols-[minmax(0,1fr)_auto] max-[860px]:grid-cols-1 gap-5 items-center">
        <span aria-hidden="true" className="pointer-events-none absolute -right-16 -top-24 w-72 h-72 rounded-full border border-white/20" />
        <span aria-hidden="true" className="pointer-events-none absolute right-24 -bottom-28 w-64 h-64 rounded-full border border-white/10" />
        <div className="relative">
          <p className="m-0 text-[0.75rem] font-semibold uppercase tracking-[0.16em] text-white/75">{greeting}</p>
          <h1 className="m-0 mt-1 text-white font-bold tracking-tight text-[clamp(1.5rem,2.6vw,2.15rem)]">
            {company?.company_name || "Welcome back"}
          </h1>
          <p className="m-0 mt-1.5 text-white/85 max-w-[56ch]">
            Create on-brand posts and videos, send them for approval and publish to every channel from one place.
          </p>
          <div className="mt-4 flex flex-wrap gap-2">
            <Link to="/create?platform=linkedin" className={PAGE_HEAD_PRIMARY}>
              <UiIcon name="create" size={14} /> New image post
            </Link>
            <Link to="/create?platform=instagram_reels&format=video" className={PAGE_HEAD_GHOST}>
              <UiIcon name="video" size={14} /> New video
            </Link>
            <Link to="/history" className={PAGE_HEAD_GHOST}>
              <UiIcon name="history" size={14} /> History
            </Link>
          </div>
        </div>
        <div className="relative grid gap-2.5 min-w-[250px] max-[860px]:min-w-0">
          <div className="rounded-[16px] bg-white/12 border border-white/25 backdrop-blur-md px-4 py-3">
            <p className="m-0 text-[0.6875rem] uppercase tracking-[0.14em] text-white/70">Your plan</p>
            <p className="m-0 mt-0.5 text-[1.05rem] font-bold">
              {license?.has_license ? `${license.tier_label} · ${license.period_label}` : "No plan yet"}
            </p>
            <p className="m-0 text-[0.8125rem] text-white/80">
              {license?.has_license
                ? license.status === "active"
                  ? `${license.days_remaining} days left`
                  : license.status === "scheduled"
                    ? `Starts ${String(license.starts_at || "").slice(0, 10)}`
                    : "Expired · ask us to renew"
                : "Choose one in Settings"}
            </p>
            {license?.has_license && license.status === "active" && (
              <div className="mt-2 h-1.5 rounded-full bg-white/20 overflow-hidden">
                <div className="h-full rounded-full bg-white" style={{ width: `${Math.max(4, Math.min(100, (license.days_remaining / 365) * 100))}%` }} />
              </div>
            )}
          </div>
          <button type="button" onClick={() => window.dispatchEvent(new Event("postroom:open-notifications"))} className="text-left w-full rounded-[16px] bg-[#0b1020]/35 border border-white/20 backdrop-blur-md px-4 py-3 text-white hover:bg-[#0b1020]/45 transition-colors flex items-center justify-between gap-3">
            <span>
              <span className="block text-[0.6875rem] uppercase tracking-[0.14em] text-white/70">Notifications</span>
              <span className="block font-semibold">{inbox ? `${inbox} waiting for you` : "All caught up"}</span>
            </span>
            <UiIcon name="inbox" size={18} />
          </button>
        </div>
      </header>

      {(() => {
        const steps = [
          {
            done: Boolean(company?.what_they_do && company?.audience && company?.offer),
            title: "Tell us about your business",
            hint: "What you do, who you serve and your offer. Every caption is written from this.",
            to: "/profile",
            cta: "Open settings",
          },
          {
            done: Boolean(license?.has_license && license.status !== "expired"),
            title: "Choose a plan",
            hint: license?.has_license ? "Your plan is set." : "Start with the 10-day demo or pick a plan.",
            to: "/profile#plan",
            cta: "Choose plan",
          },
          {
            done: (data?.connected_video_count || 0) > 0,
            title: "Connect a social account",
            hint: "Sign in to LinkedIn, Instagram, Facebook, TikTok or X once. We never see your password.",
            to: "/accounts",
            cta: "Connect",
          },
          {
            done: platformStats.some((p) => (p.created_count || 0) > 0),
            title: "Create your first post",
            hint: "Type an idea (or leave it blank) and Taslim writes the caption and designs the image.",
            to: "/create?platform=linkedin",
            cta: "Create",
          },
        ];
        const doneCount = steps.filter((x) => x.done).length;
        if (doneCount === steps.length || !data) return null;
        return (
          <section className="mb-4 rounded-[18px] border border-line bg-surface backdrop-blur-[var(--glass-blur)] shadow-card p-4 grid gap-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="m-0 text-[1.05rem]">Getting started</h2>
                <p className="m-0 text-[0.8125rem] text-muted">Four quick steps and you're publishing. {doneCount} of {steps.length} done.</p>
              </div>
              <div className="h-2 w-48 rounded-full bg-sunken overflow-hidden" aria-hidden="true">
                <div className="h-full rounded-full" style={{ width: `${(doneCount / steps.length) * 100}%`, background: "linear-gradient(90deg,var(--sec),var(--sec-2))" }} />
              </div>
            </div>
            <ol className="list-none m-0 p-0 grid grid-cols-4 max-[1000px]:grid-cols-2 max-[560px]:grid-cols-1 gap-2.5">
              {steps.map((st, i) => (
                <li key={st.title} className={`rounded-[14px] border p-3 grid gap-1.5 content-start ${st.done ? "border-[color-mix(in_srgb,var(--ok)_35%,transparent)] bg-ok-soft" : "border-line bg-surface-2"}`}>
                  <span className="flex items-center gap-2">
                    <span className={`grid place-items-center w-6 h-6 rounded-full text-[0.75rem] font-bold ${st.done ? "bg-ok text-white" : "gold-fill border"}`}>
                      {st.done ? <UiIcon name="check" size={12} /> : i + 1}
                    </span>
                    <strong className="text-[0.875rem]">{st.title}</strong>
                  </span>
                  <span className="text-[0.75rem] text-muted leading-snug">{st.hint}</span>
                  {!st.done && (
                    <Link to={st.to} className="text-[0.8125rem] font-semibold no-underline text-brand-text hover:underline w-fit">
                      {st.cta} →
                    </Link>
                  )}
                </li>
              ))}
            </ol>
          </section>
        );
      })()}

      <section aria-label="Create for a channel" className="grid grid-cols-5 max-[1000px]:grid-cols-3 max-[600px]:grid-cols-2 gap-2.5 mb-4 stagger">
        {QUICK_CHANNELS.map((ch) => (
          <Link
            key={ch.key}
            to={`/create?platform=${ch.key}`}
            className="group no-underline spotlight relative overflow-hidden rounded-[16px] border border-line bg-surface backdrop-blur-[var(--glass-blur)] shadow-card px-3.5 py-3 flex items-center gap-3 hover:-translate-y-0.5 hover:border-brand-line transition-all"
          >
            <PlatformIcon platform={ch.key} size="md" />
            <span className="min-w-0">
              <span className="block text-[0.875rem] font-semibold text-ink truncate">{ch.label}</span>
              <span className="block text-[0.75rem] text-muted">Image or video</span>
            </span>
            <span aria-hidden="true" className="ml-auto text-muted group-hover:text-brand-text transition-transform group-hover:translate-x-0.5">→</span>
          </Link>
        ))}
      </section>

      {!isSuperAdmin && <ContentPlanCard />}

      {isSuperAdmin && adminOverview && (
        <section className={`${PANEL_CLS} mb-4 grid gap-3 border-brand/40`}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <span className="text-[11px] font-bold uppercase tracking-wider text-brand">Super Admin Overview</span>
              <h2 className={`${SECTION_TITLE_CLS} m-0`}>Platform-Wide Activity</h2>
            </div>
            <div className="flex flex-wrap gap-2">
              <Link to="/admin" className={BTN_GHOST}>Super Admin Console</Link>
              <Link to="/integrations" className={BTN_GHOST}>Platform Setup</Link>
            </div>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 text-xs">
            <div className="rounded-xl border border-line bg-surface-2 p-3">
              <div className="text-muted font-semibold uppercase text-[10px]">Total Users</div>
              <div className="text-xl font-bold text-ink mt-0.5">{adminOverview.total_users ?? 0}</div>
            </div>
            <div className="rounded-xl border border-line bg-surface-2 p-3">
              <div className="text-muted font-semibold uppercase text-[10px]">Active Licences</div>
              <div className="text-xl font-bold text-ink mt-0.5">{adminOverview.active_subscriptions ?? 0}</div>
            </div>
            <div className="rounded-xl border border-line bg-surface-2 p-3">
              <div className="text-muted font-semibold uppercase text-[10px]">Pending Approvals</div>
              <div className="text-xl font-bold text-ink mt-0.5">{adminOverview.pending_approvals ?? 0}</div>
            </div>
            <div className="rounded-xl border border-line bg-surface-2 p-3">
              <div className="text-muted font-semibold uppercase text-[10px]">Generated Videos</div>
              <div className="text-xl font-bold text-ink mt-0.5">{adminContent?.summary?.total_video_jobs ?? 0}</div>
            </div>
            <div className="rounded-xl border border-line bg-surface-2 p-3">
              <div className="text-muted font-semibold uppercase text-[10px]">Published Posts</div>
              <div className="text-xl font-bold text-ink mt-0.5">{adminContent?.summary?.published_count ?? 0}</div>
            </div>
          </div>
        </section>
      )}

      <FlashBanner flash={error ? { message: error, kind: "error" } : flash} />

      {loading && !data ? (
        <p className={`${HINT_CLS} text-shimmer`}>Loading dashboard…</p>
      ) : (
        <div className="grid gap-3.5 stagger">
          <div className="grid grid-cols-4 max-[1000px]:grid-cols-2 max-[560px]:grid-cols-1 gap-2.5 stagger">
            {[
              { label: "Published", value: totals.totalUploaded, icon: "upload", c: ["#6366f1", "#06b6d4"], hint: "Posts live on your channels" },
              { label: "Created", value: totals.totalCreated, icon: "create", c: ["#8b5cf6", "#ec4899"], hint: "Images and videos made" },
              { label: "Channels", value: `${totals.connected}/5`, icon: "accounts", c: ["#0ea5e9", "#14b8a6"], hint: "Connected accounts" },
              {
                label: "Publish rate",
                value: totals.totalCreated ? `${Math.round((totals.totalUploaded / totals.totalCreated) * 100)}%` : "0%",
                icon: "chart",
                c: ["#f59e0b", "#ef4444"],
                hint: "Created content that went live",
              },
            ].map((k) => (
              <div key={k.label} className="spotlight relative overflow-hidden rounded-[16px] border border-line bg-surface backdrop-blur-[var(--glass-blur)] shadow-card p-4 flex items-center gap-3.5">
                <span className="grid place-items-center w-11 h-11 rounded-[12px] text-white shrink-0" style={{ background: `linear-gradient(135deg, ${k.c[0]}, ${k.c[1]})`, boxShadow: `0 10px 20px -12px ${k.c[0]}` }}>
                  <UiIcon name={k.icon} size={18} />
                </span>
                <div className="min-w-0">
                  <span className="block text-[0.75rem] font-medium text-muted">{k.label}</span>
                  <strong className="block font-display text-[1.6rem] font-bold leading-none text-ink tabular-nums mt-1">{k.value}</strong>
                  <span className="block text-[0.6875rem] text-muted mt-1 truncate">{k.hint}</span>
                </div>
              </div>
            ))}
          </div>

          {/* Platform Uploads Graph */}
          <section className={`${PANEL_CLS} card-luxury-base card-cinematic-espresso !p-4`} aria-labelledby="graphTitle">
            <div className="flex flex-wrap items-center justify-between gap-2.5 mb-3">
              <div>
                <h2 className={`${SECTION_TITLE_CLS} m-0`} id="graphTitle">
                  Platform Uploads Graph
                </h2>
                <p className={`${HINT_CLS} m-0 mt-0.5`}>
                  Uploaded vs created posts across LinkedIn, Facebook, Instagram, TikTok &amp; X
                </p>
              </div>
              <div className="flex items-center gap-4 text-[0.75rem] font-medium text-ink-2">
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-3 rounded-[3px] bg-[linear-gradient(135deg,#0a66c2_0%,#1877f2_30%,#dd2a7b_60%,#111111_100%)] inline-block" />
                  Uploaded (platform colour)
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-3 rounded-[3px] bg-chart-created border border-chart-created-line inline-block" />
                  Created
                </span>
              </div>
            </div>

            {/* Bar Chart */}
            <div className="relative pt-2 pb-1">
              {/* Background horizontal reference lines */}
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-x-0 top-2 bottom-[3.25rem] flex flex-col justify-between"
              >
                {[0, 1, 2, 3].map((lineIdx) => (
                  <div key={lineIdx} className="w-full border-t border-dashed border-line" />
                ))}
              </div>

              <div className="relative z-[1] grid grid-cols-5 max-[720px]:grid-cols-2 max-[480px]:grid-cols-1 gap-2 items-end">
                {platformStats.map((stat, statIdx) => {
                  const uploadedPct = Math.round(
                    ((stat.uploaded_count || 0) / maxGraphValue) * 100
                  );
                  const createdPct = Math.round(
                    ((stat.created_count || 0) / maxGraphValue) * 100
                  );
                  const isActiveFilter = selectedPlatform === stat.key;

                  return (
                    <div
                      key={stat.key}
                      onClick={() =>
                        setSelectedPlatform((cur) => (cur === stat.key ? "all" : stat.key))
                      }
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setSelectedPlatform((cur) => (cur === stat.key ? "all" : stat.key));
                        }
                      }}
                      title={`Filter monthly graph by ${stat.display_name}`}
                      className={`group cursor-pointer rounded-[10px] border p-2 transition-all duration-150 ${
                        isActiveFilter
                          ? "border-brand bg-brand-soft/60 shadow-sm"
                          : "border-transparent hover:border-line hover:bg-surface-2"
                      }`}
                    >
                      {/* Bars stage */}
                      <div className="h-28 flex items-end justify-center gap-2 px-1.5 pb-1.5 border-b border-line">
                        {/* Uploaded bar */}
                        <div className="flex flex-col items-center justify-end h-full w-7">
                          <span className="text-[0.75rem] font-bold text-brand-text tabular-nums mb-1">
                            {stat.uploaded_count}
                          </span>
                          <div
                            className={`chart-bar w-full rounded-t-[6px] transition-all duration-300 ${
                              PLATFORM_BAR_COLOR[stat.key] || "bg-accent"
                            }`}
                            style={{
                              animationDelay: `${180 + statIdx * 90}ms`,
                              height: `${stat.uploaded_count > 0 ? Math.max(10, uploadedPct) : 4}%`,
                              opacity: stat.uploaded_count > 0 ? 1 : 0.25,
                            }}
                          />
                        </div>

                        {/* Created bar */}
                        <div className="flex flex-col items-center justify-end h-full w-7">
                          <span className="text-[0.75rem] font-semibold text-muted tabular-nums mb-1">
                            {stat.created_count}
                          </span>
                          <div
                            className="chart-bar w-full rounded-t-[6px] bg-chart-created border border-chart-created-line transition-all duration-300"
                            style={{
                              animationDelay: `${230 + statIdx * 90}ms`,
                              height: `${stat.created_count > 0 ? Math.max(10, createdPct) : 4}%`,
                            }}
                          />
                        </div>
                      </div>

                      {/* Platform Label */}
                      <div className="pt-2 flex items-center justify-center gap-1.5">
                        <PlatformIcon platform={stat.key} size="xs" />
                        <span className="font-display font-semibold text-[0.8125rem] text-ink truncate">
                          {stat.display_name}
                        </span>
                      </div>
                      <p className="m-0 mt-0.5 text-center text-[0.7rem] text-muted tabular-nums">
                        {stat.uploaded_count} uploaded · {stat.created_count} created
                      </p>
                    </div>
                  );
                })}
              </div>
            </div>
          </section>

          {/* Monthly Uploads & Activity Graph */}
          <section className={`${PANEL_CLS} card-luxury-base card-cinematic-ivory !p-4`} aria-labelledby="monthlyGraphTitle">
            <div className="flex flex-wrap items-center justify-between gap-2.5 mb-3">
              <div>
                <h2 className={`${SECTION_TITLE_CLS} m-0`} id="monthlyGraphTitle">
                  Monthly Uploads Graph
                </h2>
                <p className={`${HINT_CLS} m-0 mt-0.5`}>
                  Month-by-month uploaded vs created content for {selectedPlatformLabel}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div
                  className="inline-flex items-center gap-1 p-1 rounded-[9px] bg-surface-2 border border-line"
                  role="group"
                  aria-label="Select month range"
                >
                  {[1, 6, 12].map((rangeVal) => (
                    <button
                      key={rangeVal}
                      type="button"
                      aria-pressed={monthRange === rangeVal}
                      onClick={() => setMonthRange(rangeVal)}
                      className={`min-h-7 py-0.5 px-2.5 rounded-[6px] text-[0.75rem] transition-colors cursor-pointer ${
                        monthRange === rangeVal
                          ? "bg-brand text-brand-ink font-semibold shadow-sm"
                          : "bg-transparent text-ink-2 font-medium hover:text-brand-text"
                      }`}
                    >
                      {rangeVal === 1 ? "30 Days" : `${rangeVal} Months`}
                    </button>
                  ))}
                </div>
                <Link
                  to={
                    selectedPlatform === "all"
                      ? "/history"
                      : `/history?platform=${selectedPlatform}`
                  }
                  className={`${BTN_GHOST} min-h-8 py-1 px-3 text-[0.75rem]`}
                >
                  <UiIcon name="history" size={14} />
                  Content History
                </Link>
              </div>
            </div>

            {/* Platform Filter Pills + Quick Monthly Summary */}
            <div className="flex flex-wrap items-center justify-between gap-2.5 mb-3">
              <div
                className="flex flex-wrap gap-1.5 items-center"
                role="toolbar"
                aria-label="Filter monthly graph by platform"
              >
                {PLATFORM_FILTERS.map((f) => (
                  <button
                    key={f.key}
                    type="button"
                    aria-pressed={selectedPlatform === f.key}
                    onClick={() => setSelectedPlatform(f.key)}
                    className={`min-h-7 py-0.5 px-2.5 rounded-full border text-[0.75rem] transition-colors cursor-pointer ${
                      selectedPlatform === f.key
                        ? "bg-brand text-brand-ink border-brand font-semibold"
                        : "border-line-strong bg-surface text-ink-2 font-medium hover:border-brand-line hover:bg-brand-soft hover:text-brand-text"
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-4 text-[0.75rem] font-medium text-ink-2">
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-3 rounded-[3px] bg-chart-uploaded inline-block" />
                  Uploaded ({monthlyHighlights.totalUploadedRange})
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-3 h-3 rounded-[3px] bg-chart-created border border-chart-created-line inline-block" />
                  Created ({monthlyHighlights.totalCreatedRange})
                </span>
              </div>
            </div>

            {/* Monthly Bar Chart */}
            <div className="relative pt-2 pb-1">
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-x-0 top-2 bottom-9 flex flex-col justify-between"
              >
                {[0, 1, 2, 3].map((lineIdx) => (
                  <div key={lineIdx} className="w-full border-t border-dashed border-line" />
                ))}
              </div>

              <div
                className={`relative z-[1] grid gap-1.5 items-end ${
                  monthRange === 6
                    ? "grid-cols-6 max-[620px]:grid-cols-3"
                    : "grid-cols-12 max-[900px]:grid-cols-6 max-[520px]:grid-cols-4"
                }`}
              >
                {monthlySeries.map((m, mIdx) => {
                  const uploadedPct = Math.round((m.uploaded / maxMonthlyValue) * 100);
                  const createdPct = Math.round((m.created / maxMonthlyValue) * 100);
                  const isCurrent =
                    monthlySeries.length > 0 &&
                    m.month_key === monthlySeries[monthlySeries.length - 1].month_key;
                  return (
                    <div
                      key={m.month_key}
                      title={`${m.full_label}: ${m.uploaded} uploaded, ${m.created} created`}
                      className={`rounded-[10px] p-1.5 transition-colors ${
                        isCurrent ? "bg-brand-soft/60 border border-brand-line/60" : "hover:bg-surface-2"
                      }`}
                    >
                      <div className="h-28 flex items-end justify-center gap-1.5 px-1 pb-1.5 border-b border-line">
                        <div className="flex flex-col items-center justify-end h-full w-4 max-[620px]:w-3.5">
                          <span className="text-[0.6875rem] font-bold text-brand-text tabular-nums mb-0.5">
                            {m.uploaded}
                          </span>
                          <div
                            className="chart-bar w-full rounded-t-[4px] bg-chart-uploaded transition-all duration-300"
                            style={{
                              animationDelay: `${300 + mIdx * 55}ms`,
                              height: `${m.uploaded > 0 ? Math.max(10, uploadedPct) : 4}%`,
                              opacity: m.uploaded > 0 ? 1 : 0.25,
                            }}
                          />
                        </div>
                        <div className="flex flex-col items-center justify-end h-full w-4 max-[620px]:w-3.5">
                          <span className="text-[0.6875rem] font-semibold text-muted tabular-nums mb-0.5">
                            {m.created}
                          </span>
                          <div
                            className="chart-bar w-full rounded-t-[4px] bg-chart-created border border-chart-created-line transition-all duration-300"
                            style={{
                              animationDelay: `${340 + mIdx * 55}ms`,
                              height: `${m.created > 0 ? Math.max(10, createdPct) : 4}%`,
                            }}
                          />
                        </div>
                      </div>
                      <div className="pt-1.5 text-center">
                        <span
                          className={`block text-[0.75rem] tabular-nums ${
                            isCurrent ? "font-bold text-brand-text" : "font-medium text-ink-2"
                          }`}
                        >
                          {m.label}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Monthly Summary Strip */}
            <div className="grid grid-cols-3 max-[640px]:grid-cols-1 gap-2.5 mt-3 pt-3 border-t border-line">
              <div className="rounded-[10px] bg-surface-2 border border-line py-2 px-3 flex items-center justify-between gap-2">
                <span className="text-[0.75rem] text-muted">
                  This Month ({monthlyHighlights.current.label || "Now"})
                </span>
                <strong className="text-[0.8125rem] font-semibold text-brand-text tabular-nums">
                  {monthlyHighlights.current.uploaded} uploaded · {monthlyHighlights.current.created} created
                </strong>
              </div>
              <div className="rounded-[10px] bg-surface-2 border border-line py-2 px-3 flex items-center justify-between gap-2">
                <span className="text-[0.75rem] text-muted">
                  Last Month ({monthlyHighlights.previous.label || "Prev"})
                </span>
                <strong className="text-[0.8125rem] font-semibold text-ink tabular-nums">
                  {monthlyHighlights.previous.uploaded} uploaded · {monthlyHighlights.previous.created} created
                </strong>
              </div>
              <div className="rounded-[10px] bg-surface-2 border border-line py-2 px-3 flex items-center justify-between gap-2">
                <span className="text-[0.75rem] text-muted">Peak Month</span>
                <strong className="text-[0.8125rem] font-semibold text-ink tabular-nums">
                  {monthlyHighlights.peak.full_label} ({monthlyHighlights.peak.created} created · {monthlyHighlights.peak.uploaded} uploaded)
                </strong>
              </div>
            </div>
          </section>
        </div>
      )}
    </>
  );
}

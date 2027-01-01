import React, { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { apiDelete, apiError, apiGet } from "../api/client";
import FlashBanner from "../components/FlashBanner";
import { PlatformIcon, UiIcon } from "../components/Icons";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import {
  BTN_GHOST,
  BTN_PRIMARY,
  HINT_CLS,
  PAGE_HEAD_CLS,
  PAGE_HEAD_PRIMARY,
  PANEL_CLS,
  SECTION_TITLE_CLS,
  SPINNER_CLS,
  statusPillClass,
} from "../ui/classes";

const SOCIAL_PLATFORMS = [
  { key: "all", label: "All Platforms", subtitle: "Every channel", supportsImages: true },
  { key: "linkedin", label: "LinkedIn", subtitle: "Photos & Videos", supportsImages: true },
  { key: "facebook_page", label: "Facebook", subtitle: "Photos & Videos", supportsImages: true },
  { key: "instagram_reels", label: "Instagram", subtitle: "Photos & Videos", supportsImages: true },
  { key: "tiktok", label: "TikTok", subtitle: "Videos", supportsImages: true },
  { key: "twitter_x", label: "X (Twitter)", subtitle: "Photos & Videos", supportsImages: true },
];

// One list of statuses for the cards and the filter: the filter reads the same label the card shows.
const STATUS_FILTERS = [
  { key: "all", label: "All statuses" },
  { key: "ready", label: "Ready" },
  { key: "published", label: "Published" },
  { key: "failed", label: "Failed" },
  { key: "in_progress", label: "In progress" },
  { key: "expired", label: "Expired" },
];

function statusBucket(d) {
  const s = String(d.status_label || d.status || d.image_status || "").toLowerCase();
  if (s.includes("fail") || s.includes("error") || s.includes("not confirmed") || s.includes("cancel")) return "failed";
  if (s.includes("expired") || s.includes("deleted")) return "expired";
  if (s.includes("publishing")) return "in_progress";
  if (s.includes("published") || s.includes("uploaded") || s.includes("posted")) return "published";
  if (s.includes("ready") || s.includes("completed") || s.includes("generated")) return "ready";
  return "in_progress";
}

// The channel an image post was made for (older drafts have none saved: they were LinkedIn).
function imagePlatformKey(raw) {
  const p = String(raw || "").toLowerCase();
  if (p.includes("facebook")) return "facebook_page";
  if (p.includes("instagram")) return "instagram_reels";
  if (p.includes("tiktok")) return "tiktok";
  if (p === "x" || p.includes("twitter")) return "twitter_x";
  return "linkedin";
}

function platformLabel(key) {
  return (SOCIAL_PLATFORMS.find((p) => p.key === key) || {}).label || "LinkedIn";
}

const MEDIA_TABS = [
  { key: "all", label: "All" },
  { key: "image", label: "Photos" },
  { key: "video", label: "Videos" },
];

function videoModeLabel(mode) {
  if (mode === "animated") return "animated video";
  if (mode === "talking_avatar") return "presenter video";
  return "video";
}

function videoStatusTone(status) {
  if (status === "COMPLETED") return "ok";
  if (["FAILED", "EXPIRED", "CANCELLED"].includes(status)) return "err";
  return "warn";
}

const CARD_BTN_GHOST = `${BTN_GHOST} min-h-8 py-1 px-2.5 text-[0.75rem]`;
const CARD_BTN_PRIMARY = `${BTN_PRIMARY} min-h-8 py-1 px-2.5 text-[0.75rem]`;

function DeleteControl({ label, isConfirming, isDeleting, onRequestConfirm, onCancel, onConfirm }) {
  if (isConfirming) {
    return (
      <>
        <button
          type="button"
          disabled={isDeleting}
          onClick={onConfirm}
          className="inline-flex items-center gap-1 min-h-8 py-1 px-2.5 rounded-[8px] text-[0.75rem] font-semibold bg-danger text-white hover:brightness-110 disabled:opacity-50 cursor-pointer"
        >
          {isDeleting ? "Deleting…" : "Confirm"}
        </button>
        <button
          type="button"
          disabled={isDeleting}
          onClick={onCancel}
          className={CARD_BTN_GHOST}
        >
          Cancel
        </button>
      </>
    );
  }
  return (
    <button
      type="button"
      onClick={onRequestConfirm}
      title={label}
      className="inline-flex items-center gap-1 min-h-8 py-1 px-2.5 rounded-[8px] text-[0.75rem] font-medium border border-[#f5c8c2] bg-danger-soft text-danger hover:bg-danger hover:text-white transition-colors cursor-pointer"
    >
      <UiIcon name="trash" size={13} />
      Delete
    </button>
  );
}

const LIVE_LABELS = {
  linkedin_personal: "LinkedIn",
  facebook_page: "Facebook",
  instagram_reels: "Instagram",
  twitter_x: "X",
  tiktok: "TikTok",
};

/** Likes, comments and shares where the platform gives them; otherwise "not available yet" (never zero). */
function Performance({ draftId }) {
  const [perf, setPerf] = useState(undefined);
  useEffect(() => {
    let live = true;
    apiGet(`/api/drafts/${draftId}/performance`, { cache: "no-store" })
      .then(({ data, ok }) => live && setPerf(ok ? data.performance || {} : {}))
      .catch(() => live && setPerf({}));
    return () => {
      live = false;
    };
  }, [draftId]);
  const rows = Object.entries(perf || {}).filter(([, v]) => v);
  if (perf === undefined) return <span className="text-muted">Performance: loading…</span>;
  if (!rows.length) return <span className="text-muted">Performance: not available yet</span>;
  return (
    <span className="text-muted">
      Performance:{" "}
      {rows
        .map(([plat, v]) => `${LIVE_LABELS[plat] || plat} ${v.likes} likes, ${v.comments} comments${v.shares !== undefined ? `, ${v.shares} shares` : ""}`)
        .join(" · ")}
    </span>
  );
}

/** D-10: what happened to this post: version, approval, live links, brief, version history and reuse. */
function LibraryDetails({ d, platform }) {
  const [versions, setVersions] = useState(null);
  const live = Object.entries(d.published || {});
  if (typeof d.id !== "number") return null;
  async function loadVersions() {
    if (versions) {
      setVersions(null);
      return;
    }
    const { data, ok } = await apiGet(`/api/drafts/${d.id}/versions`, { cache: "no-store" });
    setVersions(ok ? data.versions || [] : []);
  }
  const reuse = `/create?platform=${platform === "all" ? d.platform || "linkedin" : platform}&lang=${
    d.content_language || "en"
  }&brief=${encodeURIComponent(d.brief || "")}`;
  return (
    <div className="grid gap-1 text-[0.75rem]">
      <span className="text-muted">
        Version {d.version || 1} ·{" "}
        {d.approval_valid ? "Approved" : d.approved ? "Edited after approval" : "Not approved yet"}
        {d.content_language ? ` · ${d.content_language === "ar" ? "Arabic" : d.content_language === "both" ? "English and Arabic" : "English"}` : ""}
      </span>
      {live.map(([plat, info]) => (
        <span key={plat}>
          Live on {LIVE_LABELS[plat] || plat}
          {info?.url ? (
            <>
              {": "}
              <a href={info.url} target="_blank" rel="noreferrer">
                open post
              </a>
            </>
          ) : null}
        </span>
      ))}
      {live.length > 0 && <Performance draftId={d.id} />}
      {d.brief && (
        <span className="text-muted line-clamp-2" dir="auto">
          Brief: {d.brief}
        </span>
      )}
      <span className="flex gap-2 flex-wrap">
        <button type="button" className="underline text-brand-text" onClick={loadVersions}>
          {versions ? "Hide history" : "Version history"}
        </button>
        {d.brief && (
          <Link to={reuse} className="underline">
            Reuse this brief
          </Link>
        )}
      </span>
      {versions && (
        <ol className="m-0 pl-4 grid gap-0.5">
          {versions.length === 0 && <li className="text-muted">No changes recorded yet.</li>}
          {versions.map((v, i) => (
            <li key={`${v.version}-${i}`}>
              v{v.version}: {v.note}{" "}
              <span className="text-muted">
                ({v.created_at ? new Date(/[Zz+]/.test(v.created_at.slice(10)) ? v.created_at : `${v.created_at}Z`).toLocaleString("en-GB", { timeZone: "Asia/Riyadh", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : ""} Riyadh time)
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

export default function HistoryPage() {
  useDocumentTitle("Content History");
  const [searchParams, setSearchParams] = useSearchParams();
  const initialPlatform = searchParams.get("platform");
  const validPlatform = SOCIAL_PLATFORMS.some((p) => p.key === initialPlatform)
    ? initialPlatform
    : "linkedin";

  const [imageItems, setImageItems] = useState([]);
  const [videoItems, setVideoItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [flash, setFlash] = useState(null);
  const [selectedPlatform, setSelectedPlatform] = useState(validPlatform);
  const [mediaTab, setMediaTab] = useState("all");
  const [confirmKey, setConfirmKey] = useState("");
  const [deletingKey, setDeletingKey] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [page, setPage] = useState(1);
  const perPage = 25;

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const { resp, data, ok } = await apiGet("/api/history", { cache: "no-store" });
        if (!active) return;
        if (!ok) {
          setFlash({ message: apiError(resp, data, "Could not load content history."), kind: "error" });
        } else {
          setImageItems(data.image_items || []);
          setVideoItems(data.video_items || []);
        }
      } catch {
        if (active) {
          setFlash({ message: "Can't reach the server. Refresh to try again.", kind: "error" });
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    return () => {
      active = false;
    };
  }, []);

  const allItems = useMemo(() => {
    const imgs = imageItems.map((d) => ({
      uid: `image-${d.id}`,
      kind: "image",
      platform: imagePlatformKey(d.platform),
      createdAt: d.created_at || "",
      data: d,
    }));
    const vids = videoItems.map((v) => ({
      uid: `video-${v.id}`,
      kind: "video",
      platform: v.target_platform || "facebook_page",
      createdAt: v.created_at || "",
      data: v,
    }));
    return [...imgs, ...vids].sort((a, b) =>
      String(b.createdAt).localeCompare(String(a.createdAt))
    );
  }, [imageItems, videoItems]);

  const countsByPlatform = useMemo(() => {
    const map = {};
    for (const p of SOCIAL_PLATFORMS) {
      map[p.key] = { total: 0, image: 0, video: 0 };
    }
    for (const item of allItems) {
      map.all.total += 1;
      map.all[item.kind] += 1;
      if (map[item.platform]) {
        map[item.platform].total += 1;
        map[item.platform][item.kind] += 1;
      }
    }
    return map;
  }, [allItems]);

  const platformItems = useMemo(() => {
    if (selectedPlatform === "all") return allItems;
    return allItems.filter((item) => item.platform === selectedPlatform);
  }, [allItems, selectedPlatform]);

  // D-10: the counts beside each status are the number of items that filter really returns.
  const statusCounts = useMemo(() => {
    const base = mediaTab === "all" ? platformItems : platformItems.filter((item) => item.kind === mediaTab);
    const map = { all: base.length };
    for (const item of base) {
      const b = statusBucket(item.data);
      map[b] = (map[b] || 0) + 1;
    }
    return map;
  }, [platformItems, mediaTab]);
  const months = useMemo(
    () => [...new Set(allItems.map((item) => String(item.createdAt || "").slice(0, 7)).filter((m) => /^\d{4}-\d{2}$/.test(m)))].sort().reverse(),
    [allItems]
  );

  const visibleItems = useMemo(() => {
    let list = mediaTab === "all" ? platformItems : platformItems.filter((item) => item.kind === mediaTab);
    if (statusFilter !== "all") {
      list = list.filter((item) => statusBucket(item.data) === statusFilter);
    }
    if (dateFrom) {
      list = list.filter((item) => String(item.createdAt || "").slice(0, 10) >= dateFrom);
    }
    if (dateTo) {
      list = list.filter((item) => String(item.createdAt || "").slice(0, 10) <= dateTo);
    }
    if (searchQuery.trim()) {
      const q = searchQuery.trim().toLowerCase();
      list = list.filter((item) => {
        const txt = `${item.data.caption || ""} ${item.data.title || ""} ${item.data.prompt || ""} ${item.data.brief || ""}`.toLowerCase();
        return txt.includes(q);
      });
    }
    return list;
  }, [platformItems, mediaTab, statusFilter, dateFrom, dateTo, searchQuery]);

  const totalPages = Math.max(1, Math.ceil(visibleItems.length / perPage));
  const safePage = Math.min(page, totalPages);
  const pagedItems = useMemo(() => {
    const start = (safePage - 1) * perPage;
    return visibleItems.slice(start, start + perPage);
  }, [visibleItems, safePage]);

  const currentPlatformMeta =
    SOCIAL_PLATFORMS.find((p) => p.key === selectedPlatform) || SOCIAL_PLATFORMS[0];
  const currentCounts = countsByPlatform[selectedPlatform] || { total: 0, image: 0, video: 0 };

  function handleSelectPlatform(platformKey) {
    setSelectedPlatform(platformKey);
    setMediaTab("all");
    setConfirmKey("");
    setPage(1);
    setSearchParams(platformKey === "all" ? {} : { platform: platformKey }, { replace: true });
  }

  async function handleDelete(item) {
    setDeletingKey(item.uid);
    setFlash(null);
    const endpoint =
      item.kind === "image"
        ? `/api/history/images/${item.data.id}`
        : `/api/history/videos/${item.data.id}`;
    try {
      const { resp, data, ok } = await apiDelete(endpoint);
      if (!ok) {
        setFlash({
          message: apiError(resp, data, "Could not delete this item."),
          kind: "error",
        });
      } else {
        if (item.kind === "image") {
          setImageItems((prev) => prev.filter((d) => d.id !== item.data.id));
        } else {
          setVideoItems((prev) => prev.filter((v) => v.id !== item.data.id));
        }
        setConfirmKey("");
        setFlash({
          message: `${item.kind === "image" ? "Photo post" : "Video"} deleted permanently.`,
          kind: "ok",
        });
      }
    } catch {
      setFlash({ message: "Can't reach the server to delete this item.", kind: "error" });
    } finally {
      setDeletingKey("");
    }
  }

  const createHref =
    selectedPlatform === "all"
      ? "/create"
      : `/create?platform=${selectedPlatform}${
          mediaTab === "video"
            ? "&format=video"
            : selectedPlatform === "linkedin" && mediaTab === "image"
              ? "&format=image"
              : ""
        }`;

  return (
    <>
      <header className={PAGE_HEAD_CLS}>
        <div className="col-start-1 relative">
          <h1 className="mb-0 text-side-ink">Content History</h1>
        </div>
        <div className="col-start-2 row-start-1 self-center flex gap-2 relative max-[720px]:col-start-1 max-[720px]:row-auto">
          <Link to={createHref} className={PAGE_HEAD_PRIMARY}>
            <UiIcon name="create" size={14} />
            Create content
          </Link>
        </div>
        <div className="col-span-full grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-[1.6fr_1fr_1fr_1fr_1fr] gap-2.5 pt-2.5 mt-1 border-t border-side-line/60 relative">
          <input
            type="search"
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value);
              setPage(1);
            }}
            placeholder="Search caption or title..."
            className="w-full rounded-[8px] border border-side-line bg-black/25 px-3 py-1.5 text-[0.8125rem] text-side-ink placeholder:text-side-muted"
          />
          <select
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            aria-label="Filter by status"
            className="w-full rounded-[8px] border border-side-line bg-black/25 px-2.5 py-1.5 text-[0.8125rem] text-side-ink"
          >
            {STATUS_FILTERS.map((o) => (
              <option key={o.key} value={o.key} className="bg-[#0b1020] text-[#eef2ff]">
                {o.label} ({statusCounts[o.key] || 0})
              </option>
            ))}
          </select>
          <select
            value={dateFrom && dateTo && dateFrom.slice(0, 7) === dateTo.slice(0, 7) && dateFrom.endsWith("-01") ? dateFrom.slice(0, 7) : ""}
            onChange={(e) => {
              const m = e.target.value;
              if (!m) {
                setDateFrom("");
                setDateTo("");
              } else {
                const [y, mo] = m.split("-").map(Number);
                const last = new Date(Date.UTC(y, mo, 0)).getUTCDate();
                setDateFrom(`${m}-01`);
                setDateTo(`${m}-${String(last).padStart(2, "0")}`);
              }
              setPage(1);
            }}
            aria-label="Filter by month"
            className="w-full rounded-[8px] border border-side-line bg-black/25 px-2.5 py-1.5 text-[0.8125rem] text-side-ink"
          >
            <option value="" className="bg-[#0b1020] text-[#eef2ff]">All months</option>
            {months.map((m) => (
              <option key={m} value={m} className="bg-[#0b1020] text-[#eef2ff]">
                {new Date(`${m}-15T00:00:00Z`).toLocaleString("en", { month: "long", year: "numeric", timeZone: "UTC" })}
              </option>
            ))}
          </select>
          <input
            type="date"
            value={dateFrom}
            onChange={(e) => {
              setDateFrom(e.target.value);
              setPage(1);
            }}
            aria-label="From date"
            className="w-full rounded-[8px] border border-side-line bg-black/25 px-2.5 py-1.5 text-[0.8125rem] text-side-ink"
          />
          <input
            type="date"
            value={dateTo}
            onChange={(e) => {
              setDateTo(e.target.value);
              setPage(1);
            }}
            aria-label="To date"
            className="w-full rounded-[8px] border border-side-line bg-black/25 px-2.5 py-1.5 text-[0.8125rem] text-side-ink"
          />
        </div>
      </header>

      <FlashBanner flash={flash} />

      <div className="grid gap-3.5">
        {/* Social Platform Selector Cards */}
        <section aria-label="Social platforms">
          <div className="grid grid-cols-6 max-[960px]:grid-cols-3 max-[520px]:grid-cols-2 gap-2.5">
            {SOCIAL_PLATFORMS.map((p) => {
              const active = selectedPlatform === p.key;
              const stats = countsByPlatform[p.key] || { total: 0, image: 0, video: 0 };
              return (
                <button
                  key={p.key}
                  type="button"
                  onClick={() => handleSelectPlatform(p.key)}
                  aria-pressed={active}
                  className={`text-left rounded-[12px] border p-2.5 transition-all duration-150 flex flex-col gap-2 cursor-pointer ${
                    active
                      ? "bg-brand-soft/85 border-brand ring-2 ring-brand/20 shadow-card"
                      : "bg-surface border-line shadow-card hover:border-brand-line hover:bg-surface-2"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 w-full">
                    {p.key === "all" ? (
                      <span className="w-8 h-8 rounded-[8px] grid place-items-center bg-brand text-brand-ink shrink-0">
                        <UiIcon name="history" size={17} />
                      </span>
                    ) : (
                      <PlatformIcon platform={p.key} size="sm" />
                    )}
                    <span
                      className={`text-[0.75rem] font-bold tabular-nums px-2 py-0.5 rounded-full ${
                        active
                          ? "bg-brand text-brand-ink"
                          : "bg-surface-2 text-ink-2 border border-line"
                      }`}
                    >
                      {stats.total}
                    </span>
                  </div>
                  <div className="min-w-0">
                    <div className="font-display font-semibold text-[0.875rem] text-ink truncate">
                      {p.label}
                    </div>
                    <div className="text-[0.7rem] text-muted truncate">
                      {stats.total === 0
                        ? p.subtitle
                        : p.supportsImages
                          ? `${stats.image} photo${stats.image === 1 ? "" : "s"} · ${stats.video} video${stats.video === 1 ? "" : "s"}`
                          : `${stats.video} video${stats.video === 1 ? "" : "s"}`}
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        {/* Opened Social Platform Data Panel */}
        <section className={`${PANEL_CLS} !p-4`} aria-labelledby="platformPanelTitle">
          <div className="flex flex-wrap items-center justify-between gap-3 pb-3 mb-3 border-b border-line">
            <div className="flex items-center gap-2.5 min-w-0">
              {currentPlatformMeta.key === "all" ? (
                <span className="w-8 h-8 rounded-[8px] grid place-items-center bg-brand text-brand-ink shrink-0">
                  <UiIcon name="history" size={17} />
                </span>
              ) : (
                <PlatformIcon platform={currentPlatformMeta.key} size="sm" />
              )}
              <div className="min-w-0">
                <h2 className={`${SECTION_TITLE_CLS} m-0`} id="platformPanelTitle">
                  {currentPlatformMeta.label} Content
                </h2>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div
                className="inline-flex items-center gap-1 p-1 rounded-[10px] bg-surface-2 border border-line"
                role="tablist"
                aria-label="Filter media by type"
              >
                {MEDIA_TABS.filter(
                  (t) => t.key !== "image" || currentPlatformMeta.supportsImages || currentCounts.image > 0
                ).map((t) => {
                  const tabCount =
                    t.key === "all"
                      ? currentCounts.total
                      : t.key === "image"
                        ? currentCounts.image
                        : currentCounts.video;
                  const active = mediaTab === t.key;
                  return (
                    <button
                      key={t.key}
                      type="button"
                      role="tab"
                      aria-selected={active}
                      onClick={() => {
                        setMediaTab(t.key);
                        setConfirmKey("");
                      }}
                      className={`inline-flex items-center gap-1.5 min-h-7 py-1 px-2.5 rounded-[7px] text-[0.75rem] transition-colors cursor-pointer ${
                        active
                          ? "bg-brand text-brand-ink font-semibold shadow-sm"
                          : "bg-transparent text-ink-2 font-medium hover:text-brand-text hover:bg-surface"
                      }`}
                    >
                      <span>{t.label}</span>
                      <span
                        className={`text-[0.6875rem] tabular-nums px-1.5 rounded-full ${
                          active ? "bg-black/10 text-brand-ink" : "bg-surface text-muted border border-line"
                        }`}
                      >
                        {tabCount}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>

          {loading ? (
            <div className="flex items-center gap-2 py-8 justify-center text-sm text-muted">
              <span className={SPINNER_CLS} aria-hidden="true" />
              <span>Loading {currentPlatformMeta.label} content…</span>
            </div>
          ) : visibleItems.length === 0 ? (
            <div className="text-center py-8 px-5 border border-dashed border-line rounded-[12px]">
              <div className="w-12 h-12 rounded-full bg-accent-soft mx-auto mb-3 grid place-items-center text-accent-text shadow-[0_0_0_5px_var(--brand-soft)]">
                {currentPlatformMeta.key === "all" ? (
                  <UiIcon name={mediaTab === "video" ? "video" : "history"} size={22} />
                ) : (
                  <PlatformIcon platform={currentPlatformMeta.key} size="sm" />
                )}
              </div>
              <h3 className="text-brand-text mb-1">
                No {mediaTab === "image" ? "photos" : mediaTab === "video" ? "videos" : "content"} in{" "}
                {currentPlatformMeta.label} yet
              </h3>
              <p className="text-muted max-w-[44ch] mx-auto mb-4 text-[0.875rem]">
                {currentPlatformMeta.key === "all"
                  ? "Photos and videos you generate will open here by platform with download and delete controls."
                  : `Generate ${
                      mediaTab === "image"
                        ? "a photo post"
                        : mediaTab === "video"
                          ? "a video"
                          : currentPlatformMeta.supportsImages
                            ? "a photo or video"
                            : "a video"
                    } for ${currentPlatformMeta.label} to see it listed here.`}
              </p>
              <Link to={createHref} className={BTN_PRIMARY}>
                <UiIcon name="create" size={14} />
                Create for {currentPlatformMeta.key === "all" ? "your channels" : currentPlatformMeta.label}
              </Link>
            </div>
          ) : (
            <div className="grid grid-cols-3 max-[980px]:grid-cols-2 max-[620px]:grid-cols-1 gap-3.5" id="historyList">
              {pagedItems.map((item) => {
                const isConfirming = confirmKey === item.uid;
                const isDeleting = deletingKey === item.uid;

                if (item.kind === "image") {
                  const d = item.data;
                  return (
                    <article
                      key={item.uid}
                      className="flex flex-col bg-surface border border-line rounded-[12px] overflow-hidden shadow-card transition-all duration-150 hover:border-brand-line"
                      data-type="image"
                      data-platform={item.platform}
                    >
                      <div className="relative aspect-[16/10] bg-brand-soft overflow-hidden border-b border-line">
                        {d.image_url ? (
                          <img
                            src={d.image_url}
                            alt={d.alt_text || `${platformLabel(item.platform)} photo #${d.id}`}
                            loading="lazy"
                            className="w-full h-full object-cover block"
                          />
                        ) : (
                          <div className="w-full h-full grid place-items-center text-brand-text">
                            <UiIcon name="image" size={28} />
                          </div>
                        )}
                        <span className="absolute top-2 left-2 inline-flex items-center gap-1 py-0.5 px-2 rounded-full text-[0.6875rem] font-semibold bg-black/65 text-white backdrop-blur-sm">
                          <UiIcon name="image" size={11} />
                          Photo
                        </span>
                        <span className="absolute top-2 right-2">
                          <span className={statusPillClass(d.linkedin_post_id ? "ok" : "")}>
                            {d.status_label}
                          </span>
                        </span>
                      </div>

                      <div className="p-3.5 flex-1 flex flex-col gap-2">
                        <div className="flex items-start justify-between gap-2">
                          <div className="flex items-center gap-2 min-w-0">
                            <PlatformIcon platform={item.platform} size="xs" />
                            <strong className="text-[0.875rem] text-brand-text truncate">
                              {platformLabel(item.platform)} photo #{d.id}
                            </strong>
                          </div>
                        </div>
                        <p className={`${HINT_CLS} m-0 text-[0.75rem]`}>
                          Created {d.created_label}
                        </p>
                        {d.caption && (
                          <p className="m-0 text-ink-2 text-[0.8125rem] line-clamp-3 break-words" dir="auto">
                            {d.caption}
                          </p>
                        )}
                        <LibraryDetails d={d} platform={item.platform} />

                        <div className="mt-auto pt-2.5 border-t border-line flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap gap-1.5 items-center">
                            {!d.linkedin_post_id && (
                              <Link
                                to={`/create?platform=${item.platform === "all" ? "linkedin" : item.platform}&format=image&draft_id=${d.id}`}
                                className={CARD_BTN_PRIMARY}
                              >
                                Edit &amp; Publish
                              </Link>
                            )}
                            {d.image_url && (
                              <>
                                <a
                                  href={d.image_url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className={CARD_BTN_GHOST}
                                >
                                  Open
                                </a>
                                <a href={`${d.image_url}?download=1`} className={CARD_BTN_GHOST}>
                                  Download
                                </a>
                              </>
                            )}
                          </div>

                          <div className="flex items-center gap-1.5 ml-auto">
                            <DeleteControl
                              label="Delete photo"
                              isConfirming={isConfirming}
                              isDeleting={isDeleting}
                              onRequestConfirm={() => setConfirmKey(item.uid)}
                              onCancel={() => setConfirmKey("")}
                              onConfirm={() => handleDelete(item)}
                            />
                          </div>
                        </div>
                      </div>
                    </article>
                  );
                }

                const v = item.data;
                const completedWithMedia = Boolean(v.media_url && v.status === "COMPLETED");
                return (
                  <article
                    key={item.uid}
                    className="flex flex-col bg-surface border border-line rounded-[12px] overflow-hidden shadow-card transition-all duration-150 hover:border-brand-line"
                    data-type="video"
                    data-platform={item.platform}
                  >
                    <div className="relative aspect-[16/10] bg-monitor overflow-hidden border-b border-line">
                      {completedWithMedia ? (
                        <video
                          src={`${v.media_url}#t=0.5`}
                          controls
                          preload="metadata"
                          playsInline
                          className="w-full h-full object-cover block"
                        />
                      ) : (
                        <div className="w-full h-full grid place-items-center text-monitor-ink">
                          <UiIcon name="video" size={28} />
                        </div>
                      )}
                      <span className="absolute top-2 left-2 inline-flex items-center gap-1 py-0.5 px-2 rounded-full text-[0.6875rem] font-semibold bg-black/65 text-white backdrop-blur-sm pointer-events-none">
                        <UiIcon name="video" size={11} />
                        Video
                      </span>
                      <span className="absolute top-2 right-2 pointer-events-none">
                        <span className={statusPillClass(videoStatusTone(v.status))}>
                          {v.status_label}
                        </span>
                      </span>
                    </div>

                    <div className="p-3.5 flex-1 flex flex-col gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <PlatformIcon platform={item.platform} size="xs" />
                        <strong className="text-[0.875rem] text-brand-text truncate">
                          {v.platform_label} {videoModeLabel(v.generation_mode)} #{v.id}
                        </strong>
                      </div>
                      <p className={`${HINT_CLS} m-0 text-[0.75rem]`}>
                        Created {v.created_label}
                        {v.duration ? ` · ${v.duration}s` : ""} · {v.publish_summary}
                      </p>
                      <span
                        className={`inline-flex w-fit items-center rounded-full px-2 py-0.5 text-[0.6875rem] font-semibold ${
                          v.uses_credits
                            ? "bg-warn-soft text-warn border border-warn/30"
                            : "bg-accent-soft text-accent-text border border-accent-line"
                        }`}
                      >
                        {v.plan_credits
                          ? `Higgsfield plan credits${Number(v.cost_usd || 0) > 0 ? ` · about $${Number(v.cost_usd).toFixed(2)}` : ""}`
                          : v.uses_credits
                            ? `AI credits · $${Number(v.cost_usd || 0).toFixed(2)}`
                            : "Free"}
                      </span>
                      {v.prompt && (
                        <p className="m-0 text-ink-2 text-[0.8125rem] line-clamp-3 break-words">
                          {v.prompt}
                        </p>
                      )}
                      {!completedWithMedia && v.error_message && (
                        <p className="m-0 text-danger text-[0.8125rem] break-words">
                          {v.error_message}
                        </p>
                      )}

                      <div className="mt-auto pt-2.5 border-t border-line flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap gap-1.5 items-center">
                          {completedWithMedia && (
                            <>
                              <Link
                                to={`/create?platform=${v.target_platform || item.platform}&format=video&job_id=${v.id}`}
                                className={
                                  String(v.publish_summary || "").toLowerCase().includes("published")
                                    ? CARD_BTN_GHOST
                                    : CARD_BTN_PRIMARY
                                }
                              >
                                {String(v.publish_summary || "").toLowerCase().includes("published")
                                  ? "Open in Studio"
                                  : "Edit & Publish"}
                              </Link>
                              <a
                                href={v.media_url}
                                target="_blank"
                                rel="noopener noreferrer"
                                className={CARD_BTN_GHOST}
                              >
                                Watch
                              </a>
                              <a href={`${v.media_url}?download=1`} className={CARD_BTN_GHOST}>
                                Download MP4
                              </a>
                            </>
                          )}
                        </div>

                        <div className="flex items-center gap-1.5 ml-auto">
                          <DeleteControl
                            label="Delete video"
                            isConfirming={isConfirming}
                            isDeleting={isDeleting}
                            onRequestConfirm={() => setConfirmKey(item.uid)}
                            onCancel={() => setConfirmKey("")}
                            onConfirm={() => handleDelete(item)}
                          />
                        </div>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
          {visibleItems.length > perPage && (
            <div className="flex items-center justify-between gap-2 pt-3 mt-3 border-t border-line text-[0.8125rem]">
              <span className="text-muted">
                Page {safePage} of {totalPages} ({visibleItems.length} items)
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={safePage <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className={CARD_BTN_GHOST}
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={safePage >= totalPages}
                  onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  className={CARD_BTN_GHOST}
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </section>
      </div>
    </>
  );
}

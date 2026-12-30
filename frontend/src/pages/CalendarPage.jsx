import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiGet, apiPost } from "../api/client";
import FlashBanner from "../components/FlashBanner";
import { UiIcon } from "../components/Icons";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import { getUiLanguage } from "../i18n/arabic";
import {
  BTN_GHOST,
  BTN_PRIMARY,
  HINT_CLS,
  PAGE_HEAD_CLS,
  PAGE_HEAD_GHOST,
  PAGE_HEAD_PRIMARY,
  PANEL_CLS,
  SECTION_TITLE_CLS,
  statusPillClass,
} from "../ui/classes";

// Everything on this page is shown in Riyadh time (the server stores UTC).
const TZ = "Asia/Riyadh";
const STATUS = {
  scheduled: { label: "Scheduled", tone: "" },
  publishing: { label: "Publishing", tone: "warn" },
  published: { label: "Published", tone: "ok" },
  partly_published: { label: "Partly published", tone: "warn" },
  failed: { label: "Not published", tone: "err" },
  cancelled: { label: "Cancelled", tone: "" },
};
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

function riyadhParts(date) {
  const f = new Intl.DateTimeFormat("en-CA", {
    timeZone: TZ,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(date);
  const get = (t) => f.find((p) => p.type === t)?.value;
  return { y: Number(get("year")), m: Number(get("month")), d: Number(get("day")) };
}

function ymd(y, m, d) {
  return `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

function monthGrid(y, m) {
  // Weeks start on Sunday, as in Saudi Arabia.
  const first = new Date(Date.UTC(y, m - 1, 1));
  const startDow = first.getUTCDay();
  const days = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const cells = [];
  for (let i = 0; i < startDow; i += 1) cells.push(null);
  for (let d = 1; d <= days; d += 1) cells.push(ymd(y, m, d));
  while (cells.length % 7) cells.push(null);
  return cells;
}

function weekCells(anchorYmd) {
  const [y, m, d] = anchorYmd.split("-").map(Number);
  const base = new Date(Date.UTC(y, m - 1, d));
  const start = new Date(base);
  start.setUTCDate(base.getUTCDate() - base.getUTCDay());
  return Array.from({ length: 7 }, (_, i) => {
    const x = new Date(start);
    x.setUTCDate(start.getUTCDate() + i);
    return ymd(x.getUTCFullYear(), x.getUTCMonth() + 1, x.getUTCDate());
  });
}

function shiftDay(value, days) {
  const [y, m, d] = value.split("-").map(Number);
  const x = new Date(Date.UTC(y, m - 1, d));
  x.setUTCDate(x.getUTCDate() + days);
  return ymd(x.getUTCFullYear(), x.getUTCMonth() + 1, x.getUTCDate());
}

function ItemCard({ item, onAction, busy }) {
  const st = STATUS[item.status] || { label: item.status, tone: "" };
  const [moving, setMoving] = useState(false);
  const [when, setWhen] = useState(item.when_local || "");
  const time = (item.when_local || "").slice(11, 16);
  const canChange = item.status === "scheduled" || item.status === "failed" || item.status === "partly_published";
  const links = (item.results || []).filter((r) => r.ok && (r.platform_post_url || r.external_url));
  return (
    <div className="rounded-[10px] border border-line bg-surface p-2 text-[0.8125rem] grid gap-1">
      <div className="flex items-center gap-1.5 flex-wrap">
        <strong className="tabular-nums">{time}</strong>
        <span className={statusPillClass(st.tone)}>{st.label}</span>
        <span className="text-muted">{item.kind === "video" ? "Video" : "Image"}</span>
      </div>
      <p className="m-0 line-clamp-2" dir="auto">{item.title}</p>
      <p className="m-0 text-muted">{(item.channel_labels || []).join(", ")}</p>
      {item.error && (
        <p className="m-0 text-danger" dir="auto">
          {item.error}
        </p>
      )}
      {links.map((r) => (
        <a key={r.platform} href={r.platform_post_url || r.external_url} target="_blank" rel="noreferrer">
          Open live post ({r.platform})
        </a>
      ))}
      {canChange && (
        <div className="flex flex-wrap gap-1.5 mt-0.5">
          {(item.status === "failed" || item.status === "partly_published") && (
            <button type="button" className={`${BTN_PRIMARY} min-h-8 py-1 px-2.5 text-xs`} disabled={busy}
              onClick={() => onAction(item, "retry")}>
              Retry
            </button>
          )}
          <button type="button" className={`${BTN_GHOST} min-h-8 py-1 px-2.5 text-xs`} disabled={busy}
            onClick={() => setMoving((v) => !v)}>
            Move
          </button>
          <button type="button" className={`${BTN_GHOST} min-h-8 py-1 px-2.5 text-xs`} disabled={busy}
            onClick={() => onAction(item, "cancel")}>
            Cancel
          </button>
          {item.kind === "image" && item.draft_id && (
            <a className={`${BTN_GHOST} min-h-8 py-1 px-2.5 text-xs`} href={`/media/${item.draft_id}?download=1`}>
              Download
            </a>
          )}
          {item.results?.some((r) => r.needs_reconnect) && (
            <Link className={`${BTN_GHOST} min-h-8 py-1 px-2.5 text-xs no-underline`} to="/accounts">
              Reconnect
            </Link>
          )}
        </div>
      )}
      {moving && (
        <div className="flex flex-wrap gap-1.5 items-end">
          <input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} className="min-h-8 text-xs" />
          <button type="button" className={`${BTN_PRIMARY} min-h-8 py-1 px-2.5 text-xs`} disabled={busy || !when}
            onClick={() => onAction(item, "move", when).then(() => setMoving(false))}>
            Save
          </button>
        </div>
      )}
    </div>
  );
}

export default function CalendarPage() {
  useDocumentTitle("Calendar");
  const today = riyadhParts(new Date());
  const todayYmd = ymd(today.y, today.m, today.d);
  const [view, setView] = useState("month");
  const [cursor, setCursor] = useState({ y: today.y, m: today.m });
  const [weekAnchor, setWeekAnchor] = useState(todayYmd);
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState(null);
  const [channel, setChannel] = useState("all");
  const [status, setStatus] = useState("all");

  const cells = useMemo(
    () => (view === "month" ? monthGrid(cursor.y, cursor.m) : weekCells(weekAnchor)),
    [view, cursor, weekAnchor]
  );
  const range = useMemo(() => {
    const real = cells.filter(Boolean);
    return { start: `${real[0]}T00:00`, end: `${shiftDay(real[real.length - 1], 1)}T00:00` };
  }, [cells]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { data, ok, resp } = await apiGet(
        `/api/schedule?start=${encodeURIComponent(range.start)}&end=${encodeURIComponent(range.end)}`,
        { cache: "no-store" }
      );
      if (!ok) {
        setBanner({ kind: "error", message: apiError(resp, data, "Could not load the calendar.") });
        return;
      }
      setItems(data.items || []);
    } catch {
      setBanner({ kind: "error", message: "Can't reach the server. Try again." });
    } finally {
      setLoading(false);
    }
  }, [range]);

  useEffect(() => {
    load();
  }, [load]);

  // Refresh every minute so a post that just went out (or failed) shows without reloading.
  useEffect(() => {
    const t = setInterval(load, 60000);
    return () => clearInterval(t);
  }, [load]);

  async function onAction(item, action, when) {
    setBusy(true);
    setBanner(null);
    try {
      const body = action === "move" ? { when } : {};
      const { data, ok, resp } = await apiPost(`/api/schedule/${item.id}/${action}`, body);
      setBanner({ kind: ok ? "ok" : "error", message: ok ? data.message : apiError(resp, data, "That did not work.") });
      if (ok) await load();
    } finally {
      setBusy(false);
    }
  }

  const visible = items.filter(
    (it) => (channel === "all" || (it.platforms || []).includes(channel)) && (status === "all" || it.status === status)
  );
  const byDay = useMemo(() => {
    const map = {};
    for (const it of visible) {
      const day = (it.when_local || "").slice(0, 10);
      (map[day] = map[day] || []).push(it);
    }
    return map;
  }, [visible]);
  const needsAttention = items.filter((it) => it.status === "failed" || it.status === "partly_published");
  const monthTitle = new Date(Date.UTC(cursor.y, cursor.m - 1, 15)).toLocaleString(getUiLanguage() === "ar" ? "ar-SA-u-ca-gregory" : "en", {
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });

  function prev() {
    if (view === "month") setCursor(({ y, m }) => (m === 1 ? { y: y - 1, m: 12 } : { y, m: m - 1 }));
    else setWeekAnchor((w) => shiftDay(w, -7));
  }
  function next() {
    if (view === "month") setCursor(({ y, m }) => (m === 12 ? { y: y + 1, m: 1 } : { y, m: m + 1 }));
    else setWeekAnchor((w) => shiftDay(w, 7));
  }

  return (
    <>
      <header className={PAGE_HEAD_CLS}>
        <div className="col-start-1 relative">
          <h1 className="mb-0 text-side-ink">Calendar</h1>
          <p className="m-0 text-sm">Planned and published posts, in Riyadh time.</p>
        </div>
        <div className="col-start-2 row-start-1 self-center flex gap-2 relative max-[720px]:col-start-1 max-[720px]:row-auto">
          <button type="button" className={PAGE_HEAD_GHOST} onClick={() => setView(view === "month" ? "week" : "month")}>
            {view === "month" ? "Week view" : "Month view"}
          </button>
          <Link to="/create?platform=linkedin" className={PAGE_HEAD_PRIMARY}>
            <UiIcon name="create" size={14} />
            Create a post
          </Link>
        </div>
      </header>

      <FlashBanner flash={banner} />

      {needsAttention.length > 0 && (
        <section className={`${PANEL_CLS} mb-4 border-danger`}>
          <h2 className={SECTION_TITLE_CLS}>Needs attention</h2>
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {needsAttention.map((it) => (
              <div key={it.id}>
                <p className={`${HINT_CLS} m-0 mb-1`}>{it.when_label}</p>
                <ItemCard item={it} onAction={onAction} busy={busy} />
              </div>
            ))}
          </div>
        </section>
      )}

      <section className={PANEL_CLS}>
        <div className="flex flex-wrap gap-2 items-center mb-3">
          <button type="button" className={`${BTN_GHOST} min-h-9`} onClick={prev} aria-label="Previous">
            ‹
          </button>
          <strong className="min-w-[10rem] text-center">
            {view === "month" ? monthTitle : `Week of ${cells[0]}`}
          </strong>
          <button type="button" className={`${BTN_GHOST} min-h-9`} onClick={next} aria-label="Next">
            ›
          </button>
          <button
            type="button"
            className={`${BTN_GHOST} min-h-9`}
            onClick={() => {
              setCursor({ y: today.y, m: today.m });
              setWeekAnchor(todayYmd);
            }}
          >
            Today
          </button>
          <span className="flex-1" />
          <select value={channel} onChange={(e) => setChannel(e.target.value)} aria-label="Channel" className="!w-auto min-w-[10rem]">
            <option value="all">All channels</option>
            <option value="linkedin_personal">LinkedIn</option>
            <option value="facebook_page">Facebook</option>
            <option value="instagram_reels">Instagram</option>
            <option value="twitter_x">X</option>
            <option value="tiktok">TikTok</option>
          </select>
          <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status" className="!w-auto min-w-[10rem]">
            <option value="all">All statuses</option>
            {Object.entries(STATUS).map(([k, v]) => (
              <option key={k} value={k}>
                {v.label}
              </option>
            ))}
          </select>
        </div>
        {loading && <p className={HINT_CLS}>Loading…</p>}
        <div className="grid grid-cols-7 gap-1.5 max-[720px]:grid-cols-1">
          {WEEKDAYS.map((w) => (
            <div key={w} className="text-center text-muted text-xs font-semibold max-[720px]:hidden">
              {w}
            </div>
          ))}
          {cells.map((day, i) => (
            <div
              key={day || `blank-${i}`}
              className={`rounded-[12px] border p-1.5 grid content-start gap-1.5 ${
                view === "week" ? "min-h-[16rem]" : "min-h-[7rem]"
              } ${day ? "border-line bg-sunken/40" : "border-transparent max-[720px]:hidden"} ${
                day === todayYmd ? "ring-2 ring-brand" : ""
              }`}
            >
              {day && (
                <span className="text-xs text-muted font-semibold">
                  {Number(day.slice(8))}
                  <span className="min-[721px]:hidden"> {day}</span>
                </span>
              )}
              {(byDay[day] || []).map((it) => (
                <ItemCard key={it.id} item={it} onAction={onAction} busy={busy} />
              ))}
            </div>
          ))}
        </div>
        {!loading && items.length === 0 && (
          <p className={`${HINT_CLS} mt-3`}>
            Nothing planned here yet. Approve a post or video, then choose Schedule to place it on the calendar.
          </p>
        )}
      </section>
    </>
  );
}

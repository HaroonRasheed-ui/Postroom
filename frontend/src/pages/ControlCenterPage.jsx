import React, { Suspense, lazy, useCallback, useEffect, useMemo, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { apiError, apiGet, apiPatch, apiPost } from "../api/client";
import FlashBanner from "../components/FlashBanner";
import { PlatformIcon, UiIcon } from "../components/Icons";
import { useAuth } from "../context/AuthContext";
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

const AdminToolsPage = lazy(() => import("./AdminDashboardPage"));
const AnalyticsPage = lazy(() => import("./SuperAdminDashboardPage"));
const CreditsTab = lazy(() => import("./CreditsTab"));

const TABS = [
  { id: "overview", label: "Overview", icon: "dashboard" },
  { id: "clients", label: "Clients", icon: "users" },
  { id: "licenses", label: "Licenses", icon: "license" },
  { id: "approvals", label: "Approvals", icon: "check" },
  { id: "credits", label: "Credits", icon: "sparkle" },
  { id: "analytics", label: "Analytics", icon: "sparkle", superOnly: true },
  { id: "tools", label: "Team & system", icon: "sliders" },
];

const PLATFORM_LABEL = {
  linkedin: "LinkedIn",
  linkedin_personal: "LinkedIn",
  facebook_page: "Facebook",
  instagram_reels: "Instagram",
  tiktok: "TikTok",
  twitter_x: "X",
};

/** Super admin: every integration at a glance (green ready, amber optional or limited, red broken). */
function HealthPanel() {
  const [d, setD] = useState(null);
  useEffect(() => {
    let alive = true;
    apiGet("/api/admin/health", { cache: "no-store" }).then(({ data, ok }) => alive && ok && setD(data));
    return () => {
      alive = false;
    };
  }, []);
  if (!d) return null;
  const dot = { ok: "bg-[#10b981]", warn: "bg-[#f59e0b]", error: "bg-[#ef4444]" };
  return (
    <section className={`${PANEL_CLS} grid gap-3 content-start`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className={SECTION_TITLE_CLS}>System health</h2>
        <span className="text-[0.8125rem] text-muted">
          {d.summary.ok} ready · {d.summary.warn} limited · {d.summary.error} broken
        </span>
      </div>
      <div className="grid grid-cols-2 max-[800px]:grid-cols-1 gap-x-5 gap-y-2">
        {d.checks.map((c) => (
          <div key={c.key} className="flex gap-2.5 items-start text-[0.8125rem]">
            <span className={`mt-1.5 w-2.5 h-2.5 rounded-full shrink-0 ${dot[c.state] || dot.warn}`} />
            <span className="min-w-0">
              <strong className="text-ink">{c.label}</strong>
              <span className="block text-muted">{c.detail}</span>
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}

/** Super admin: what paid AI video cost in the last 30 days, per client and per model. */
function AiSpendPanel() {
  const [d, setD] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let alive = true;
    apiGet("/api/admin/ai-spend?days=30", { cache: "no-store" }).then(({ data, ok }) => {
      if (!alive) return;
      if (ok && data?.ok) setD(data);
      else setErr("AI spend couldn't be loaded.");
    });
    return () => {
      alive = false;
    };
  }, []);
  if (err) return <section className={PANEL_CLS}><p className={HINT_CLS}>{err}</p></section>;
  if (!d) return null;
  return (
    <section className={`${PANEL_CLS} grid gap-3 content-start`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className={SECTION_TITLE_CLS}>AI credits used (last 30 days)</h2>
        <span className="text-[1.5rem] font-bold tabular-nums">${d.total_usd.toFixed(2)}</span>
      </div>
      <p className={`${HINT_CLS} m-0`}>
        {d.paid_videos} videos used AI credits · {d.free_videos} were free. {d.note}
      </p>
      <div className="grid grid-cols-2 max-[800px]:grid-cols-1 gap-4">
        <div className="grid gap-1.5 content-start">
          <p className="m-0 text-[0.8125rem] font-semibold text-muted uppercase tracking-wide">By client</p>
          {d.by_client.length === 0 && <p className={`${HINT_CLS} m-0`}>No paid videos yet.</p>}
          {d.by_client.map((c) => (
            <div key={c.company_id} className="flex justify-between gap-3 text-[0.875rem] border-b border-line pb-1.5 last:border-0">
              <span className="truncate">{c.company_name} <span className={HINT_CLS}>· {c.videos} videos</span></span>
              <span className="tabular-nums font-semibold">${c.usd.toFixed(2)}</span>
            </div>
          ))}
        </div>
        <div className="grid gap-1.5 content-start">
          <p className="m-0 text-[0.8125rem] font-semibold text-muted uppercase tracking-wide">By AI model</p>
          {d.by_model.length === 0 && <p className={`${HINT_CLS} m-0`}>No paid videos yet.</p>}
          {d.by_model.map((m) => (
            <div key={m.model} className="flex justify-between gap-3 text-[0.875rem] border-b border-line pb-1.5 last:border-0">
              <span className="truncate">{m.label} <span className={HINT_CLS}>· {m.videos}</span></span>
              <span className="tabular-nums font-semibold">${m.usd.toFixed(2)}</span>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

function fmtDate(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  } catch {
    return iso;
  }
}

function fmtWhen(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  } catch {
    return iso;
  }
}

function toDateInput(d) {
  return d.toISOString().slice(0, 10);
}

function addDays(dateStr, days) {
  const d = dateStr ? new Date(`${dateStr}T00:00:00Z`) : new Date();
  d.setUTCDate(d.getUTCDate() + Number(days || 0));
  return toDateInput(d);
}

function daysBetween(a, b) {
  const d = (new Date(b) - new Date(a)) / 86400000;
  return Number.isFinite(d) ? Math.max(0, Math.round(d)) : 0;
}

function licenseTone(status) {
  if (status === "active") return "ok";
  if (status === "scheduled") return "";
  if (status === "none") return "warn";
  return "err";
}

function Kpi({ icon, label, value, hint, tone = "brand" }) {
  const ring =
    tone === "warn"
      ? "bg-warn-soft text-warn"
      : tone === "ok"
        ? "bg-ok-soft text-ok"
        : tone === "err"
          ? "bg-danger-soft text-danger"
          : "gold-fill border";
  return (
    <div className={`${PANEL_CLS} flex items-center gap-4`}>
      <span className={`grid place-items-center w-12 h-12 rounded-[14px] shrink-0 ${ring}`}>
        <UiIcon name={icon} size={20} />
      </span>
      <div className="min-w-0">
        <div className="text-[1.75rem] font-display font-semibold leading-none text-ink tabular-nums">{value}</div>
        <div className="text-[0.8125rem] font-semibold text-muted mt-1">{label}</div>
        {hint ? <div className={HINT_CLS}>{hint}</div> : null}
      </div>
    </div>
  );
}

/** Tier + period + from/to editor. "To" follows the period unless the admin edits it. */
function LicenseEditor({ catalog, current, onSave, saving, compact = false }) {
  const tiers = catalog?.tiers || [];
  const periods = catalog?.periods || [];
  const [tierId, setTierId] = useState(() => {
    const match = tiers.find((t) => t.code === current?.tier);
    return String(match?.id || tiers[1]?.id || tiers[0]?.id || "");
  });
  const [period, setPeriod] = useState(current?.period || "quarterly");
  // Start from the client's current license when there is one, so "Change" shows what they have now.
  const hasCurrent = Boolean(current?.has_license && current?.starts_at && current?.expires_at);
  const [from, setFrom] = useState(() => (hasCurrent ? String(current.starts_at).slice(0, 10) : toDateInput(new Date())));
  const [to, setTo] = useState(() =>
    hasCurrent
      ? String(current.expires_at).slice(0, 10)
      : addDays(toDateInput(new Date()), periods.find((p) => p.code === (current?.period || "quarterly"))?.days || 90)
  );
  const [toTouched, setToTouched] = useState(hasCurrent);
  const [note, setNote] = useState("");

  useEffect(() => {
    if (toTouched) return;
    const days = periods.find((p) => p.code === period)?.days || 90;
    setTo(addDays(from, days));
  }, [period, from, toTouched, periods]);

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSave({ package_id: Number(tierId), billing_period: period, starts_at: from, expires_at: to, note });
      }}
      className={`grid gap-3 ${compact ? "grid-cols-[1fr_1fr_1fr_1fr_auto_auto] max-[1000px]:grid-cols-2" : "grid-cols-2 max-[720px]:grid-cols-1"} items-end`}
    >
      <label>
        License tier
        <select value={tierId} onChange={(e) => setTierId(e.target.value)}>
          {tiers.map((t) => (
            <option key={t.id} value={t.id}>
              {t.label} · {t.max_platforms} platform{t.max_platforms === 1 ? "" : "s"}
              {t.allow_paid_ai ? " · AI video" : ""}
            </option>
          ))}
        </select>
      </label>
      <label>
        Duration
        <select value={period} onChange={(e) => { setPeriod(e.target.value); setToTouched(false); }}>
          {periods.map((p) => (
            <option key={p.code} value={p.code}>
              {p.label}
            </option>
          ))}
        </select>
      </label>
      <label>
        From
        <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} required />
      </label>
      <label>
        To
        <input
          type="date"
          value={to}
          min={from}
          onChange={(e) => {
            setTo(e.target.value);
            setToTouched(true);
          }}
          required
        />
      </label>
      <div className={`${compact ? "" : "col-span-full"} text-[0.8125rem] text-muted`}>
        <span className="inline-flex items-center gap-1.5 rounded-full bg-brand-soft text-brand-text font-semibold px-2.5 py-1">
          <UiIcon name="history" size={13} /> {daysBetween(from, to)} days
        </span>
        {hasCurrent && (
          <button
            type="button"
            className="ml-2 text-[0.8125rem] font-semibold text-brand-text underline bg-transparent"
            onClick={() => {
              const start = String(current.expires_at).slice(0, 10);
              setFrom(start);
              setTo(addDays(start, periods.find((p) => p.code === period)?.days || 90));
              setToTouched(true);
            }}
          >
            Renew from the end date
          </button>
        )}
        {!compact && <span className="ml-2">Reminders go out automatically before it ends.</span>}
      </div>
      {!compact && (
        <label className="col-span-full">
          Note (optional)
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Paid by bank transfer, invoice #" />
        </label>
      )}
      <div className={compact ? "" : "col-span-full"}>
        <button type="submit" className={BTN_PRIMARY} disabled={saving || !tierId}>
          {saving ? <span className={SPINNER_CLS} aria-hidden="true" /> : <UiIcon name="license" size={15} />}
          Save license
        </button>
      </div>
    </form>
  );
}

function AccountPanel({ clientId, profile, onBanner, onChanged }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(null);
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState(false);

  async function openEditor() {
    setOpen((v) => !v);
    if (form) return;
    const res = await apiGet(`/api/admin/companies/${clientId}/data`, { cache: "no-store" });
    const pr = res.ok ? res.data.profile || {} : profile || {};
    setForm({
      company_name: pr.company_name || "",
      contact_number: pr.contact_number || "",
      website: pr.website || "",
      what_they_do: pr.what_they_do || "",
      audience: pr.audience || "",
      offer: pr.offer || "",
      proof: pr.proof || "",
      voice: pr.voice || "",
      brand_colors: pr.brand_colors || "",
    });
  }

  async function run(fn, okMsg) {
    setBusy(true);
    try {
      const { resp, data, ok } = await fn();
      if (!ok || okMsg !== null) {
        onBanner({ message: ok ? data.message || okMsg || "Done." : apiError(resp, data, "That didn't work."), kind: ok ? "ok" : "error" });
      }
      if (ok) onChanged?.();
      return ok ? data : null;
    } finally {
      setBusy(false);
    }
  }

  const suspended = profile?.approval_status === "suspended";
  return (
    <section className={`${PANEL_CLS} grid gap-4`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className={`${SECTION_TITLE_CLS} mb-1`}>Account &amp; profile</h3>
          <p className={`${HINT_CLS} m-0`}>Edit {profile?.company_name || "this client"}'s details, reset their password or pause the account.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button type="button" className={BTN_GHOST} onClick={openEditor}>
            <UiIcon name="settings" size={14} /> {open ? "Close editor" : "Edit profile"}
          </button>
          {suspended ? (
            <button type="button" className={BTN_GHOST} disabled={busy}
              onClick={() => run(() => apiPost(`/api/admin/users/${clientId}/reactivate`, {}), "Account reactivated.")}>
              Reactivate
            </button>
          ) : (
            <button type="button" className={BTN_GHOST} disabled={busy}
              onClick={() => window.confirm(`Pause ${profile?.company_name}? They won't be able to sign in until you reactivate them.`) &&
                run(() => apiPost(`/api/admin/users/${clientId}/suspend`, { reason: "Suspended by admin" }), "Account suspended.")}>
              Suspend
            </button>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-2 rounded-[12px] border border-line bg-surface-2 p-3">
        <label className="flex-1 min-w-[220px]">
          New password for {profile?.company_name || "this client"}
          <input type="password" value={pw} onChange={(e) => setPw(e.target.value)} placeholder="At least 8 characters" autoComplete="new-password" />
        </label>
        <button type="button" className={BTN_PRIMARY} disabled={busy || pw.trim().length < 8}
          onClick={async () => {
            if (await run(() => apiPost(`/api/admin/users/${clientId}/set-password`, { new_password: pw, generate_temporary: false }), "Password updated.")) setPw("");
          }}>
          Set password
        </button>
        <button type="button" className={BTN_GHOST} disabled={busy}
          onClick={async () => {
            const d = await run(() => apiPost(`/api/admin/users/${clientId}/set-password`, { generate_temporary: true }), null);
            if (d?.temporary_password) onBanner({ message: `Temporary password: ${d.temporary_password} (they must change it at next sign-in).`, kind: "ok" });
          }}>
          Generate temporary password
        </button>
      </div>

      {open && form && (
        <form
          className="grid grid-cols-2 max-[760px]:grid-cols-1 gap-3"
          onSubmit={async (e) => {
            e.preventDefault();
            if (await run(() => apiPatch(`/api/admin/users/${clientId}`, form), "Profile saved.")) setOpen(false);
          }}
        >
          {[
            ["company_name", "Company name"],
            ["contact_number", "WhatsApp / phone"],
            ["website", "Website"],
            ["brand_colors", "Brand colours"],
          ].map(([k, label]) => (
            <label key={k}>
              {label}
              <input value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} />
            </label>
          ))}
          {[
            ["what_they_do", "What they do"],
            ["audience", "Who they serve"],
            ["offer", "What they offer"],
            ["proof", "Proof points"],
            ["voice", "Voice"],
          ].map(([k, label]) => (
            <label key={k} className={k === "voice" ? "" : "col-span-full"}>
              {label}
              <textarea rows={2} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} />
            </label>
          ))}
          <div className="col-span-full flex gap-2">
            <button type="submit" className={BTN_PRIMARY} disabled={busy}>Save profile</button>
            <button type="button" className={BTN_GHOST} onClick={() => setOpen(false)}>Cancel</button>
          </div>
        </form>
      )}
    </section>
  );
}

function ExpiringPanel({ onBanner }) {
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    const { data: d, ok } = await apiGet("/api/admin/licenses/expiring?days=30", { cache: "no-store" });
    if (ok) setData(d);
  }, []);
  useEffect(() => {
    load();
  }, [load]);
  async function runNow() {
    setBusy(true);
    try {
      const { resp, data: d, ok } = await apiPost("/api/admin/license-reminders/run", {});
      const n = d?.sent?.length || 0;
      onBanner({
        message: ok ? (n ? `Sent ${n} reminder${n === 1 ? "" : "s"}${d.email_configured ? " by email and in-app" : " in-app (email isn't set up)"}.` : "No reminders were due right now.") : apiError(resp, d, "Could not send reminders."),
        kind: ok ? "ok" : "error",
      });
      load();
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className={`${PANEL_CLS} grid gap-3`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className={`${SECTION_TITLE_CLS} mb-1`}>Ending in the next 30 days</h3>
          <p className={`${HINT_CLS} m-0`}>
            Automatic reminders to the client and to you: Demo 2 and 1 days before · Quarterly 7 days · Semi-annual 15 and 7 days · Annual 30 and 15 days.
            {data && !data.email_configured ? " Email isn't set up (SMTP), so reminders are in-app only." : ""}
          </p>
        </div>
        <button type="button" className={BTN_GHOST} onClick={runNow} disabled={busy}>
          {busy ? <span className={SPINNER_CLS} aria-hidden="true" /> : <UiIcon name="bell" size={14} />} Send due reminders now
        </button>
      </div>
      {data && data.items.length === 0 && <p className={`${HINT_CLS} m-0`}>No license ends in the next 30 days.</p>}
      <div className="grid gap-2">
        {(data?.items || []).map((r) => (
          <div key={r.company_id} className="flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-line bg-surface-2 px-3.5 py-2.5">
            <div>
              <span className="font-semibold">{r.company_name}</span>
              <span className={`${HINT_CLS} ml-2`}>{r.tier_label} · {r.period_label} · ends {fmtDate(r.expires_at)}</span>
            </div>
            <span className={statusPillClass(r.days_left <= 2 ? "err" : r.days_left <= 7 ? "warn" : "")}>
              {r.days_left} day{r.days_left === 1 ? "" : "s"} left
            </span>
          </div>
        ))}
      </div>
    </section>
  );
}

function ClientWorkspace({ clientId, catalog, isSuperAdmin, onBanner, onChanged }) {
  const navigate = useNavigate();
  const { refreshMe } = useAuth();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [view, setView] = useState("posts");
  const [reason, setReason] = useState("");

  const load = useCallback(async () => {
    if (!clientId) return;
    setLoading(true);
    try {
      const { resp, data: d, ok } = await apiGet(`/api/admin/clients/${clientId}/overview`, { cache: "no-store" });
      if (!ok) {
        onBanner({ message: apiError(resp, d, "Could not load this client."), kind: "error" });
        return;
      }
      setData(d);
    } finally {
      setLoading(false);
    }
  }, [clientId, onBanner]);

  useEffect(() => {
    setData(null);
    load();
  }, [load]);

  async function saveLicense(body) {
    setSaving(true);
    try {
      const { resp, data: d, ok } = await apiPost(`/api/admin/licenses/${clientId}`, body);
      onBanner({
        message: ok ? `License saved: ${d.license.tier_label}, ${d.license.period_label}.` : apiError(resp, d, "Could not save the license."),
        kind: ok ? "ok" : "error",
      });
      if (ok) {
        load();
        onChanged?.();
      }
    } finally {
      setSaving(false);
    }
  }

  async function workAsClient() {
    const { resp, data: d, ok } = await apiPost(`/api/admin/impersonate/${clientId}`, {});
    if (!ok) {
      onBanner({ message: apiError(resp, d, "Could not open the client workspace."), kind: "error" });
      return;
    }
    await refreshMe();
    navigate("/create?platform=instagram_reels&format=image");
  }

  async function requestAccess() {
    const { resp, data: d, ok } = await apiPost(`/api/admin/clients/${clientId}/data-access`, { reason });
    onBanner({ message: ok ? d.message : apiError(resp, d, "Could not send the request."), kind: ok ? "ok" : "error" });
    if (ok) {
      setReason("");
      load();
    }
  }

  async function approveAccount() {
    const { resp, data: d, ok } = await apiPost(`/api/admin/users/${clientId}/approve`, {});
    onBanner({ message: ok ? "Account approved." : apiError(resp, d, "Could not approve."), kind: ok ? "ok" : "error" });
    if (ok) {
      load();
      onChanged?.();
    }
  }

  if (!clientId) {
    return (
      <div className={`${PANEL_CLS} grid place-items-center text-center py-14 gap-2`}>
        <UiIcon name="users" size={28} />
        <p className="m-0 font-semibold">Choose a client above</p>
        <p className={`${HINT_CLS} m-0`}>Their license, content, publishing results and approvals appear here.</p>
      </div>
    );
  }
  if (loading && !data) {
    return (
      <p className={HINT_CLS}>
        <span className={SPINNER_CLS} aria-hidden="true" /> Loading client…
      </p>
    );
  }
  if (!data) return null;
  const p = data.profile || {};
  const lic = data.license || {};
  const st = data.stats || {};
  const access = data.data_access || {};

  return (
    <div className="grid gap-5">
      <section className={`${PANEL_CLS} grid gap-5`}>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-center gap-4 min-w-0">
            <span className="grid place-items-center w-14 h-14 rounded-[16px] gold-fill border text-xl font-display font-semibold shrink-0">
              {(p.company_name || "?").slice(0, 1).toUpperCase()}
            </span>
            <div className="min-w-0">
              <h2 className="m-0 text-[1.375rem] text-ink truncate">{p.company_name}</h2>
              <p className={`${HINT_CLS} m-0`}>
                {p.email}
                {p.website ? ` · ${p.website}` : ""} · client since {fmtDate(p.created_at)}
              </p>
              <div className="flex flex-wrap gap-1.5 mt-2">
                <span className={statusPillClass(p.approval_status === "approved" ? "ok" : p.approval_status === "pending_approval" ? "warn" : "err")}>
                  {String(p.approval_status || "").replace("_", " ")}
                </span>
                <span className={statusPillClass(licenseTone(lic.status))}>
                  {lic.tier_label} · {lic.status === "none" ? "no license" : lic.status}
                </span>
              </div>
            </div>
          </div>
          <div className="flex flex-wrap gap-2">
            {p.approval_status === "pending_approval" && (
              <button type="button" className={BTN_PRIMARY} onClick={approveAccount}>
                Approve account
              </button>
            )}
            {isSuperAdmin && (
              <button type="button" className={BTN_PRIMARY} onClick={workAsClient}>
                <UiIcon name="create" size={15} /> Create content for this client
              </button>
            )}
          </div>
        </div>
        <div className="grid grid-cols-6 max-[1100px]:grid-cols-3 max-[600px]:grid-cols-2 gap-3">
          {[
            ["Posts", st.posts],
            ["Published", st.published_posts],
            ["Videos", st.videos],
            ["Videos ready", st.completed_videos],
            ["Publications", st.publications],
            ["AI spend", `$${Number(st.ai_spend_usd || 0).toFixed(2)}`],
          ].map(([k, v]) => (
            <div key={k} className="rounded-[12px] border border-line bg-surface-2 px-3 py-2.5">
              <div className="text-[1.25rem] font-semibold tabular-nums text-ink">{v ?? 0}</div>
              <div className="text-[0.75rem] text-muted font-semibold">{k}</div>
            </div>
          ))}
        </div>
      </section>

      <AccountPanel clientId={clientId} profile={p} onBanner={onBanner} onChanged={() => { load(); onChanged?.(); }} />

      <div className="grid grid-cols-[minmax(0,1.1fr)_minmax(0,1fr)] max-[1000px]:grid-cols-1 gap-5">
        <section className={`${PANEL_CLS} grid gap-4 content-start`}>
          <h3 className={SECTION_TITLE_CLS}>License</h3>
          {lic.has_license ? (
            <div className="grid grid-cols-4 max-[600px]:grid-cols-2 gap-3">
              <div>
                <div className={HINT_CLS}>Tier</div>
                <div className="font-semibold">{lic.tier_label}</div>
              </div>
              <div>
                <div className={HINT_CLS}>Duration</div>
                <div className="font-semibold">{lic.period_label}</div>
                {lic.total_days ? <div className={HINT_CLS}>{lic.total_days} days</div> : null}
              </div>
              <div>
                <div className={HINT_CLS}>From → To</div>
                <div className="font-semibold">
                  {fmtDate(lic.starts_at)} → {fmtDate(lic.expires_at)}
                </div>
              </div>
              <div>
                <div className={HINT_CLS}>Days left</div>
                <div className="font-semibold tabular-nums">{lic.status === "scheduled" ? "starts later" : lic.days_remaining}</div>
                {lic.total_days && lic.status === "active" ? (
                  <div className="mt-1 h-1.5 w-24 rounded-full bg-sunken overflow-hidden">
                    <div className="h-full rounded-full" style={{ width: `${Math.min(100, (lic.days_remaining / lic.total_days) * 100)}%`, background: "linear-gradient(90deg,var(--sec),var(--sec-2))" }} />
                  </div>
                ) : null}
              </div>
            </div>
          ) : (
            <p className={`${HINT_CLS} m-0`}>No license yet. Assign one below.</p>
          )}
          <LicenseEditor key={`${clientId}-${lic.subscription_id || 0}`} catalog={catalog} current={lic} onSave={saveLicense} saving={saving} />
          {(data.plan_requests || []).filter((r) => r.status === "pending").map((r) => (
            <p key={r.id} className="m-0 rounded-[10px] bg-warn-soft px-3 py-2 text-[0.8125rem]">
              Client asked for <strong>{r.tier_label}</strong> · {r.period_label} ({fmtWhen(r.created_at)}). Approve it in the
              Approvals tab, or set the license above.
            </p>
          ))}
        </section>

        <section className={`${PANEL_CLS} grid gap-3 content-start`}>
          <h3 className={SECTION_TITLE_CLS}>Confidential data</h3>
          {access.granted ? (
            data.confidential ? (
              <div className="grid gap-3">
                <p className="m-0 rounded-[10px] bg-ok-soft px-3 py-2 text-[0.8125rem]">
                  Access granted by the client until {fmtWhen(access.expires_at)}.
                </p>
                <div className="grid gap-1.5">
                  {(data.confidential.connected_accounts || []).map((a) => (
                    <div key={a.label} className="flex items-center justify-between gap-2 text-[0.875rem] border-b border-line pb-1.5">
                      <span className="font-semibold">{a.label}</span>
                      <span className={HINT_CLS}>
                        {a.status === "connected" ? a.account_name || "connected" : a.status.replace(/_/g, " ")}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <p className={HINT_CLS}>Granted. Only super admins can view it.</p>
            )
          ) : (
            <div className="grid gap-3">
              <div className="flex items-start gap-3 rounded-[12px] border border-line bg-surface-2 p-3">
                <span className="grid place-items-center w-9 h-9 rounded-full bg-warn-soft text-warn shrink-0">
                  <UiIcon name="lock" size={15} />
                </span>
                <p className="m-0 text-[0.875rem]">
                  Connected accounts, unpublished drafts and video briefs stay hidden until the client allows access from their
                  notifications. Access lasts 24 hours.
                </p>
              </div>
              {access.pending ? (
                <p className={`${HINT_CLS} m-0`}>Request sent. Waiting for the client.</p>
              ) : (
                <div className="flex flex-wrap gap-2 items-end">
                  <label className="flex-1 min-w-[180px]">
                    Reason
                    <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Fix Instagram publishing" />
                  </label>
                  <button type="button" className={BTN_GHOST} onClick={requestAccess}>
                    <UiIcon name="key" size={14} /> Request access
                  </button>
                </div>
              )}
            </div>
          )}
        </section>
      </div>

      <section className={`${PANEL_CLS} grid gap-4`}>
        <div className="flex flex-wrap gap-1.5">
          {[
            ["posts", `Image posts (${(data.drafts || []).length})`],
            ["videos", `Videos (${(data.videos || []).length})`],
            ["pubs", `Publishing (${(data.publications || []).length})`],
            ["approvals", `Approvals (${(data.approvals || []).length})`],
          ].map(([k, label]) => (
            <button
              key={k}
              type="button"
              onClick={() => setView(k)}
              className={`rounded-full px-3 py-1.5 text-[0.8125rem] font-semibold border transition-colors ${
                view === k ? "gold-fill" : "border-line bg-surface text-muted hover:text-ink"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {view === "posts" && (
          <div className="grid grid-cols-4 max-[1000px]:grid-cols-3 max-[640px]:grid-cols-2 gap-3">
            {(data.drafts || []).length === 0 && <p className={HINT_CLS}>No image posts yet.</p>}
            {(data.drafts || []).map((d) => (
              <figure key={d.id} className="m-0 rounded-[12px] overflow-hidden border border-line bg-surface-2">
                {access.granted || d.linkedin_post_id ? (
                  <img src={`/media/${d.id}`} alt="" className="w-full aspect-square object-cover" loading="lazy" />
                ) : (
                  <div className="w-full aspect-square grid place-items-center text-muted bg-sunken">
                    <UiIcon name="lock" size={20} />
                  </div>
                )}
                <figcaption className="p-2.5 grid gap-1">
                  <span className="text-[0.75rem] line-clamp-2" data-no-translate>{d.caption}</span>
                  <span className={HINT_CLS}>
                    {fmtDate(d.created_at)} · {d.linkedin_post_id ? "published" : d.approved ? "approved" : "draft"}
                  </span>
                </figcaption>
              </figure>
            ))}
          </div>
        )}
        {view === "videos" && (
          <table className="w-full border-collapse text-left text-[0.8125rem]">
            <thead>
              <tr className="text-muted">
                <th className="py-2">#</th>
                <th>Brief</th>
                <th>Status</th>
                <th>Model</th>
                <th>Cost</th>
                <th>Created</th>
              </tr>
            </thead>
            <tbody>
              {(data.videos || []).map((v) => (
                <tr key={v.id} className="border-t border-line">
                  <td className="py-2 tabular-nums">{v.id}</td>
                  <td className="max-w-[340px] truncate">{v.prompt}</td>
                  <td>
                    <span className={statusPillClass(v.status === "completed" ? "ok" : v.status === "failed" ? "err" : "warn")}>{v.status}</span>
                  </td>
                  <td className="text-muted truncate max-w-[180px]">{String(v.model || "").split("/").slice(-2).join("/")}</td>
                  <td className="tabular-nums">${Number(v.actual_cost_usd || v.estimated_cost_usd || 0).toFixed(2)}</td>
                  <td className="text-muted">{fmtDate(v.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {view === "pubs" && (
          <table className="w-full border-collapse text-left text-[0.8125rem]">
            <thead>
              <tr className="text-muted">
                <th className="py-2">Platform</th>
                <th>Status</th>
                <th>Link / error</th>
                <th>When</th>
              </tr>
            </thead>
            <tbody>
              {(data.publications || []).map((r, i) => (
                <tr key={i} className="border-t border-line">
                  <td className="py-2">
                    <span className="inline-flex items-center gap-2">
                      <PlatformIcon platform={r.platform} size="xs" /> {PLATFORM_LABEL[r.platform] || r.platform}
                    </span>
                  </td>
                  <td>
                    <span className={statusPillClass(r.status === "published" ? "ok" : r.status === "failed" ? "err" : "warn")}>{r.status}</span>
                  </td>
                  <td className="max-w-[380px] truncate">
                    {r.external_url ? (
                      <a href={r.external_url} target="_blank" rel="noreferrer">
                        {r.external_url}
                      </a>
                    ) : (
                      <span className="text-danger">{r.error_message}</span>
                    )}
                  </td>
                  <td className="text-muted">{fmtWhen(r.published_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {view === "approvals" && (
          <div className="grid gap-2">
            {(data.approvals || []).length === 0 && <p className={HINT_CLS}>No posts sent for approval yet.</p>}
            {(data.approvals || []).map((a) => (
              <div key={a.id} className="flex flex-wrap items-center justify-between gap-3 rounded-[12px] border border-line bg-surface-2 px-3 py-2.5">
                <div className="min-w-0">
                  <div className="font-semibold text-[0.875rem] truncate max-w-[520px]" data-no-translate>{a.caption}</div>
                  <div className={HINT_CLS}>
                    {(a.platforms || []).map((x) => PLATFORM_LABEL[x] || x).join(", ")} · sent {fmtWhen(a.created_at)}
                    {a.client_note ? ` · client: “${a.client_note}”` : ""}
                  </div>
                </div>
                <span className={statusPillClass(a.status === "published" || a.status === "approved" ? "ok" : a.status === "pending" ? "warn" : "err")}>
                  {a.status}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

function ApprovalsTab({ catalog, onBanner, refreshAll }) {
  const [requests, setRequests] = useState([]);
  const [signups, setSignups] = useState([]);
  const [content, setContent] = useState([]);
  const [busy, setBusy] = useState(null);

  const load = useCallback(async () => {
    const [r1, r2, r3] = await Promise.all([
      apiGet("/api/admin/plan-requests?status=pending", { cache: "no-store" }),
      apiGet("/api/admin/users", { cache: "no-store" }),
      apiGet("/api/admin/approvals", { cache: "no-store" }),
    ]);
    if (r1.ok) setRequests(r1.data.requests || []);
    if (r2.resp.ok) setSignups((r2.data.users || []).filter((u) => u.approval_status === "pending_approval"));
    if (r3.ok) setContent(r3.data.approvals || []);
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  async function decide(req, approve) {
    setBusy(`r${req.id}`);
    try {
      const { resp, data, ok } = await apiPost(`/api/admin/plan-requests/${req.id}/decide`, { approve });
      onBanner({
        message: ok ? (approve ? `Approved: ${req.company_name} is on ${req.tier_label}, ${req.period_label}.` : "Request declined.") : apiError(resp, data, "Could not save."),
        kind: ok ? "ok" : "error",
      });
      load();
      refreshAll();
    } finally {
      setBusy(null);
    }
  }

  async function account(u, action) {
    setBusy(`u${u.id}`);
    try {
      const { resp, data, ok } = await apiPost(`/api/admin/users/${u.id}/${action}`, action === "reject" ? { reason: "Not approved" } : {});
      onBanner({ message: ok ? `Account ${action === "approve" ? "approved" : "rejected"}.` : apiError(resp, data, "Could not save."), kind: ok ? "ok" : "error" });
      load();
      refreshAll();
    } finally {
      setBusy(null);
    }
  }

  const reqCompanyIds = new Set(requests.map((r) => r.company_id));
  return (
    <div className="grid gap-6">
      <section>
        <h2 className={SECTION_TITLE_CLS}>Plan requests ({requests.length})</h2>
        {requests.length === 0 ? (
          <p className={HINT_CLS}>No plan requests waiting.</p>
        ) : (
          <div className="grid gap-3">
            {requests.map((r) => (
              <div key={r.id} className={`${PANEL_CLS} flex flex-wrap items-center justify-between gap-3`}>
                <div className="min-w-0">
                  <div className="font-semibold">{r.company_name}</div>
                  <div className={HINT_CLS}>
                    {r.email} · wants <strong className="text-ink">{r.tier_label}</strong> · {r.period_label} · {fmtWhen(r.created_at)}
                    {r.approval_status === "pending_approval" ? " · new account (approving also activates it)" : ""}
                  </div>
                </div>
                <div className="flex gap-2">
                  <button type="button" className={BTN_PRIMARY} disabled={busy === `r${r.id}`} onClick={() => decide(r, true)}>
                    Approve from today
                  </button>
                  <button type="button" className={BTN_GHOST} disabled={busy === `r${r.id}`} onClick={() => decide(r, false)}>
                    Decline
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section>
        <h2 className={SECTION_TITLE_CLS}>New accounts ({signups.filter((u) => !reqCompanyIds.has(u.id)).length})</h2>
        {signups.filter((u) => !reqCompanyIds.has(u.id)).length === 0 ? (
          <p className={HINT_CLS}>No accounts waiting for approval.</p>
        ) : (
          <div className="grid gap-3">
            {signups
              .filter((u) => !reqCompanyIds.has(u.id))
              .map((u) => (
                <div key={u.id} className={`${PANEL_CLS} flex flex-wrap items-center justify-between gap-3`}>
                  <div>
                    <div className="font-semibold">{u.company_name}</div>
                    <div className={HINT_CLS}>
                      {u.email} · {u.account_type} · registered {fmtWhen(u.created_at)}
                    </div>
                  </div>
                  <div className="flex gap-2">
                    <button type="button" className={BTN_PRIMARY} disabled={busy === `u${u.id}`} onClick={() => account(u, "approve")}>
                      Approve
                    </button>
                    <button type="button" className={BTN_GHOST} disabled={busy === `u${u.id}`} onClick={() => account(u, "reject")}>
                      Reject
                    </button>
                  </div>
                </div>
              ))}
          </div>
        )}
      </section>

      <section>
        <h2 className={SECTION_TITLE_CLS}>Posts sent to clients</h2>
        {content.length === 0 ? (
          <p className={HINT_CLS}>
            Use “Create content for this client” on the Clients tab, then “Send to client for approval”.
          </p>
        ) : (
          <div className={`${PANEL_CLS} p-0 overflow-hidden`}>
            <table className="w-full border-collapse text-left text-[0.8125rem]">
              <thead>
                <tr className="text-muted">
                  <th className="py-2.5 px-4">Client</th>
                  <th>Post</th>
                  <th>Platforms</th>
                  <th>Status</th>
                  <th className="pr-4">Sent</th>
                </tr>
              </thead>
              <tbody>
                {content.map((a) => (
                  <tr key={a.id} className="border-t border-line">
                    <td className="py-2.5 px-4 font-semibold">{a.company_name}</td>
                    <td className="max-w-[320px] truncate" data-no-translate>{a.caption}</td>
                    <td>{(a.platforms || []).map((x) => PLATFORM_LABEL[x] || x).join(", ")}</td>
                    <td>
                      <span className={statusPillClass(a.status === "published" || a.status === "approved" ? "ok" : a.status === "pending" ? "warn" : "err")}>
                        {a.status}
                      </span>
                    </td>
                    <td className="pr-4 text-muted">{fmtWhen(a.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

export default function ControlCenterPage() {
  useDocumentTitle("Control Center");
  const { isSuperAdmin, flash } = useAuth();
  const [tab, setTab] = useState(() => (window.location.hash || "#overview").slice(1));
  const location = useLocation();
  useEffect(() => {
    if (location.hash) setTab(location.hash === "#inbox" ? "overview" : location.hash.slice(1));
  }, [location.hash]);
  const [banner, setBanner] = useState(null);
  const [catalog, setCatalog] = useState(null);
  const [clients, setClients] = useState([]);
  const [licenses, setLicenses] = useState([]);
  const [overview, setOverview] = useState(null);
  const [clientId, setClientId] = useState("");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState(null);
  const [savingLic, setSavingLic] = useState(false);

  const refreshAll = useCallback(async () => {
    const [c, cl, li, ov] = await Promise.all([
      apiGet("/api/admin/catalog", { cache: "no-store" }),
      apiGet("/api/admin/clients", { cache: "no-store" }),
      apiGet("/api/admin/licenses", { cache: "no-store" }),
      apiGet("/api/admin/overview", { cache: "no-store" }),
    ]);
    if (c.ok) setCatalog(c.data);
    if (cl.ok) setClients(cl.data.clients || []);
    if (li.ok) setLicenses(li.data.licenses || []);
    if (ov.resp.ok) setOverview(ov.data);
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  const navigateTo = useNavigate();
  useEffect(() => {
    if (location.hash !== `#${tab}`) navigateTo({ hash: `#${tab}` }, { replace: true });
  }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const onHash = () => setTab((window.location.hash || "#overview").slice(1));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const tabs = TABS.filter((t) => !t.superOnly || isSuperAdmin);
  const stats = useMemo(() => {
    const active = licenses.filter((l) => l.status === "active").length;
    const expiring = licenses.filter((l) => l.status === "active" && l.days_remaining <= 14).length;
    const noLicense = licenses.filter((l) => l.status === "none" || l.status === "expired").length;
    return { active, expiring, noLicense };
  }, [licenses]);

  const filteredLicenses = licenses.filter(
    (l) => !search || `${l.company_name} ${l.email}`.toLowerCase().includes(search.toLowerCase())
  );

  async function saveInlineLicense(companyId, body) {
    setSavingLic(true);
    try {
      const { resp, data, ok } = await apiPost(`/api/admin/licenses/${companyId}`, body);
      setBanner({ message: ok ? "License saved." : apiError(resp, data, "Could not save the license."), kind: ok ? "ok" : "error" });
      if (ok) {
        setEditing(null);
        refreshAll();
      }
    } finally {
      setSavingLic(false);
    }
  }

  return (
    <>
      <header className={PAGE_HEAD_CLS}>
        <div>
          <h1 className="m-0">{isSuperAdmin ? "Control Center" : "Admin Console"}</h1>
          <p className="m-0 text-side-muted text-[0.8125rem]">
            Clients, licenses, approvals and everything they publish, in one place.
          </p>
        </div>
        <div className="flex gap-2 text-side-ink text-xs">
          <span className="rounded-full border border-side-line bg-white/5 px-3 py-1">{clients.length} client{clients.length === 1 ? "" : "s"}</span>
          <span className="rounded-full border border-side-line bg-white/5 px-3 py-1">{stats.active} active license{stats.active === 1 ? "" : "s"}</span>
        </div>
      </header>
      <FlashBanner flash={banner || flash} />

      <nav className="flex flex-wrap gap-1.5 mb-5 p-1 rounded-[14px] border border-line bg-surface w-fit" aria-label="Control center sections">
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setTab(t.id)}
            aria-current={tab === t.id ? "page" : undefined}
            className={`inline-flex items-center gap-2 rounded-[10px] px-3.5 py-2 text-[0.8125rem] font-semibold transition-all ${
              tab === t.id ? "gold-fill border shadow-sm" : "text-muted hover:text-ink hover:bg-surface-2"
            }`}
          >
            <UiIcon name={t.icon} size={14} />
            {t.label}
            {t.id === "approvals" && (overview?.pending_approvals || 0) > 0 && (
              <span className="min-w-[1.125rem] h-[1.125rem] px-1 rounded-full bg-danger text-white text-[0.625rem] grid place-items-center">
                {overview.pending_approvals}
              </span>
            )}
          </button>
        ))}
      </nav>

      {tab === "overview" && (
        <div className="grid gap-6">
          <div className="grid grid-cols-4 max-[1100px]:grid-cols-2 max-[600px]:grid-cols-1 gap-4">
            <Kpi icon="users" label="Clients" value={clients.length} hint={`${overview?.suspended_users || 0} suspended`} />
            <Kpi icon="license" label="Active licenses" value={stats.active} tone="ok" hint={`${stats.noLicense} without an active plan`} />
            <Kpi icon="bell" label="Waiting for approval" value={overview?.pending_approvals ?? 0} tone="warn" hint="New accounts" />
            <Kpi icon="history" label="Expiring in 14 days" value={stats.expiring} tone={stats.expiring ? "err" : "ok"} hint="Renew from Licenses" />
          </div>
          <div className="grid grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] max-[1000px]:grid-cols-1 gap-5">
            <section className={`${PANEL_CLS} grid gap-3 content-start`}>
              <h2 className={SECTION_TITLE_CLS}>Licenses at a glance</h2>
              {licenses.slice(0, 8).map((l) => (
                <button
                  key={l.company_id}
                  type="button"
                  onClick={() => {
                    setClientId(String(l.company_id));
                    setTab("clients");
                  }}
                  className="flex items-center justify-between gap-3 rounded-[12px] border border-line bg-surface-2 px-3 py-2.5 text-left hover:border-brand transition-colors"
                >
                  <span className="min-w-0">
                    <span className="block font-semibold truncate">{l.company_name}</span>
                    <span className={HINT_CLS}>
                      {l.tier_label}
                      {l.period_label ? ` · ${l.period_label}` : ""}
                      {l.expires_at ? ` · until ${fmtDate(l.expires_at)}` : ""}
                    </span>
                  </span>
                  <span className={statusPillClass(licenseTone(l.status))}>{l.status === "none" ? "no plan" : l.status}</span>
                </button>
              ))}
              {licenses.length === 0 && <p className={HINT_CLS}>No clients yet.</p>}
            </section>
            <section className={`${PANEL_CLS} grid gap-2 content-start`}>
              <h2 className={SECTION_TITLE_CLS}>Latest activity</h2>
              {(overview?.notifications || []).length === 0 && <p className={HINT_CLS}>Nothing new.</p>}
              {(overview?.notifications || []).slice(0, 10).map((n) => (
                <div key={n.id} className="flex gap-3 border-b border-line pb-2 last:border-0">
                  <span className="mt-1 w-2 h-2 rounded-full bg-accent shrink-0" />
                  <div className="min-w-0">
                    <p className="m-0 text-[0.875rem]">{n.message}</p>
                    <p className={`${HINT_CLS} m-0`}>{fmtWhen(n.created_at)}</p>
                  </div>
                </div>
              ))}
            </section>
          </div>
          {isSuperAdmin && <AiSpendPanel />}
          {isSuperAdmin && <HealthPanel />}
        </div>
      )}

      {tab === "clients" && (
        <div className="grid gap-5">
          <div className={`${PANEL_CLS} flex flex-wrap items-end gap-3`}>
            <label className="flex-1 min-w-[260px]">
              Client
              <select value={clientId} onChange={(e) => setClientId(e.target.value)}>
                <option value="">Select a client…</option>
                {clients.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.company_name} · {c.email} · {c.tier_label}
                    {c.approval_status === "pending_approval" ? " · awaiting approval" : ""}
                  </option>
                ))}
              </select>
            </label>
            <button type="button" className={BTN_GHOST} onClick={refreshAll}>
              Refresh
            </button>
          </div>
          <ClientWorkspace clientId={clientId} catalog={catalog} isSuperAdmin={isSuperAdmin} onBanner={setBanner} onChanged={refreshAll} />
        </div>
      )}

      {tab === "licenses" && (
        <div className="grid gap-4">
          <ExpiringPanel onBanner={setBanner} />
          <div className="flex flex-wrap items-end justify-between gap-3">
            <label className="min-w-[280px]">
              Search clients
              <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Name or email" />
            </label>
            <div className={HINT_CLS}>
              Durations: {(catalog?.periods || []).map((p) => p.label).join(" · ")}
            </div>
          </div>
          <div className={`${PANEL_CLS} p-0 overflow-x-auto`}>
            <table className="w-full border-collapse text-left text-[0.8125rem] min-w-[860px]">
              <thead>
                <tr className="text-muted">
                  <th className="py-3 px-4">Client</th>
                  <th>Tier</th>
                  <th>Duration</th>
                  <th>From</th>
                  <th>To</th>
                  <th>Days left</th>
                  <th>Status</th>
                  <th className="pr-4" />
                </tr>
              </thead>
              <tbody>
                {filteredLicenses.map((l) => (
                  <React.Fragment key={l.company_id}>
                    <tr className="border-t border-line">
                      <td className="py-3 px-4">
                        <div className="font-semibold">{l.company_name}</div>
                        <div className={HINT_CLS}>{l.email}</div>
                      </td>
                      <td className="font-semibold">{l.tier_label}</td>
                      <td>
                        {l.period_label || "—"}
                        {l.total_days ? <span className={`${HINT_CLS} block`}>{l.total_days} days</span> : null}
                      </td>
                      <td>{fmtDate(l.starts_at)}</td>
                      <td>{fmtDate(l.expires_at)}</td>
                      <td className="tabular-nums">{l.has_license ? l.days_remaining : "—"}</td>
                      <td>
                        <span className={statusPillClass(licenseTone(l.status))}>{l.status === "none" ? "no plan" : l.status}</span>
                      </td>
                      <td className="pr-4 text-right">
                        <button
                          type="button"
                          className={BTN_GHOST}
                          onClick={() => setEditing(editing === l.company_id ? null : l.company_id)}
                        >
                          {editing === l.company_id ? "Close" : l.has_license ? "Change" : "Assign"}
                        </button>
                      </td>
                    </tr>
                    {editing === l.company_id && (
                      <tr className="bg-brand-soft/40">
                        <td colSpan={8} className="px-4 py-4">
                          <LicenseEditor
                            compact
                            catalog={catalog}
                            current={l}
                            saving={savingLic}
                            onSave={(body) => saveInlineLicense(l.company_id, body)}
                          />
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
            {filteredLicenses.length === 0 && <p className={`${HINT_CLS} p-5 m-0`}>No clients match.</p>}
          </div>
        </div>
      )}

      {tab === "approvals" && <ApprovalsTab catalog={catalog} onBanner={setBanner} refreshAll={refreshAll} />}

      {tab === "credits" && (
        <Suspense fallback={<div className={SPINNER_CLS} />}>
          <CreditsTab isSuper={isSuperAdmin} onBanner={setBanner} />
        </Suspense>
      )}

      {(tab === "analytics" || tab === "tools") && (
        <Suspense
          fallback={
            <p className={HINT_CLS}>
              <span className={SPINNER_CLS} aria-hidden="true" /> Loading…
            </p>
          }
        >
          {tab === "analytics" ? <AnalyticsPage /> : <AdminToolsPage />}
        </Suspense>
      )}
    </>
  );
}

import React, { useEffect, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { apiError, apiGet, apiPost } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { AUTH_CARD_CLS, AUTH_LAYOUT_CLS, AUTH_MAIN_CLS, BTN_PRIMARY, CARD_CLS, HINT_CLS, SPINNER_CLS } from "../ui/classes";
import { UiIcon } from "./Icons";
import Sidebar from "./Sidebar";

// Route -> section mood (colours live in index.css under html[data-section]).
const SECTIONS = {
  "/dashboard": { key: "dashboard", title: "Dashboard", sub: "Your content at a glance" },
  "/create": { key: "create", title: "Create", sub: "Posts and videos for every channel" },
  "/history": { key: "history", title: "Content history", sub: "Everything you've made and published" },
  "/accounts": { key: "accounts", title: "Social accounts", sub: "Connected channels" },
  "/notifications": { key: "inbox", title: "Inbox & approvals", sub: "Posts and requests waiting for you" },
  "/admin": { key: "admin", title: "Control center", sub: "Clients, licenses and approvals" },
  "/integrations": { key: "integrations", title: "Platform setup", sub: "API keys and app credentials" },
  "/profile": { key: "settings", title: "Settings & security", sub: "Company profile, plan and sign-in" },
};

export function useSectionMood() {
  const { pathname } = useLocation();
  const sec = SECTIONS[pathname] || SECTIONS["/dashboard"];
  useEffect(() => {
    document.documentElement.setAttribute("data-section", sec.key);
  }, [sec.key]);
  return sec;
}

function AdminDeniedRedirect() {
  const { showFlash } = useAuth();
  useEffect(() => {
    showFlash("Only your workspace admin can open Platform setup.", "error");
  }, [showFlash]);
  return <Navigate to="/accounts" replace />;
}

function NotificationBell() {
  const { company, isAdmin, isSuperAdmin, impersonating } = useAuth();
  const [n, setN] = useState(0);
  const location = useLocation();
  // Staff (not working as a client) see the admin inbox; clients see their own inbox.
  const staff = (isAdmin || isSuperAdmin) && !impersonating;
  useEffect(() => {
    if (!company && !staff) return undefined;
    let alive = true;
    const load = () =>
      apiGet(staff ? "/api/admin/inbox/unread-count" : "/api/notifications/unread-count", { cache: "no-store" })
        .then(({ data, ok }) => {
          if (alive && ok) setN(staff ? data.unread || 0 : (data.unread || 0) + (data.pending_approvals || 0));
        })
        .catch(() => {});
    load();
    const t = window.setInterval(load, 30000);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [company, staff, location.pathname, location.hash]);
  if (!company && !staff) return null;
  return (
    <Link
      to={staff ? "/admin#inbox" : "/notifications"}
      title={staff ? "Admin inbox" : "Notifications and approvals"}
      aria-label={n ? `${n} new notifications` : "Notifications"}
      className={TOPBAR_BTN + " relative no-underline"}
    >
      <UiIcon name="bell" size={16} />
      {n > 0 && (
        <span className="absolute -top-1 -right-1 min-w-[1.15rem] h-[1.15rem] px-1 rounded-full bg-[#f43f5e] text-white text-[0.625rem] font-bold grid place-items-center ring-2 ring-[var(--canvas)]">
          {n > 99 ? "99+" : n}
        </span>
      )}
    </Link>
  );
}

const TOPBAR_BTN =
  "inline-grid place-items-center w-9 h-9 rounded-[11px] border border-line bg-surface backdrop-blur-md text-ink shadow-sm hover:border-brand-line hover:text-brand-text transition-all cursor-pointer";

function ImpersonationBanner({ company, email }) {
  const { refreshMe } = useAuth();
  const navigate = useNavigate();
  async function stop() {
    await apiPost("/api/admin/impersonate/stop", {});
    await refreshMe();
    navigate("/admin", { replace: true });
  }
  return (
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-[12px] border border-[color-mix(in_srgb,var(--warn)_45%,transparent)] bg-warn-soft px-4 py-2.5 text-[0.8125rem] text-ink shadow-sm">
      <span>
        <strong>Working as {company?.company_name || "client"}</strong>
        {email ? <span className="text-muted"> · signed in as {email}</span> : null}. Posts you prepare here are
        sent to the client for approval before anything is published.
      </span>
      <button type="button" onClick={stop} className="rounded-[7px] border border-line-strong bg-surface px-3 py-1 font-semibold hover:border-brand">
        Exit client view
      </button>
    </div>
  );
}

export function ProtectedRoute({ children, requireAdmin = false }) {
  const { loading, authenticated, isAdmin, company, subscription, mustChangePassword, refreshMe, themeMode, toggleThemeMode, impersonating, impersonatorEmail } = useAuth();
  const [curPw, setCurPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [confPw, setConfPw] = useState("");
  const [pwErr, setPwErr] = useState("");
  const [pwSaving, setPwSaving] = useState(false);
  const location = useLocation();
  const section = useSectionMood();
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return window.localStorage.getItem("postroom_sidebar_collapsed") === "1";
    } catch {
      return false;
    }
  });

  function toggleSidebar() {
    setCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem("postroom_sidebar_collapsed", next ? "1" : "0");
      } catch {
        // ignore storage restrictions
      }
      return next;
    });
  }

  if (loading) {
    return (
      <main className="mx-auto max-w-[1200px] pt-8 pb-16 px-[clamp(1rem,3.2vw,2.5rem)]">
        <div className="flex items-center gap-2.5 py-6 text-sm text-muted">
          <span className={SPINNER_CLS} aria-hidden="true" />
          <span className="text-shimmer">Loading workspace…</span>
        </div>
      </main>
    );
  }

  if (!authenticated) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  if (requireAdmin && !isAdmin) {
    return <AdminDeniedRedirect />;
  }

  return (
    <div
      className={`relative min-h-screen transition-[padding] duration-200 max-[900px]:pl-0 max-[900px]:bg-none ${
        collapsed ? "pl-[76px]" : "pl-[248px]"
      }`}
    >
      <Sidebar collapsed={collapsed} onToggleCollapse={toggleSidebar} />
      <main className="relative z-[1] mx-auto max-w-[1280px] pt-5 pb-12 px-[clamp(1rem,3.2vw,2.5rem)] max-[720px]:pt-3 page-enter">
        {impersonating && <ImpersonationBanner company={company} email={impersonatorEmail} />}
        <header className="flex items-center justify-between gap-3 mb-4 max-[720px]:mb-3">
          <div className="min-w-0 flex items-center gap-3">
            <span
              aria-hidden="true"
              className="w-2.5 h-9 rounded-full shrink-0"
              style={{ background: "linear-gradient(180deg, var(--sec), var(--sec-2))" }}
            />
            <div className="min-w-0">
              <p className="m-0 text-[0.6875rem] font-semibold uppercase tracking-[0.14em] text-muted">
                {impersonating ? `Client view · ${company?.company_name || ""}` : company?.company_name || "Postroom"}
              </p>
              <p className="m-0 text-[0.875rem] font-semibold text-ink-2 truncate leading-tight">
                {section.title} <span className="font-normal text-muted">· {section.sub}</span>
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <NotificationBell />
            <button
              type="button"
              onClick={toggleThemeMode}
              title={themeMode === "dark" ? "Switch to light theme" : "Switch to dark theme"}
              aria-label={themeMode === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              className={TOPBAR_BTN}
            >
              <UiIcon name={themeMode === "dark" ? "sun" : "moon"} size={16} />
            </button>
          </div>
        </header>
        {mustChangePassword ? (
          <section className={`${CARD_CLS} max-w-md mx-auto mt-8 p-6 grid gap-4`}>
            <div>
              <h2 className="m-0 text-xl font-bold text-ink">Change temporary password</h2>
              <p className={`${HINT_CLS} mt-1`}>
                You must set a new password before accessing your workspace or Admin Console.
              </p>
            </div>
            {pwErr && (
              <div className="p-2.5 rounded-[8px] border border-red-500/30 bg-red-500/10 text-xs text-red-700 dark:text-red-300">
                {pwErr}
              </div>
            )}
            <form
              className="grid gap-3"
              onSubmit={async (e) => {
                e.preventDefault();
                if (pwSaving) return;
                setPwErr("");
                setPwSaving(true);
                try {
                  const { resp, data, ok } = await apiPost("/api/auth/force-change-password", {
                    current_password: curPw,
                    new_password: newPw,
                    confirm_password: confPw,
                  });
                  if (!ok) {
                    setPwErr(apiError(resp, data, "Could not update password."));
                    return;
                  }
                  await refreshMe();
                } catch {
                  setPwErr("Can't reach the server.");
                } finally {
                  setPwSaving(false);
                }
              }}
            >
              <label>
                Current temporary password
                <input type="password" required value={curPw} onChange={(e) => setCurPw(e.target.value)} />
              </label>
              <label>
                New password (min 8 characters)
                <input type="password" required minLength={8} value={newPw} onChange={(e) => setNewPw(e.target.value)} />
              </label>
              <label>
                Confirm new password
                <input type="password" required minLength={8} value={confPw} onChange={(e) => setConfPw(e.target.value)} />
              </label>
              <button type="submit" className={BTN_PRIMARY} disabled={pwSaving}>
                {pwSaving ? "Saving…" : "Update password"}
              </button>
            </form>
          </section>
        ) : (
        <>
        {company?.approval_status === "pending_approval" && (
          <div className="mb-4 rounded-[10px] border border-[color-mix(in_srgb,var(--warn)_40%,transparent)] bg-warn-soft px-4 py-3 text-sm text-warn backdrop-blur-sm">
            <strong>Account Pending Approval:</strong> Your registration was received and is awaiting administrator approval. Content generation is locked until approved.
          </div>
        )}
        {company?.approval_status === "approved" && !isAdmin && !company?.free_generation_enabled && subscription?.status !== "active" && (
          <div className="mb-4 rounded-[10px] border border-[color-mix(in_srgb,var(--danger)_40%,transparent)] bg-danger-soft px-4 py-3 text-sm text-danger backdrop-blur-sm">
            <strong>{subscription?.has_subscription ? "Licence Expired:" : "Subscription Required:"}</strong>{" "}
            {subscription?.has_subscription
              ? "Your package licence has expired. Contact your administrator to renew."
              : "Your account is approved, but you need an active package subscription to generate content."}
          </div>
        )}
        {company?.approval_status === "approved" && !isAdmin && subscription?.status === "active" && subscription?.days_remaining <= 15 && (
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-[12px] border border-[color-mix(in_srgb,var(--warn)_40%,transparent)] bg-warn-soft px-4 py-3 text-sm text-warn">
            <span>
              <strong>Your plan ends in {subscription.days_remaining} day{subscription.days_remaining === 1 ? "" : "s"}.</strong>{" "}
              Renew it now so posting never stops.
            </span>
            <Link to="/profile#plan" className="rounded-[9px] bg-white/80 border border-[color-mix(in_srgb,var(--warn)_40%,transparent)] px-3 py-1.5 font-semibold text-[#7a4b00] no-underline hover:bg-white">
              Renew plan
            </Link>
          </div>
        )}
        {children}
        </>
        )}
      </main>
    </div>
  );
}

export function PublicOnlyRoute({ children }) {
  const { loading, authenticated } = useAuth();

  if (loading) {
    return (
      <main className={AUTH_LAYOUT_CLS}>
        <section className={AUTH_MAIN_CLS}>
          <div className={AUTH_CARD_CLS}>
            <div className="flex items-center gap-2.5 text-sm text-muted">
              <span className={SPINNER_CLS} aria-hidden="true" />
              <span>Loading…</span>
            </div>
          </div>
        </section>
      </main>
    );
  }

  if (authenticated) {
    return <Navigate to="/dashboard" replace />;
  }

  return children;
}

import React, { useEffect, useState } from "react";
import { getUiDirection, getUiLanguage, setUiDirection, setUiLanguage } from "../i18n/arabic";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import LogoBadge from "./LogoBadge";
import { PlatformIcon, UiIcon } from "./Icons";

const CREATE_CHANNELS = [
  { key: "linkedin", label: "LinkedIn" },
  { key: "facebook_page", label: "Facebook" },
  { key: "instagram_reels", label: "Instagram" },
  { key: "tiktok", label: "TikTok" },
  { key: "twitter_x", label: "X (Twitter)" },
];

// Each section has its own colour pair (matches html[data-section] in index.css).
export const SECTION_COLORS = {
  dashboard: ["#6366f1", "#06b6d4"],
  create: ["#8b5cf6", "#ec4899"],
  history: ["#0ea5e9", "#14b8a6"],
  accounts: ["#3b82f6", "#8b5cf6"],
  inbox: ["#f43f5e", "#f59e0b"],
  admin: ["#f59e0b", "#ef4444"],
  integrations: ["#10b981", "#06b6d4"],
  settings: ["#64748b", "#6366f1"],
};

function initials(text) {
  const parts = String(text || "P").replace(/@.*/, "").split(/[\s._-]+/).filter(Boolean);
  return ((parts[0]?.[0] || "P") + (parts[1]?.[0] || "")).toUpperCase();
}

function NavItem({ to, icon, label, section, active, collapsed, badge, onClick }) {
  const [c1, c2] = SECTION_COLORS[section] || SECTION_COLORS.dashboard;
  return (
    <Link
      to={to}
      title={collapsed ? label : undefined}
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      className={`group relative flex items-center rounded-[11px] no-underline text-[0.8125rem] font-medium transition-all duration-200 max-[900px]:shrink-0 max-[900px]:py-1 max-[900px]:px-2 max-[900px]:gap-1.5 ${
        collapsed ? "justify-center p-1.5" : "gap-2.5 py-1.5 pl-1.5 pr-2.5"
      } ${active ? "bg-white/[0.08] text-white nav-active" : "text-side-ink/80 hover:bg-white/[0.05] hover:text-white"}`}
    >
      <span
        className="grid place-items-center w-8 h-8 rounded-[9px] shrink-0 transition-all duration-200 max-[900px]:w-6 max-[900px]:h-6"
        style={
          active
            ? { background: `linear-gradient(135deg, ${c1}, ${c2})`, boxShadow: `0 6px 16px -6px ${c1}` }
            : { background: "rgba(255,255,255,0.04)" }
        }
      >
        <UiIcon name={icon} size={15} className={active ? "text-white" : "text-side-muted group-hover:text-white"} />
      </span>
      {!collapsed && <span className="truncate flex-1">{label}</span>}
      {badge > 0 && (
        <span
          className={`min-w-[1.25rem] h-5 px-1.5 rounded-full text-[0.6875rem] font-bold grid place-items-center text-white bg-[#f43f5e] ${
            collapsed ? "absolute -top-1 -right-1" : ""
          }`}
        >
          {badge > 99 ? "99+" : badge}
        </span>
      )}
    </Link>
  );
}

function GroupLabel({ children, collapsed }) {
  if (collapsed) return <div className="h-px bg-side-line mx-2 my-2 max-[900px]:hidden" />;
  return (
    <p className="m-0 mt-3 mb-1 px-2.5 text-[0.65rem] font-semibold uppercase tracking-[0.14em] text-side-muted/80 max-[900px]:hidden">
      {children}
    </p>
  );
}

export default function Sidebar({ collapsed = false, onToggleCollapse }) {
  const uiLang = getUiLanguage();
  const { pathname } = useLocation();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { company, user, isAdmin, isSuperAdmin, impersonating, logoUrl, logout, subscription } = useAuth();

  const onCreatePage = pathname === "/create";
  const activePlatform = onCreatePage ? searchParams.get("platform") || "linkedin" : "";
  const [createOpen, setCreateOpen] = useState(onCreatePage);
  // Small screens (F-30): the menu sits behind one button instead of filling the top of the page.
  const [menuOpen, setMenuOpen] = useState(false);
  useEffect(() => setMenuOpen(false), [pathname]);



  async function handleLogout(e) {
    e.preventDefault();
    await logout();
    navigate("/login", { replace: true });
  }

  function handleCreateClick() {
    if (collapsed && onToggleCollapse) {
      onToggleCollapse();
      setCreateOpen(true);
      return;
    }
    setCreateOpen((prev) => !prev);
  }

  const who = user?.email || company?.email || "";
  const role = isSuperAdmin ? "Super admin" : isAdmin ? "Admin" : company?.account_type === "individual" ? "Individual" : "Company";
  const planLabel = isSuperAdmin
    ? "Control"
    : subscription?.package_name || (subscription?.status === "active" ? "Active plan" : "");

  return (
    <div
      className={`fixed inset-y-0 left-0 z-30 transition-[width] duration-200 max-[900px]:static max-[900px]:inset-auto max-[900px]:w-auto ${
        collapsed ? "w-[76px]" : "w-[248px]"
      }`}
    >
      {onToggleCollapse && (
        <button
          type="button"
          onClick={onToggleCollapse}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-expanded={!collapsed}
          className="absolute -right-3 top-7 z-40 w-6 h-6 rounded-full grid place-items-center bg-white text-[#0e1525] border border-[rgba(15,23,42,0.12)] shadow-md hover:scale-110 transition-transform max-[900px]:hidden"
        >
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className={`transition-transform duration-200 ${collapsed ? "rotate-180" : ""}`}>
            <path d="m15 18-6-6 6-6" />
          </svg>
        </button>
      )}

      <aside
        className={`h-full w-full flex flex-col pt-4 pb-3 text-side-ink overflow-y-auto overflow-x-hidden glass-nav border-r border-white/[0.06] shadow-[8px_0_40px_-20px_rgba(6,9,18,0.9)] [&_:focus-visible]:outline-[#a5b4fc] max-[900px]:h-auto max-[900px]:flex-row max-[900px]:flex-wrap max-[900px]:items-center max-[900px]:justify-between max-[900px]:gap-x-3 max-[900px]:gap-y-2 max-[900px]:py-2.5 max-[900px]:px-3 max-[900px]:overflow-visible ${
          collapsed ? "px-2.5" : "px-3"
        }`}
      >
        <div className={`flex items-center gap-2.5 ${collapsed ? "justify-center" : "px-1"}`}>
          <Link className="inline-flex items-center no-underline min-w-0" to="/dashboard" title={company?.company_name || "Taslim"}>
            <LogoBadge
              logoUrl={isSuperAdmin ? null : logoUrl}
              alt={isSuperAdmin ? "Taslim" : company?.company_name || "Taslim"}
              collapsed={collapsed}
              size="sidebar"
            />
          </Link>
        </div>
        <button
          type="button"
          onClick={() => setMenuOpen((v) => !v)}
          aria-expanded={menuOpen}
          aria-controls="mainNav"
          className="hidden max-[900px]:inline-flex max-[900px]:order-2 items-center gap-1.5 rounded-[9px] border border-white/15 px-2.5 py-1.5 text-[0.8125rem] font-semibold text-white bg-white/[0.04]"
        >
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true">
            {menuOpen ? <path d="M6 6l12 12M18 6L6 18" /> : <path d="M4 7h16M4 12h16M4 17h16" />}
          </svg>
          {menuOpen ? "Close menu" : "Menu"}
        </button>

        {!collapsed && (
          <div className="mt-3 mx-1 rounded-[12px] border border-white/[0.07] bg-white/[0.03] px-3 py-2.5 max-[900px]:hidden">
            <p className="m-0 text-[0.6875rem] uppercase tracking-[0.12em] text-side-muted">Workspace</p>
            <p className="m-0 mt-0.5 text-[0.875rem] font-semibold text-white truncate" title={company?.company_name}>
              {company?.company_name || (isSuperAdmin ? "Taslim HQ" : "My workspace")}
            </p>
            {planLabel && (
              <span className="mt-1.5 inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[0.6875rem] font-semibold text-[#c7d2fe] bg-[rgba(99,102,241,0.18)] border border-[rgba(129,140,248,0.35)]">
                <span className="w-1.5 h-1.5 rounded-full bg-[#818cf8]" />
                {planLabel}
              </span>
            )}
          </div>
        )}

        <div className={`mt-3 max-[900px]:mt-0 max-[900px]:order-2 ${collapsed ? "" : "px-1"}`}>
          <button
            type="button"
            title={collapsed ? "Create content" : undefined}
            aria-expanded={!collapsed && createOpen}
            aria-controls="sidebarCreateDropdown"
            onClick={handleCreateClick}
            className={`gold-fill sheen w-full inline-flex items-center rounded-[12px] border font-semibold text-[0.875rem] transition-all ${
              collapsed ? "justify-center h-11" : "justify-between h-11 px-3.5"
            }`}
          >
            <span className="inline-flex items-center gap-2">
              <UiIcon name="create" size={16} />
              {!collapsed && <span>Create content</span>}
            </span>
            {!collapsed && (
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" className={`transition-transform duration-150 ${createOpen ? "rotate-180" : ""}`}>
                <path d="M2.5 4.5 6 8l3.5-3.5" />
              </svg>
            )}
          </button>
          {!collapsed && createOpen && (
            <div
              id="sidebarCreateDropdown"
              className="animate-drop-in mt-1.5 grid gap-0.5 rounded-[12px] border border-white/[0.07] bg-white/[0.03] p-1.5 max-[900px]:absolute max-[900px]:z-40 max-[900px]:w-52 max-[900px]:bg-[#0b1020] max-[900px]:shadow-pop"
            >
              {CREATE_CHANNELS.map((ch) => {
                const isSelected = onCreatePage && activePlatform === ch.key;
                return (
                  <Link
                    key={ch.key}
                    to={`/create?platform=${ch.key}`}
                    onClick={() => {
                      if (window.innerWidth <= 900) setCreateOpen(false);
                    }}
                    className={`flex items-center gap-2.5 py-1.5 px-2 rounded-[9px] no-underline text-[0.8125rem] transition-all duration-150 ${
                      isSelected ? "bg-white/[0.1] text-white font-semibold" : "text-side-ink/80 hover:bg-white/[0.06] hover:text-white"
                    }`}
                  >
                    <PlatformIcon platform={ch.key} size="xs" />
                    <span className="truncate">{ch.label}</span>
                    {isSelected && <span className="ml-auto w-1.5 h-1.5 rounded-full bg-[#ec4899]" />}
                  </Link>
                );
              })}
            </div>
          )}
        </div>

        <nav id="mainNav" className={`grid gap-0.5 mt-1 ${menuOpen ? "" : "max-[900px]:hidden"} max-[900px]:order-3 max-[900px]:w-full max-[900px]:flex max-[900px]:flex-wrap max-[900px]:gap-1 max-[900px]:mt-0`} aria-label="Main">
          <GroupLabel collapsed={collapsed}>Workspace</GroupLabel>
          <NavItem to="/dashboard" icon="dashboard" label="Dashboard" section="dashboard" active={pathname === "/dashboard"} collapsed={collapsed} />
          <NavItem to="/calendar" icon="calendar" label="Calendar" section="history" active={pathname === "/calendar"} collapsed={collapsed} />
          <NavItem to="/history" icon="history" label="Content history" section="history" active={pathname === "/history"} collapsed={collapsed} />
          <NavItem to="/accounts" icon="accounts" label="Social accounts" section="accounts" active={pathname === "/accounts"} collapsed={collapsed} />

          {isAdmin && (
            <>
              <GroupLabel collapsed={collapsed}>Administration</GroupLabel>
              <NavItem to="/admin#overview" icon="shield" label={isSuperAdmin ? "Control center" : "Admin console"} section="admin" active={pathname === "/admin"} collapsed={collapsed} />
              <NavItem to="/integrations" icon="sliders" label="Platform setup" section="integrations" active={pathname === "/integrations"} collapsed={collapsed} />
            </>
          )}

          <GroupLabel collapsed={collapsed}>Account</GroupLabel>
          <NavItem to="/profile" icon="settings" label="Settings & security" section="settings" active={pathname === "/profile"} collapsed={collapsed} />
        </nav>

        {!collapsed && (
          <p className="mt-3 mb-0 px-2 text-[0.6875rem] text-side-muted max-[900px]:hidden">
            <a className="text-side-muted hover:text-white no-underline" href="/help">Help</a> ·{" "}
            <a className="text-side-muted hover:text-white no-underline" href="/support">Support</a> ·{" "}
            <a className="text-side-muted hover:text-white no-underline" href="/terms">Terms</a> ·{" "}
            <a className="text-side-muted hover:text-white no-underline" href="/privacy">Privacy</a>
          </p>
        )}
        <div className={`mt-2 px-2 flex gap-1.5 ${collapsed ? "justify-center" : ""}`} data-no-translate>
          <button type="button" onClick={() => setUiLanguage("en")} aria-pressed={uiLang === "en"}
            className={`text-[0.6875rem] px-2 py-0.5 rounded-md border ${uiLang === "en" ? "border-white/60 text-white" : "border-white/15 text-side-muted"}`}>
            English
          </button>
          <button type="button" onClick={() => setUiLanguage("ar")} aria-pressed={uiLang === "ar"}
            className={`text-[0.6875rem] px-2 py-0.5 rounded-md border ${uiLang === "ar" ? "border-white/60 text-white" : "border-white/15 text-side-muted"}`}>
            العربية
          </button>
        </div>
        {uiLang === "ar" && !collapsed && (
          <label className="mt-1.5 px-2 flex items-center gap-1.5 text-[0.6875rem] text-side-muted cursor-pointer">
            <input type="checkbox" checked={getUiDirection() === "rtl"} onChange={(e) => setUiDirection(e.target.checked ? "rtl" : "ltr")} />
            Right to left layout
          </label>
        )}
        <div className={`mt-auto pt-3 max-[900px]:order-1 max-[900px]:m-0 max-[900px]:p-0 ${collapsed ? "grid justify-items-center gap-2" : "px-1"}`}>
          <div className={`flex items-center gap-2.5 rounded-[12px] ${collapsed ? "" : "border border-white/[0.07] bg-white/[0.03] p-2"} max-[900px]:border-0 max-[900px]:bg-transparent max-[900px]:p-0`}>
            <span
              className="grid place-items-center w-9 h-9 rounded-full shrink-0 text-[0.75rem] font-bold text-white"
              style={{ background: "linear-gradient(135deg,#6366f1,#ec4899)" }}
              title={who}
            >
              {initials(company?.company_name || who)}
            </span>
            {!collapsed && (
              <div className="min-w-0 flex-1 max-[900px]:hidden">
                <p className="m-0 text-[0.8125rem] font-semibold text-white truncate" title={who}>
                  {who || "Signed in"}
                </p>
                <p className="m-0 text-[0.6875rem] text-side-muted">{role}</p>
              </div>
            )}
            <form onSubmit={handleLogout} className="block m-0">
              <button
                type="submit"
                title="Log out"
                aria-label="Log out"
                className="grid place-items-center w-8 h-8 rounded-[9px] bg-transparent text-side-muted hover:text-white hover:bg-white/[0.08] transition-colors"
              >
                <UiIcon name="logout" size={15} />
              </button>
            </form>
          </div>
        </div>
      </aside>
    </div>
  );
}

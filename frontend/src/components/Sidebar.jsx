import React, { useState } from "react";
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

const NAV_LINKS_BEFORE = [{ to: "/dashboard", icon: "dashboard", label: "Dashboard" }];
const NAV_LINKS_AFTER = [
  { to: "/history", icon: "history", label: "Content History" },
  { to: "/accounts", icon: "accounts", label: "Social Accounts" },
  { to: "/notifications", icon: "inbox", label: "Inbox & Approvals", clientOnly: true },
];
const SETTINGS_LINK = { to: "/profile", icon: "settings", label: "Settings" };

export default function Sidebar({ collapsed = false, onToggleCollapse }) {
  const { pathname } = useLocation();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { company, user, isAdmin, isSuperAdmin, impersonating, logoUrl, logout } = useAuth();

  const onCreatePage = pathname === "/create";
  const activePlatform = onCreatePage ? searchParams.get("platform") || "linkedin" : "";
  // Stays closed until the user explicitly clicks "Create Content"
  const [createOpen, setCreateOpen] = useState(false);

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

  const navLinkClass = (active) =>
    `relative flex items-center rounded-[7px] no-underline text-[0.8125rem] transition-all duration-200 max-[900px]:shrink-0 max-[900px]:py-1 max-[900px]:px-2.5 max-[900px]:text-[0.75rem] max-[900px]:whitespace-nowrap max-[900px]:gap-1.5 ${
      collapsed ? "justify-center py-2 px-0" : "gap-2.5 py-1.5 px-2.5"
    } ${
      active
        ? "gold-fill nav-active font-semibold border"
        : `text-side-ink/90 font-medium border border-transparent hover:bg-[rgba(232,200,120,0.12)] hover:border-side-line hover:text-side-ink ${
            collapsed ? "" : "hover:translate-x-[3px]"
          }`
    }`;

  return (
    <div
      className={`fixed inset-y-0 left-0 z-30 transition-[width] duration-200 max-[900px]:static max-[900px]:inset-auto max-[900px]:w-auto ${
        collapsed ? "w-[64px]" : "w-[216px]"
      }`}
    >
      {onToggleCollapse && (
        <button
          type="button"
          onClick={onToggleCollapse}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-expanded={!collapsed}
          className="gold-fill absolute -right-2.5 top-5 z-40 w-5 h-5 rounded-full border grid place-items-center hover:scale-110 transition-transform max-[900px]:hidden"
        >
          <svg
            width="10"
            height="10"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            className={`transition-transform duration-200 ${collapsed ? "rotate-180" : ""}`}
          >
            <path d="m15 18-6-6 6-6" />
          </svg>
        </button>
      )}

      <aside
        className={`h-full w-full flex flex-col gap-4 pt-4 pb-3.5 text-side-ink overflow-y-auto transition-[padding] duration-200 glass-nav border-r border-[rgba(201,160,74,0.38)] shadow-[4px_0_28px_-12px_rgba(0,0,0,0.6)] [&_:focus-visible]:outline-[var(--accent-on-dark)] max-[900px]:h-auto max-[900px]:flex-row max-[900px]:flex-wrap max-[900px]:items-center max-[900px]:justify-between max-[900px]:gap-x-4 max-[900px]:gap-y-2 max-[900px]:pt-2.5 max-[900px]:px-4 max-[900px]:pb-0 max-[900px]:overflow-visible max-[900px]:border-r-0 max-[900px]:border-b-[3px] max-[900px]:border-b-accent ${
          collapsed ? "px-2" : "px-3"
        }`}
      >
        <div className={`flex items-center ${collapsed ? "justify-center" : "justify-start"}`}>
          <Link
            className={`inline-flex items-center no-underline ${collapsed ? "" : "w-full"}`}
            to="/dashboard"
            title={isSuperAdmin ? "Postroom Super Admin" : company?.company_name || "Postroom"}
          >
            <LogoBadge
              logoUrl={isSuperAdmin ? null : logoUrl}
              alt={isSuperAdmin ? "Postroom" : company?.company_name || "Postroom"}
              collapsed={collapsed}
              size="sidebar"
            />
          </Link>
        </div>

      <nav
        className="grid gap-0.5 max-[900px]:order-3 max-[900px]:w-[calc(100%+2rem)] max-[900px]:-mx-4 max-[900px]:flex max-[900px]:flex-wrap max-[900px]:gap-1 max-[900px]:px-4 max-[900px]:pb-2.5"
        aria-label="Main"
      >
        {NAV_LINKS_BEFORE.map((item) => {
          const active = pathname === item.to;
          return (
            <Link
              key={item.to}
              to={item.to}
              title={collapsed ? item.label : undefined}
              onClick={() => setCreateOpen(false)}
              aria-current={active ? "page" : undefined}
              className={navLinkClass(active)}
            >
              <UiIcon
                name={item.icon}
                size={15}
                className={`shrink-0 transition-colors duration-150 max-[900px]:w-3.5 max-[900px]:h-3.5 ${
                  active ? "text-[#1B100B]" : "text-side-muted"
                }`}
              />
              {!collapsed && <span className="truncate">{item.label}</span>}
            </Link>
          );
        })}

        <div className="grid gap-0.5 max-[900px]:relative">
          <button
            type="button"
            title={collapsed ? "Create Content" : undefined}
            aria-expanded={!collapsed && createOpen}
            aria-controls="sidebarCreateDropdown"
            onClick={handleCreateClick}
            className={`${navLinkClass(onCreatePage)} w-full ${
              collapsed ? "justify-center" : "justify-between text-left"
            }`}
          >
            <span className="inline-flex items-center gap-2.5 max-[900px]:gap-1.5">
              <UiIcon
                name="create"
                size={15}
                className={`shrink-0 transition-colors duration-150 max-[900px]:w-3.5 max-[900px]:h-3.5 ${
                  onCreatePage ? "text-[#1B100B]" : "text-side-muted"
                }`}
              />
              {!collapsed && <span className="truncate">Create Content</span>}
            </span>
            {!collapsed && (
              <svg
                width="12"
                height="12"
                viewBox="0 0 12 12"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.7"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
                className={`shrink-0 text-side-muted transition-transform duration-150 ${
                  createOpen ? "rotate-180" : ""
                }`}
              >
                <path d="M2.5 4.5 6 8l3.5-3.5" />
              </svg>
            )}
          </button>

          {!collapsed && createOpen && (
            <div
              id="sidebarCreateDropdown"
              className="animate-drop-in grid gap-0.5 pl-2 ml-2.5 border-l border-side-line/70 py-0.5 max-[900px]:absolute max-[900px]:left-0 max-[900px]:top-full max-[900px]:mt-1 max-[900px]:z-40 max-[900px]:w-48 max-[900px]:rounded-[10px] max-[900px]:bg-brand-deep-3 max-[900px]:p-1.5 max-[900px]:ml-0 max-[900px]:border max-[900px]:border-side-line max-[900px]:shadow-pop"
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
                    className={`flex items-center gap-2 py-1 px-2 rounded-[6px] no-underline text-[0.75rem] transition-all duration-150 ${
                      isSelected
                        ? "bg-[rgba(232,200,120,0.16)] text-side-ink font-semibold border border-[rgba(232,200,120,0.45)]"
                        : "text-side-ink/85 font-medium border border-transparent hover:bg-[rgba(232,200,120,0.10)] hover:text-side-ink"
                    }`}
                  >
                    <PlatformIcon platform={ch.key} size="xs" />
                    <span className="truncate">{ch.label}</span>
                  </Link>
                );
              })}
            </div>
          )}
        </div>

        {NAV_LINKS_AFTER.filter((item) => !(item.clientOnly && isSuperAdmin && !impersonating)).map((item) => {
          const active = pathname === item.to;
          return (
            <Link
              key={item.to}
              to={item.to}
              title={collapsed ? item.label : undefined}
              onClick={() => setCreateOpen(false)}
              aria-current={active ? "page" : undefined}
              className={navLinkClass(active)}
            >
              <UiIcon
                name={item.icon}
                size={15}
                className={`shrink-0 transition-colors duration-150 max-[900px]:w-3.5 max-[900px]:h-3.5 ${
                  active ? "text-[#1B100B]" : "text-side-muted"
                }`}
              />
              {!collapsed && <span className="truncate">{item.label}</span>}
            </Link>
          );
        })}

        {isAdmin && (
          <>
            <Link
              to="/admin"
              title={collapsed ? "Admin Console" : undefined}
              onClick={() => setCreateOpen(false)}
              aria-current={pathname === "/admin" ? "page" : undefined}
              className={navLinkClass(pathname === "/admin")}
            >
              <UiIcon
                name="shield"
                size={15}
                className={`shrink-0 transition-colors duration-150 max-[900px]:w-3.5 max-[900px]:h-3.5 ${
                  pathname === "/admin" ? "text-[#1B100B]" : "text-side-muted"
                }`}
              />
              {!collapsed && <span className="truncate">{isSuperAdmin ? "Control Center" : "Admin Console"}</span>}
            </Link>
            <Link
              to="/integrations"
              title={collapsed ? "Platform Setup" : undefined}
              onClick={() => setCreateOpen(false)}
              aria-current={pathname === "/integrations" ? "page" : undefined}
              className={navLinkClass(pathname === "/integrations")}
            >
              <UiIcon
                name="sliders"
                size={15}
                className={`shrink-0 transition-colors duration-150 max-[900px]:w-3.5 max-[900px]:h-3.5 ${
                  pathname === "/integrations" ? "text-[#1B100B]" : "text-side-muted"
                }`}
              />
              {!collapsed && <span className="truncate">Platform Setup</span>}
            </Link>
          </>
        )}

        <Link
          to={SETTINGS_LINK.to}
          title={collapsed ? SETTINGS_LINK.label : undefined}
          onClick={() => setCreateOpen(false)}
          aria-current={pathname === SETTINGS_LINK.to ? "page" : undefined}
          className={navLinkClass(pathname === SETTINGS_LINK.to)}
        >
          <UiIcon
            name={SETTINGS_LINK.icon}
            size={15}
            className={`shrink-0 transition-colors duration-150 max-[900px]:w-3.5 max-[900px]:h-3.5 ${
              pathname === SETTINGS_LINK.to ? "text-[#1B100B]" : "text-side-muted"
            }`}
          />
          {!collapsed && <span className="truncate">{SETTINGS_LINK.label}</span>}
        </Link>
      </nav>

      <div
        className={`mt-auto pt-3 border-t border-side-line grid gap-1 max-[900px]:order-2 max-[900px]:m-0 max-[900px]:p-0 max-[900px]:border-0 ${
          collapsed ? "px-0 justify-items-center" : "px-2"
        }`}
      >
        {!collapsed && (user?.email || company?.email) && (
          <div className="grid gap-1 max-[900px]:hidden">
            <p
              className="m-0 text-side-muted text-xs truncate"
              title={user?.email || company?.email}
            >
              {user?.email || company?.email}
            </p>
            <span
              className={`inline-flex w-fit rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider border ${
                isSuperAdmin
                  ? "bg-[rgba(232,200,120,0.16)] text-accent-on-dark border-[rgba(232,200,120,0.45)]"
                  : "bg-white/5 text-side-ink border-side-line"
              }`}
            >
              {isSuperAdmin ? "Super Admin" : isAdmin ? "Admin" : company.account_type === "individual" ? "Individual" : "Company"}
            </span>
          </div>
        )}
        <form onSubmit={handleLogout} className="block">
          <button
            type="submit"
            title={collapsed ? "Log out" : undefined}
            aria-label="Log out"
            className="bg-transparent py-1 px-0 text-left inline-flex items-center gap-2 text-[0.8125rem] font-semibold text-side-ink hover:text-accent-on-dark"
          >
            <UiIcon name="logout" size={15} />
            {!collapsed && <span>Log out</span>}
          </button>
        </form>
      </div>
      </aside>
    </div>
  );
}

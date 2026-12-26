import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { apiGet, apiPost } from "../api/client";

const AuthContext = createContext(null);

function applyThemeToHead(themeCss, themeColor) {
  let styleEl = document.getElementById("brandTheme");
  if (themeCss) {
    if (!styleEl) {
      styleEl = document.createElement("style");
      styleEl.id = "brandTheme";
      document.head.appendChild(styleEl);
    }
    styleEl.textContent = themeCss;
  } else if (styleEl) {
    styleEl.textContent = "";
  }
  if (themeColor) {
    let meta = document.querySelector('meta[name="theme-color"]');
    if (!meta) {
      meta = document.createElement("meta");
      meta.name = "theme-color";
      document.head.appendChild(meta);
    }
    meta.setAttribute("content", themeColor);
  }
}

export function AuthProvider({ children }) {
  const [state, setState] = useState({
    loading: true,
    authenticated: false,
    company: null,
    isAdmin: false,
    isSuperAdmin: false,
    subscription: null,
    logoUrl: null,
    lastLogoUrl: (() => {
      try {
        return window.localStorage.getItem("postroom_last_logo_url") || null;
      } catch {
        return null;
      }
    })(),
  });
  const [flash, setFlash] = useState(null);
  const [themeMode, setThemeMode] = useState(() => {
    try {
      return window.localStorage.getItem("postroom_theme_mode") === "dark" ? "dark" : "light";
    } catch {
      return "light";
    }
  });

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", themeMode);
    try {
      window.localStorage.setItem("postroom_theme_mode", themeMode);
    } catch {
      // ignore storage errors
    }
  }, [themeMode]);

  const toggleThemeMode = useCallback(() => {
    setThemeMode((prev) => (prev === "dark" ? "light" : "dark"));
  }, []);

  const applyServerPayload = useCallback((data) => {
    if (!data) return;
    if ("theme_css" in data || "theme_color" in data) {
      // Server theme_css (per-company navy/teal palette) is not applied: the gold & brown
      // design system in index.css is the single source of truth for app colours.
      applyThemeToHead("", "#1A100A");
    }
    const nextLogo = data.logo_url || null;
    if (nextLogo) {
      try {
        window.localStorage.setItem("postroom_last_logo_url", nextLogo);
      } catch {
        // ignore storage errors
      }
    }
    if ("authenticated" in data) {
      setState((prev) => ({
        loading: false,
        authenticated: Boolean(data.authenticated),
        company: data.company || null,
        user: data.user || null,
        mustChangePassword: Boolean(data.must_change_password),
        isAdmin: Boolean(data.is_admin ?? data.company?.is_admin),
        isSuperAdmin: Boolean(data.is_super_admin ?? data.company?.is_super_admin),
        impersonating: Boolean(data.impersonating),
        impersonatorEmail: data.impersonator_email || "",
        subscription: data.subscription || null,
        logoUrl: nextLogo,
        lastLogoUrl: nextLogo || prev.lastLogoUrl,
      }));
    } else if (data.company) {
      setState((prev) => ({
        ...prev,
        loading: false,
        authenticated: true,
        company: data.company,
        user: "user" in data ? data.user : prev.user,
        mustChangePassword: "must_change_password" in data ? Boolean(data.must_change_password) : prev.mustChangePassword,
        isAdmin: Boolean(data.is_admin ?? data.company?.is_admin),
        isSuperAdmin: Boolean(data.is_super_admin ?? data.company?.is_super_admin),
        subscription: "subscription" in data ? data.subscription : prev.subscription,
        logoUrl: "logo_url" in data ? nextLogo : prev.logoUrl,
        lastLogoUrl: nextLogo || prev.lastLogoUrl,
      }));
    }
    if (data.flash && data.flash.message) {
      setFlash(data.flash);
    }
  }, []);

  const refreshMe = useCallback(async () => {
    try {
      const { resp, data } = await apiGet("/api/me", { cache: "no-store" });
      if (resp.ok && data) {
        applyServerPayload(data);
        return data;
      }
    } catch {
      // keep unauthenticated fallback
    }
    setState((prev) => ({
      loading: false,
      authenticated: false,
      company: null,
      isAdmin: false,
      isSuperAdmin: false,
      subscription: null,
      logoUrl: null,
      lastLogoUrl: prev.lastLogoUrl,
    }));
    return null;
  }, [applyServerPayload]);

  useEffect(() => {
    refreshMe();
  }, [refreshMe]);

  const logout = useCallback(async () => {
    try {
      await apiPost("/api/auth/logout");
    } catch {
      // clear local state even if network failed
    }
    applyThemeToHead("", "#1A100A");
    setState((prev) => ({
      loading: false,
      authenticated: false,
      company: null,
      isAdmin: false,
      isSuperAdmin: false,
      subscription: null,
      logoUrl: null,
      lastLogoUrl: prev.lastLogoUrl,
    }));
    setFlash({ message: "Logged out.", kind: "ok" });
  }, []);

  const clearFlash = useCallback(() => setFlash(null), []);
  const showFlash = useCallback((message, kind = "error") => {
    setFlash(message ? { message, kind } : null);
  }, []);

  return (
    <AuthContext.Provider
      value={{
        ...state,
        themeMode,
        toggleThemeMode,
        flash,
        showFlash,
        clearFlash,
        refreshMe,
        applyServerPayload,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}

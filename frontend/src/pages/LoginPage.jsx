import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiError, apiPost } from "../api/client";
import AuthBrand, { AuthPoint } from "../components/AuthBrand";
import FlashBanner from "../components/FlashBanner";
import { UiIcon } from "../components/Icons";
import { useAuth } from "../context/AuthContext";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import {
  AUTH_CARD_CLS,
  AUTH_LAYOUT_CLS,
  AUTH_MAIN_CLS,
  BTN_PRIMARY,
  HINT_CLS,
} from "../ui/classes";

export default function LoginPage() {
  useDocumentTitle("Log in");
  const navigate = useNavigate();
  const { flash, showFlash, clearFlash, applyServerPayload, refreshMe, lastLogoUrl, themeMode, toggleThemeMode } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [mustChangePw, setMustChangePw] = useState(false);
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [needCode, setNeedCode] = useState(false);
  const [code, setCode] = useState("");

  function finishLogin(data) {
    applyServerPayload(data);
    const target = data.redirect_to || "/dashboard";
    if (target.startsWith("/auth/")) {
      window.location.assign(target);
    } else {
      navigate(target, { replace: true });
    }
  }

  async function handleCode(e) {
    e.preventDefault();
    if (submitting) return;
    clearFlash();
    setSubmitting(true);
    try {
      const { resp, data, ok } = await apiPost("/api/auth/2fa/verify", { code });
      if (!ok) {
        showFlash(apiError(resp, data, "That code is not right."), "error");
        if (resp.status === 401) setNeedCode(false);
        return;
      }
      if (data.must_change_password) {
        setNeedCode(false);
        setMustChangePw(true);
        showFlash("You must change your temporary password before continuing.", "info");
        return;
      }
      finishLogin(data);
    } catch {
      showFlash("Can't reach the server. Check your connection and try again.", "error");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSubmit(e) {
    e.preventDefault();
    if (submitting) return;
    clearFlash();
    setSubmitting(true);
    try {
      const { resp, data, ok } = await apiPost("/api/auth/login", { email, password });
      if (!ok) {
        showFlash(apiError(resp, data, "That email and password do not match."), "error");
        return;
      }
      if (data.two_factor_required) {
        setNeedCode(true);
        setCode("");
        showFlash(data.message || "Enter the 6-digit code from your authenticator app.", "info");
        return;
      }
      if (data.must_change_password) {
        setMustChangePw(true);
        showFlash("You must change your temporary password before continuing.", "info");
        return;
      }
      finishLogin(data);
    } catch {
      showFlash("Can't reach the server. Check your connection and try again.", "error");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className={AUTH_LAYOUT_CLS}>
      <AuthBrand
        compact
        showLogo={false}
        customLogoUrl={lastLogoUrl}
        label="About Postroom"
        title="On-brand posts and videos, ready when your team is."
        description="Postroom writes the caption, designs the image or produces the video in your company's voice and colours, then publishes once you approve it."
        foot="Built for marketing teams and agencies across the GCC."
      >
        <AuthPoint badge={<UiIcon name="check" size={12} />}>
          Image posts and short videos for LinkedIn, Instagram, TikTok, Facebook and X
        </AuthPoint>
        <AuthPoint badge={<UiIcon name="check" size={12} />}>
          Captions, voiceover and subtitles in English and Arabic
        </AuthPoint>
        <AuthPoint badge={<UiIcon name="check" size={12} />}>
          Nothing is published or charged until you approve it
        </AuthPoint>
      </AuthBrand>

      <section className={`${AUTH_MAIN_CLS} relative`}>
        <button
          type="button"
          onClick={toggleThemeMode}
          className="absolute right-4 top-4 z-10 rounded-full border border-line bg-surface px-3 py-1 text-xs font-semibold text-ink shadow-sm hover:bg-surface-2"
        >
          {themeMode === "dark" ? "☀️ Light" : "🌙 Dark"}
        </button>
        <div className={AUTH_CARD_CLS}>
          <h2 className="text-3xl font-semibold tracking-tight mb-1 text-brand-text">
            Log in
          </h2>
          <p className={`${HINT_CLS} mb-6 text-[0.9375rem]`}>Sign in to your workspace.</p>
          <FlashBanner flash={flash} />
          {mustChangePw ? (
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (submitting) return;
                clearFlash();
                setSubmitting(true);
                try {
                  const { resp, data, ok } = await apiPost("/api/auth/force-change-password", {
                    current_password: password,
                    new_password: newPassword,
                    confirm_password: confirmPassword,
                  });
                  if (!ok) {
                    showFlash(apiError(resp, data, "Could not update password."), "error");
                    return;
                  }
                  setMustChangePw(false);
                  await refreshMe();
                  navigate(data.redirect_to || "/admin", { replace: true });
                } catch {
                  showFlash("Can't reach the server.", "error");
                } finally {
                  setSubmitting(false);
                }
              }}
              className="gap-4"
            >
              <label>
                New password (min 8 characters)
                <input
                  type="password"
                  required
                  minLength={8}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                />
              </label>
              <label>
                Confirm new password
                <input
                  type="password"
                  required
                  minLength={8}
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                />
              </label>
              <button
                type="submit"
                className={`${BTN_PRIMARY} w-full min-h-[2.875rem] mt-1`}
                disabled={submitting}
              >
                {submitting ? "Updating…" : "Update password & continue"}
              </button>
            </form>
          ) : needCode ? (
            <form onSubmit={handleCode} className="gap-4">
              <div className="flex items-center gap-3 rounded-[12px] border border-brand-line bg-brand-soft p-3.5 mb-1">
                <span className="grid place-items-center w-10 h-10 rounded-full gold-fill border shrink-0">
                  <UiIcon name="check" size={16} />
                </span>
                <p className="m-0 text-[0.875rem] leading-snug text-ink">
                  Two-step verification is on. Open your authenticator app and enter the current code, or
                  use one of your backup codes.
                </p>
              </div>
              <label>
                Verification code
                <input
                  type="text"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  autoFocus
                  required
                  maxLength={12}
                  placeholder="123 456"
                  className="tracking-[0.35em] text-center text-lg font-semibold"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                />
              </label>
              <button type="submit" className={`${BTN_PRIMARY} w-full min-h-[2.875rem] mt-1`} disabled={submitting}>
                {submitting ? "Checking…" : "Verify and sign in"}
              </button>
              <button
                type="button"
                className="mt-2 text-sm text-muted hover:text-brand-text bg-transparent"
                onClick={() => {
                  setNeedCode(false);
                  clearFlash();
                }}
              >
                Use a different account
              </button>
            </form>
          ) : (
          <form onSubmit={handleSubmit} className="gap-4">
            <label>
              Email or username
              <input
                type="text"
                name="email"
                autoComplete="username"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </label>
            <label>
              Password
              <input
                type="password"
                name="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </label>
            <p className={`${HINT_CLS} text-right -mt-1.5 mb-3`}>
              <Link to="/forgot-password">Forgot password?</Link>
            </p>
            <button
              type="submit"
              className={`${BTN_PRIMARY} w-full min-h-[2.875rem] mt-1`}
              disabled={submitting}
            >
              {submitting ? "Logging in…" : "Log in"}
            </button>
          </form>
          )}
          <p className="text-muted leading-normal mt-5 mb-0 text-[0.9375rem]">
            New to Postroom? <Link to="/register">Sign up</Link>
          </p>
        </div>
      </section>
    </main>
  );
}

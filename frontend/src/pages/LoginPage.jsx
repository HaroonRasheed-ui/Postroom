import React, { useEffect, useState } from "react";
import { setUiLanguage } from "../i18n/arabic";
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
  BTN_GHOST,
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
  const [securityOpen, setSecurityOpen] = useState(false);
  const [secStatus, setSecStatus] = useState(null);
  const [secSetup, setSecSetup] = useState(null);
  const [secQr, setSecQr] = useState("");
  const [secCode, setSecCode] = useState("");
  const [secBackupCodes, setSecBackupCodes] = useState(null);

  useEffect(() => {
    let live = true;
    if (!secSetup?.otpauth_uri) {
      setSecQr("");
      return undefined;
    }
    import("qrcode")
      .then((m) => m.toDataURL(secSetup.otpauth_uri, { margin: 1, width: 180, errorCorrectionLevel: "M" }))
      .then((url) => live && setSecQr(url))
      .catch(() => live && setSecQr(""));
    return () => {
      live = false;
    };
  }, [secSetup]);

  async function handleSecurityAccess(e) {
    e.preventDefault();
    if (submitting) return;
    clearFlash();
    setSubmitting(true);
    try {
      const { resp, data, ok } = await apiPost("/api/auth/2fa/security-access", { email, password });
      if (!ok) {
        showFlash(apiError(resp, data, "That email and system password do not match."), "error");
        return;
      }
      setSecStatus(data);
      setSecSetup(null);
      setSecBackupCodes(null);
      setSecCode("");
    } catch {
      showFlash("Can't reach the server. Check your connection and try again.", "error");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSecurityBeginSetup() {
    clearFlash();
    setSubmitting(true);
    try {
      const { resp, data, ok } = await apiPost("/api/auth/2fa/security-setup", {});
      if (!ok) {
        showFlash(apiError(resp, data, "Could not start two-step setup."), "error");
        return;
      }
      setSecSetup(data);
      setSecBackupCodes(null);
      setSecCode("");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSecurityConfirm(e) {
    e.preventDefault();
    clearFlash();
    setSubmitting(true);
    try {
      const { resp, data, ok } = await apiPost("/api/auth/2fa/security-confirm", { code: secCode });
      if (!ok) {
        showFlash(apiError(resp, data, "That code is not right."), "error");
        return;
      }
      setSecStatus(data);
      setSecSetup(null);
      setSecBackupCodes(data.backup_codes || []);
      setSecCode("");
      showFlash("Two-step verification is now on.", "ok");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleSecurityDisable(e) {
    e.preventDefault();
    clearFlash();
    setSubmitting(true);
    try {
      const { resp, data, ok } = await apiPost("/api/auth/2fa/security-disable", { code: secCode });
      if (!ok) {
        showFlash(apiError(resp, data, "Could not turn two-step verification off."), "error");
        return;
      }
      setSecStatus(data);
      setSecBackupCodes(null);
      setSecCode("");
      showFlash("Two-step verification is now off.", "ok");
    } finally {
      setSubmitting(false);
    }
  }

  function exitSecurityPanel() {
    apiPost("/api/auth/2fa/security-clear", {}).catch(() => {});
    setSecurityOpen(false);
    setSecStatus(null);
    setSecSetup(null);
    setSecBackupCodes(null);
    setSecCode("");
    clearFlash();
  }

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
        label="About Taslim"
        title="On-brand posts and videos, ready when your team is."
        description="Taslim writes the caption, designs the image or produces the video in your company's voice and colours, then publishes once you approve it."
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
            {securityOpen ? "Security (2FA)" : "Log in"}
          </h2>
          <p className={`${HINT_CLS} mb-6 text-[0.9375rem]`}>
            {securityOpen ? "Enter your system password to manage two-step verification." : "Sign in to your workspace."}
          </p>
          <FlashBanner flash={flash} />
          {securityOpen ? (
            !secStatus ? (
              <form onSubmit={handleSecurityAccess} className="gap-4">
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
                  System password
                  <input
                    type="password"
                    name="password"
                    autoComplete="current-password"
                    required
                    autoFocus
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                  />
                </label>
                <button type="submit" className={`${BTN_PRIMARY} w-full min-h-[2.875rem] mt-1`} disabled={submitting}>
                  {submitting ? "Verifying…" : "Continue to 2FA Security"}
                </button>
                <button type="button" className={`${BTN_GHOST} w-full`} onClick={exitSecurityPanel}>
                  Back to Log in
                </button>
              </form>
            ) : (
              <div className="grid gap-4">
                <div className="flex items-center justify-between gap-3 rounded-[12px] border border-line bg-surface-2 p-3.5">
                  <div className="flex items-center gap-3">
                    <span className={`grid place-items-center w-9 h-9 rounded-full ${secStatus.enabled ? "bg-ok-soft text-ok" : "bg-warn-soft text-warn"}`}>
                      <UiIcon name={secStatus.enabled ? "shield" : "key"} size={16} />
                    </span>
                    <div>
                      <div className="text-sm font-semibold text-ink">
                        Two-step verification: {secStatus.enabled ? "On" : "Off"}
                      </div>
                      <div className={HINT_CLS}>{secStatus.email}</div>
                    </div>
                  </div>
                  {!secStatus.enabled && !secSetup && (
                    <button type="button" className={BTN_PRIMARY} onClick={handleSecurityBeginSetup} disabled={submitting}>
                      Turn on
                    </button>
                  )}
                </div>

                {secSetup && (
                  <form onSubmit={handleSecurityConfirm} className="grid gap-3 rounded-[12px] border border-brand-line bg-brand-soft/40 p-3.5">
                    {secQr && (
                      <div className="flex justify-center">
                        <img src={secQr} alt="2FA QR code" width={156} height={156} className="rounded-[10px] border border-line bg-white p-1.5" />
                      </div>
                    )}
                    <div className="text-xs text-muted break-all">
                      Setup key: <code className="text-ink font-semibold">{secSetup.secret}</code>
                    </div>
                    <label>
                      6-digit code from authenticator
                      <input
                        type="text"
                        inputMode="numeric"
                        required
                        maxLength={8}
                        placeholder="123456"
                        value={secCode}
                        onChange={(e) => setSecCode(e.target.value)}
                      />
                    </label>
                    <div className="flex gap-2">
                      <button type="submit" className={`${BTN_PRIMARY} flex-1`} disabled={submitting}>
                        {submitting ? "Activating…" : "Enable 2FA"}
                      </button>
                      <button type="button" className={BTN_GHOST} onClick={() => setSecSetup(null)}>
                        Cancel
                      </button>
                    </div>
                  </form>
                )}

                {secBackupCodes && secBackupCodes.length > 0 && (
                  <div className="rounded-[12px] border border-ok-line bg-ok-soft/40 p-3.5 text-xs">
                    <div className="font-semibold text-ink mb-1.5">Save your backup codes</div>
                    <div className="grid grid-cols-2 gap-1 font-mono text-ink">
                      {secBackupCodes.map((c) => <span key={c}>{c}</span>)}
                    </div>
                  </div>
                )}

                {secStatus.enabled && (
                  <form onSubmit={handleSecurityDisable} className="grid gap-3 rounded-[12px] border border-line bg-surface-2 p-3.5">
                    <label>
                      Enter 6-digit code or backup code to turn off 2FA
                      <input
                        type="text"
                        required
                        maxLength={12}
                        placeholder="123456"
                        value={secCode}
                        onChange={(e) => setSecCode(e.target.value)}
                      />
                    </label>
                    <button type="submit" className={BTN_GHOST} disabled={submitting}>
                      {submitting ? "Updating…" : "Turn off 2FA"}
                    </button>
                  </form>
                )}

                <button type="button" className={`${BTN_PRIMARY} w-full`} onClick={exitSecurityPanel}>
                  Done — Back to Log in
                </button>
              </div>
            )
          ) : mustChangePw ? (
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
            <div className="flex items-center justify-between -mt-1.5 mb-3 text-xs">
              <button
                type="button"
                className="inline-flex items-center gap-1.5 font-medium text-brand-text hover:underline bg-transparent p-0"
                onClick={() => {
                  clearFlash();
                  setSecurityOpen(true);
                }}
              >
                <UiIcon name="shield" size={13} /> Security (2FA)
              </button>
              <Link to="/forgot-password" className={HINT_CLS}>Forgot password?</Link>
            </div>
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
            New to Taslim? <Link to="/register">Sign up</Link>
          </p>
          <p className="text-muted mt-3 mb-0 text-[0.8125rem]">
            <a href="/help">Help</a> · <a href="/support">Support</a> · <a href="/terms">Terms</a> ·{" "}
            <a href="/privacy">Privacy</a>
          </p>
          <p className="text-muted mt-2 mb-0 text-[0.8125rem]" data-no-translate>
            <button type="button" className="underline" onClick={() => setUiLanguage("en")}>English</button> ·{" "}
            <button type="button" className="underline" onClick={() => setUiLanguage("ar")}>العربية</button>
          </p>
        </div>
      </section>
    </main>
  );
}

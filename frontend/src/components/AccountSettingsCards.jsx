import React, { useEffect, useState } from "react";
import { apiError, apiGet, apiPost } from "../api/client";
import { UiIcon } from "./Icons";
import { BTN_GHOST, BTN_PRIMARY, HINT_CLS, PANEL_CLS, SPINNER_CLS, statusPillClass } from "../ui/classes";

const SECTION_CLS =
  "grid grid-cols-[minmax(0,260px)_minmax(0,1fr)] max-[900px]:grid-cols-1 gap-x-10 gap-y-4 py-7 border-t border-line";
const INTRO_CLS = "pl-3.5 border-l-[3px] border-l-accent";

function fmtDate(iso) {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  } catch {
    return iso;
  }
}

function ReadOnly({ label, value, hint }) {
  return (
    <div className="grid gap-1">
      <span className="text-[0.75rem] font-semibold uppercase tracking-wider text-muted inline-flex items-center gap-1.5">
        <UiIcon name="lock" size={11} /> {label}
      </span>
      <span className="text-[1rem] font-semibold text-ink">{value}</span>
      {hint ? <span className={HINT_CLS}>{hint}</span> : null}
    </div>
  );
}

/** Read-only license card with a "request a change" form (the admin approves it). */
export function PlanLicenseCard({ onMessage }) {
  const [state, setState] = useState(null);
  const [tier, setTier] = useState("");
  const [period, setPeriod] = useState("quarterly");
  const [saving, setSaving] = useState(false);
  const [open, setOpen] = useState(false);

  async function load() {
    const { data, ok } = await apiGet("/api/me/license", { cache: "no-store" });
    if (ok) {
      setState(data);
      const cur = data.license || {};
      setTier(cur.tier || (data.tiers || [])[1]?.code || (data.tiers || [])[0]?.code || "");
      if (cur.period && cur.period !== "demo") setPeriod(cur.period);
      // Ending soon or ended: open the renewal form straight away.
      if (cur.has_license && (cur.status === "expired" || (cur.status === "active" && cur.days_remaining <= 15))) setOpen(true);
    }
  }
  useEffect(() => {
    load();
  }, []);

  if (!state) return null;
  const lic = state.license || {};
  const tone = lic.status === "active" ? "ok" : lic.status === "scheduled" ? "" : lic.status === "none" ? "warn" : "err";
  const total = lic.starts_at && lic.expires_at ? (new Date(lic.expires_at) - new Date(lic.starts_at)) / 86400000 : 0;
  const pct = total > 0 ? Math.max(0, Math.min(100, Math.round((lic.days_remaining / total) * 100))) : 0;

  async function submit(e) {
    e.preventDefault();
    setSaving(true);
    try {
      const { resp, data, ok } = await apiPost("/api/me/plan-request", { tier, period });
      onMessage?.({ message: ok ? data.message : apiError(resp, data, "Could not send the request."), kind: ok ? "ok" : "error" });
      if (ok) {
        setOpen(false);
        load();
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <section id="plan" className={SECTION_CLS} aria-labelledby="setPlan">
      <div className={INTRO_CLS}>
        <h2 id="setPlan" className="text-[1.0625rem] mb-1 text-brand-text">Plan &amp; license</h2>
        <p className="text-muted text-[0.8125rem] m-0">Set by Postroom. Renew or ask for a change and we'll confirm it. We remind you before it ends.</p>
      </div>
      <div className={`${PANEL_CLS} grid gap-5`}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <span className="grid place-items-center w-11 h-11 rounded-[12px] gold-fill border">
              <UiIcon name="license" size={18} />
            </span>
            <div>
              <div className="text-[1.25rem] font-display font-semibold text-ink leading-tight">{lic.tier_label || "No plan"}</div>
              <div className={HINT_CLS}>{lic.period_label || "No billing period yet"}</div>
            </div>
          </div>
          <span className={statusPillClass(tone)}>{lic.status === "none" ? "not active" : lic.status}</span>
        </div>
        {lic.has_license && (
          <>
            <div className="grid grid-cols-4 max-[720px]:grid-cols-2 gap-4">
              <ReadOnly label="From" value={fmtDate(lic.starts_at)} />
              <ReadOnly label="To" value={fmtDate(lic.expires_at)} />
              <ReadOnly label="Days left" value={lic.status === "scheduled" ? "Starts later" : `${lic.days_remaining} of ${lic.total_days || Math.round(total)}`} />
              <ReadOnly label="Platforms" value={lic.max_platforms || "—"} />
            </div>
            <div className="h-2 rounded-full bg-sunken overflow-hidden" aria-hidden="true">
              <div className="h-full rounded-full bg-[linear-gradient(90deg,#8b5cf6,#a5b4fc)]" style={{ width: `${pct}%` }} />
            </div>
          </>
        )}
        {state.pending_request ? (
          <p className={`${HINT_CLS} m-0`}>
            Requested: <strong className="text-ink">{state.pending_request.tier_label}</strong> ·{" "}
            {state.pending_request.period_label}. Waiting for confirmation.
          </p>
        ) : open ? (
          <>
          {lic.has_license && (lic.status === "expired" || lic.days_remaining <= 15) && (
            <p className="m-0 rounded-[10px] bg-warn-soft text-warn px-3 py-2 text-[0.875rem] font-medium">
              {lic.status === "expired" ? "Your plan has ended." : `Your plan ends in ${lic.days_remaining} day${lic.days_remaining === 1 ? "" : "s"}.`} Pick a plan below and we'll renew it.
            </p>
          )}
          <form onSubmit={submit} className="grid grid-cols-[1fr_1fr_auto] max-[720px]:grid-cols-1 gap-3 items-end">
            <label>
              Tier
              <select value={tier} onChange={(e) => setTier(e.target.value)}>
                {(state.tiers || []).map((t) => (
                  <option key={t.code} value={t.code}>
                    {t.label} · up to {t.max_platforms} platform{t.max_platforms === 1 ? "" : "s"}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Duration
              <select value={period} onChange={(e) => setPeriod(e.target.value)}>
                {(state.periods || []).map((p) => (
                  <option key={p.code} value={p.code}>
                    {p.label}
                  </option>
                ))}
              </select>
            </label>
            <div className="flex gap-2">
              <button type="submit" className={BTN_PRIMARY} disabled={saving}>
                {saving ? "Sending…" : lic.has_license ? "Request renewal" : "Request this plan"}
              </button>
              <button type="button" className={BTN_GHOST} onClick={() => setOpen(false)}>
                Cancel
              </button>
            </div>
          </form>
          </>
        ) : (
          <div>
            <button type="button" className={BTN_GHOST} onClick={() => setOpen(true)}>
              {lic.has_license ? "Renew or change plan" : "Choose a plan"}
            </button>
          </div>
        )}
      </div>
    </section>
  );
}

/** Two-step verification with an authenticator app (TOTP) and backup codes. */
export function TwoFactorCard({ onMessage }) {
  const [status, setStatus] = useState(null);
  const [setup, setSetup] = useState(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState(null);
  const [busy, setBusy] = useState(false);
  const [askPw, setAskPw] = useState(false);
  const [pw, setPw] = useState("");
  const [qr, setQr] = useState("");

  useEffect(() => {
    let live = true;
    if (!setup?.otpauth_uri) {
      setQr("");
      return undefined;
    }
    import("qrcode")
      .then((m) => m.toDataURL(setup.otpauth_uri, { margin: 1, width: 196, errorCorrectionLevel: "M" }))
      .then((url) => live && setQr(url))
      .catch(() => live && setQr(""));
    return () => {
      live = false;
    };
  }, [setup]);

  async function load() {
    const { data, ok } = await apiGet("/api/security/2fa", { cache: "no-store" });
    if (ok) setStatus(data);
  }
  useEffect(() => {
    load();
  }, []);

  async function begin(e) {
    e?.preventDefault();
    setBusy(true);
    try {
      const { resp, data, ok } = await apiPost("/api/security/2fa/setup", { password: pw });
      if (!ok) {
        onMessage?.({ message: apiError(resp, data, "Could not start setup."), kind: "error" });
        return;
      }
      setPw("");
      setAskPw(false);
      setSetup(data);
      setCodes(null);
      setCode("");
    } finally {
      setBusy(false);
    }
  }

  async function confirm(e) {
    e.preventDefault();
    setBusy(true);
    try {
      const { resp, data, ok } = await apiPost("/api/security/2fa/confirm", { code });
      if (!ok) {
        onMessage?.({ message: apiError(resp, data, "That code is not right."), kind: "error" });
        return;
      }
      setCodes(data.backup_codes || []);
      setSetup(null);
      onMessage?.({ message: "Two-step verification is on.", kind: "ok" });
      load();
    } finally {
      setBusy(false);
    }
  }

  async function disable(e) {
    e.preventDefault();
    setBusy(true);
    try {
      const { resp, data, ok } = await apiPost("/api/security/2fa/disable", { code, password: pw });
      onMessage?.({ message: ok ? data.message : apiError(resp, data, "Could not turn it off."), kind: ok ? "ok" : "error" });
      if (ok) {
        setCode("");
        setPw("");
        setCodes(null);
        load();
      }
    } finally {
      setBusy(false);
    }
  }

  if (!status) return null;
  return (
    <section className={SECTION_CLS} aria-labelledby="set2fa">
      <div className={INTRO_CLS}>
        <h2 id="set2fa" className="text-[1.0625rem] mb-1 text-brand-text">Two-step verification</h2>
        <p className="text-muted text-[0.8125rem] m-0">
          Sign-ins also need a 6-digit code from Google Authenticator, Microsoft Authenticator or Authy.
        </p>
      </div>
      <div className={`${PANEL_CLS} grid gap-4`}>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <span className={`grid place-items-center w-10 h-10 rounded-full ${status.enabled ? "bg-ok-soft text-ok" : "bg-warn-soft text-warn"}`}>
              <UiIcon name={status.enabled ? "shield" : "key"} size={17} />
            </span>
            <div>
              <div className="font-semibold text-ink">{status.enabled ? "On" : "Off"}</div>
              <div className={HINT_CLS}>
                {status.enabled ? `${status.backup_codes_left} backup codes left` : "Recommended for every account"}
              </div>
            </div>
          </div>
          {!status.enabled && !setup && !askPw && (
            <button type="button" className={BTN_PRIMARY} onClick={() => setAskPw(true)} disabled={busy}>
              Turn on
            </button>
          )}
        </div>

        {askPw && !setup && (
          <form onSubmit={begin} className="grid gap-3 rounded-[12px] border border-brand-line bg-brand-soft/50 p-4">
            <p className="m-0 text-[0.9375rem]">
              <strong>Confirm it's you.</strong> Enter your Postroom password to set up two-step verification.
            </p>
            <div className="flex flex-wrap items-end gap-3">
              <label className="min-w-[240px] flex-1">
                Account password
                <input
                  type="password"
                  autoComplete="current-password"
                  required
                  autoFocus
                  value={pw}
                  onChange={(e) => setPw(e.target.value)}
                />
              </label>
              <button type="submit" className={BTN_PRIMARY} disabled={busy || !pw}>
                {busy ? <span className={SPINNER_CLS} aria-hidden="true" /> : null} Continue
              </button>
              <button type="button" className={BTN_GHOST} onClick={() => { setAskPw(false); setPw(""); }}>
                Cancel
              </button>
            </div>
          </form>
        )}

        {setup && (
          <form onSubmit={confirm} className="grid gap-4 rounded-[12px] border border-brand-line bg-brand-soft/50 p-4">
            {qr && (
              <div className="flex flex-wrap items-center gap-4">
                <img src={qr} alt="QR code for your authenticator app" width={156} height={156} className="rounded-[10px] border border-line bg-white p-1.5" />
                <p className="m-0 text-[0.9375rem] max-w-[34ch]">
                  Scan this with Google Authenticator, Microsoft Authenticator or Authy. Can't scan? Use the key below.
                </p>
              </div>
            )}
            <ol className="m-0 pl-5 grid gap-2 text-[0.9375rem]">
              <li>Or open your authenticator app and choose <strong>Add account</strong> › <strong>Enter a setup key</strong>.</li>
              <li>
                Account: <strong>Postroom</strong>. Key:
                <code className="ml-2 select-all rounded-[6px] border border-line bg-surface px-2 py-1 font-mono text-[0.9375rem] tracking-wider">
                  {setup.secret_grouped}
                </code>
                <button
                  type="button"
                  className="ml-2 text-xs font-semibold text-brand-text underline bg-transparent"
                  onClick={() => navigator.clipboard?.writeText(setup.secret)}
                >
                  Copy
                </button>
              </li>
              <li>
                On your phone you can also tap{" "}
                <a href={setup.otpauth_uri} className="font-semibold">
                  this link
                </a>{" "}
                to add it directly. Then type the 6-digit code it shows.
              </li>
            </ol>
            <div className="flex flex-wrap items-end gap-3">
              <label className="min-w-[180px]">
                Code
                <input
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  maxLength={6}
                  required
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  className="tracking-[0.3em] text-center font-semibold"
                  placeholder="123456"
                />
              </label>
              <button type="submit" className={BTN_PRIMARY} disabled={busy}>
                Verify and turn on
              </button>
              <button type="button" className={BTN_GHOST} onClick={() => setSetup(null)}>
                Cancel
              </button>
            </div>
          </form>
        )}

        {codes && (
          <div className="rounded-[12px] border border-[color-mix(in_srgb,var(--warn)_45%,transparent)] bg-warn-soft p-4 grid gap-3">
            <p className="m-0 font-semibold">Save these backup codes now. Each works once if you lose your phone.</p>
            <div className="grid grid-cols-4 max-[720px]:grid-cols-2 gap-2 font-mono text-[0.9375rem]">
              {codes.map((c) => (
                <span key={c} className="rounded-[6px] border border-line bg-surface px-2 py-1 text-center select-all">
                  {c}
                </span>
              ))}
            </div>
            <div>
              <button type="button" className={BTN_GHOST} onClick={() => navigator.clipboard?.writeText(codes.join("\n"))}>
                Copy all
              </button>
            </div>
          </div>
        )}

        {status.enabled && (
          <form onSubmit={disable} className="flex flex-wrap items-end gap-3 pt-2 border-t border-line">
            <label className="min-w-[200px]">
              Current code or backup code
              <input value={code} onChange={(e) => setCode(e.target.value)} required maxLength={12} />
            </label>
            <label className="min-w-[200px]">
              Account password
              <input type="password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} required />
            </label>
            <button type="submit" className={BTN_GHOST} disabled={busy}>
              Turn off
            </button>
          </form>
        )}
      </div>
    </section>
  );
}

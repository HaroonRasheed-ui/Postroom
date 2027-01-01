import RegisterLinesField from "../components/RegisterLinesField";
import FileInput from "../components/FileInput";
import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiError, apiGet, apiPost, apiPut } from "../api/client";
import AuthBrand, { AuthPoint } from "../components/AuthBrand";
import FlashBanner from "../components/FlashBanner";
import { useAuth } from "../context/AuthContext";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import {
  AUTH_CARD_CLS,
  AUTH_LAYOUT_CLS,
  AUTH_MAIN_CLS,
  HINT_CLS,
} from "../ui/classes";

const COUNTRY_CODES = [
  { name: "Saudi Arabia", code: "SA", dial: "+966" },
  { name: "United Arab Emirates", code: "AE", dial: "+971" },
  { name: "Pakistan", code: "PK", dial: "+92" },
  { name: "United Kingdom", code: "GB", dial: "+44" },
  { name: "United States", code: "US", dial: "+1" },
  { name: "Canada", code: "CA", dial: "+1" },
  { name: "Kuwait", code: "KW", dial: "+965" },
  { name: "Qatar", code: "QA", dial: "+974" },
  { name: "Bahrain", code: "BH", dial: "+973" },
  { name: "Oman", code: "OM", dial: "+968" },
  { name: "Jordan", code: "JO", dial: "+962" },
  { name: "Egypt", code: "EG", dial: "+20" },
  { name: "India", code: "IN", dial: "+91" },
  { name: "Turkey", code: "TR", dial: "+90" },
  { name: "Germany", code: "DE", dial: "+49" },
  { name: "France", code: "FR", dial: "+33" },
  { name: "Malaysia", code: "MY", dial: "+60" },
  { name: "Indonesia", code: "ID", dial: "+62" },
  { name: "Australia", code: "AU", dial: "+61" },
];

const WHITE_BTN =
  "rounded-lg border border-line-strong bg-surface px-3.5 py-2 text-sm font-semibold text-ink transition-all hover:bg-brand-soft hover:border-brand active:bg-brand active:text-brand-ink active:border-transparent disabled:cursor-not-allowed disabled:opacity-50";
const THEME_BTN =
  "gold-fill rounded-lg border px-3.5 py-2 text-sm font-semibold transition-all disabled:cursor-not-allowed disabled:opacity-50";

function getAssistantReply(question, accountType, step) {
  const q = question.toLowerCase();
  if (q.includes("otp") || q.includes("verify") || q.includes("code")) {
    return "Choose Email or WhatsApp, enter your contact details, and click Send OTP. Once you verify the 6-digit code, Stage 2 unlocks automatically.";
  }
  if (q.includes("company") || q.includes("individual") || q.includes("difference")) {
    return "Company accounts collect business details and a company logo for team branding. Individual accounts are tailored for personal/freelance brands.";
  }
  if (q.includes("approv") || q.includes("after") || q.includes("plan") || q.includes("package")) {
    return "After creating your account, an administrator reviews and approves it. Once approved and subscribed to a package, you can connect social channels and generate content.";
  }
  return step === 1
    ? `You're on Step 1 (${accountType === "company" ? "Company" : "Individual"} verification). Enter your credentials and verify via Email or WhatsApp OTP to continue.`
    : `You're on Step 2 (${accountType === "company" ? "Company" : "Individual"} profile). Fill in your brand details and click Create account.`;
}

export default function RegisterPage() {
  useDocumentTitle("Register");
  const navigate = useNavigate();
  const { flash, showFlash, clearFlash, applyServerPayload, themeMode, toggleThemeMode } = useAuth();

  const [accountType, setAccountType] = useState("company");
  const [catalog, setCatalog] = useState({ tiers: [], periods: [] });
  const [reqTier, setReqTier] = useState("growth");
  const [reqPeriod, setReqPeriod] = useState("demo");
  useEffect(() => {
    apiGet("/api/plans/catalog")
      .then(({ data, ok }) => ok && setCatalog({ tiers: data.tiers || [], periods: data.periods || [] }))
      .catch(() => {});
  }, []);
  const [step, setStep] = useState(1); // 1 = Verification, 2 = Profile Info
  const [countryQuery, setCountryQuery] = useState("");
  const [dialCode, setDialCode] = useState("");
  const [localPhone, setLocalPhone] = useState("");
  const [regLines, setRegLines] = useState([]);
  const [form, setForm] = useState({
    email: "",
    username: "",
    contact_number: "",
    password: "",
    company_name: "",
    website: "",
    what_they_do: "",
    audience: "",
    offer: "",
    proof: "",
    voice: "",
    brand_colors: "",
  });
  const [logoFile, setLogoFile] = useState(null);

  // OTP state
  const [otpChannel, setOtpChannel] = useState("email");
  const [otpCode, setOtpCode] = useState("");
  const [otpSentInfo, setOtpSentInfo] = useState(null);
  const [otpToken, setOtpToken] = useState("");
  const [verifiedTarget, setVerifiedTarget] = useState("");
  const [otpBusy, setOtpBusy] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  // Side-by-side onboarding assistant chat state
  const [chatInput, setChatInput] = useState("");
  const [chatMessages, setChatMessages] = useState([
    {
      role: "assistant",
      text: "Welcome to Taslim! Select Company or Individual, then verify your Email or WhatsApp OTP to unlock your profile form.",
    },
  ]);

  function syncPhone(nextDial, nextLocal) {
    const digits = String(nextLocal || "").replace(/\D/g, "").replace(/^0+/, "");
    const combined = digits ? (nextDial ? `${nextDial}${digits}` : digits) : "";
    setForm((prev) => ({ ...prev, contact_number: combined }));
    if (otpChannel === "whatsapp" && combined !== verifiedTarget && otpToken) {
      setOtpToken("");
      setVerifiedTarget("");
    }
  }

  function handleCountryChange(e) {
    const val = e.target.value;
    setCountryQuery(val);
    const q = val.trim().toLowerCase();
    if (!q) {
      setDialCode("");
      syncPhone("", localPhone);
      return;
    }
    const match = COUNTRY_CODES.find(
      (c) =>
        `${c.name} (${c.dial})`.toLowerCase() === q ||
        c.name.toLowerCase() === q ||
        c.name.toLowerCase().startsWith(q) ||
        c.code.toLowerCase() === q ||
        c.dial === val.trim() ||
        c.dial.replace("+", "") === q
    );
    if (match) {
      setDialCode(match.dial);
      syncPhone(match.dial, localPhone);
    } else if (/^\+?\d{1,4}$/.test(q)) {
      const customDial = q.startsWith("+") ? q : `+${q}`;
      setDialCode(customDial);
      syncPhone(customDial, localPhone);
    }
  }

  function handleLocalPhoneChange(e) {
    const raw = e.target.value;
    setLocalPhone(raw);
    syncPhone(dialCode, raw);
  }

  function updateField(name) {
    return (e) => {
      const val = e.target.value;
      setForm((prev) => ({ ...prev, [name]: val }));
      // If user edits the verified email/phone target, require re-verification of the new target
      if (
        (otpChannel === "email" && name === "email" && val.trim() !== verifiedTarget) ||
        (otpChannel === "whatsapp" && name === "contact_number" && val.trim() !== verifiedTarget)
      ) {
        if (otpToken) {
          setOtpToken("");
          setVerifiedTarget("");
        }
      }
    };
  }

  function handleSendChat(textOverride) {
    const q = String(textOverride ?? chatInput).trim();
    if (!q) return;
    const reply = getAssistantReply(q, accountType, step);
    setChatMessages((prev) => [...prev, { role: "user", text: q }, { role: "assistant", text: reply }]);
    if (!textOverride) setChatInput("");
  }

  async function handleSendOtp() {
    clearFlash();
    const target = otpChannel === "email" ? form.email.trim() : form.contact_number.trim();
    if (!target) {
      showFlash(`Enter your ${otpChannel === "email" ? "email" : "WhatsApp contact number"} first.`, "error");
      return;
    }
    setOtpBusy(true);
    try {
      const { resp, data, ok } = await apiPost("/api/auth/otp/send", {
        target,
        channel: otpChannel,
        purpose: "signup",
      });
      if (!ok) {
        showFlash(apiError(resp, data, "Could not send OTP."), "error");
        return;
      }
      setOtpSentInfo(data);
      setOtpToken("");
      setVerifiedTarget("");
      showFlash(
        data.dev_code
          ? `OTP sent (Dev mode code: ${data.dev_code})`
          : `Verification code sent via ${otpChannel}.`,
        "ok"
      );
    } catch {
      showFlash("Can't reach the server to send OTP.", "error");
    } finally {
      setOtpBusy(false);
    }
  }

  async function handleVerifyOtp() {
    clearFlash();
    const target = otpChannel === "email" ? form.email.trim() : form.contact_number.trim();
    if (!target || !otpCode.trim()) {
      showFlash("Enter the 6-digit OTP code.", "error");
      return;
    }
    setOtpBusy(true);
    try {
      const { resp, data, ok } = await apiPost("/api/auth/otp/verify", {
        target,
        channel: otpChannel,
        code: otpCode.trim(),
        purpose: "signup",
      });
      if (!ok) {
        setOtpToken("");
        setVerifiedTarget("");
        showFlash(apiError(resp, data, "Invalid or expired OTP code."), "error");
        return;
      }
      const token = data.otp_verification_token || "";
      if (!token) {
        showFlash("Verification did not return a valid session token. Please retry.", "error");
        return;
      }
      setOtpToken(token);
      setVerifiedTarget(target);
      showFlash("Verification successful! You can now continue to Step 2.", "ok");
    } catch {
      showFlash("Can't reach the server to verify OTP.", "error");
    } finally {
      setOtpBusy(false);
    }
  }

  function handleProceedToStep2() {
    clearFlash();
    if (!form.email.trim()) {
      showFlash("Please enter your email address.", "error");
      return;
    }
    if (!form.password || form.password.length < 8) {
      showFlash("Password must be at least 8 characters.", "error");
      return;
    }
    if (!otpToken) {
      showFlash("Please verify your Email or WhatsApp OTP before continuing.", "error");
      return;
    }
    setStep(2);
    setChatMessages((prev) => [
      ...prev,
      {
        role: "assistant",
        text:
          accountType === "company"
            ? "Verification complete! Now enter your Company details and upload your brand logo."
            : "Verification complete! Now enter your Individual profile details.",
      },
    ]);
  }

  async function handleSubmit(e) {
    e.preventDefault();
    if (submitting) return;
    clearFlash();
    if (!otpToken) {
      setStep(1);
      showFlash("Your verification token is missing or expired. Please verify OTP first.", "error");
      return;
    }
    setSubmitting(true);
    try {
      let resp;
      let data;
      let ok;
      const payloadFields = {
        ...form,
        voice: form.voice.trim() || "Professional",
        brand_colors: form.brand_colors.trim() || "#0B2436",
      };
      if (logoFile) {
        const fd = new FormData();
        Object.entries(payloadFields).forEach(([k, v]) => fd.append(k, v));
        fd.append("account_type", accountType);
        fd.append("otp_channel", otpChannel);
        fd.append("otp_verification_token", otpToken);
        fd.append("logo", logoFile);
        fd.append("requested_tier", reqTier);
        fd.append("requested_period", reqPeriod);
        const r = await fetch("/api/auth/register-with-logo", {
          method: "POST",
          credentials: "same-origin",
          body: fd,
        });
        data = await r.json().catch(() => ({}));
        resp = r;
        ok = r.ok && data?.ok !== false;
      } else {
        const res = await apiPost("/api/auth/register", {
          ...payloadFields,
          account_type: accountType,
          otp_channel: otpChannel,
          otp_verification_token: otpToken,
          requested_tier: reqTier,
          requested_period: reqPeriod,
        });
        resp = res.resp;
        data = res.data;
        ok = res.ok;
      }
      if (!ok) {
        showFlash(apiError(resp, data, "Could not complete registration."), "error");
        return;
      }
      applyServerPayload(data);
      // Business lines: the ones typed on the form, or Taslim splits the profile into lines by itself.
      const typed = regLines.filter((l) => l.name.trim());
      if (typed.length) {
        apiPut("/api/profile/business-lines", { business_lines: typed }).catch(() => {});
      } else if (accountType !== "individual") {
        apiPost("/api/profile/business-lines/suggest", { save: true }).catch(() => {});
      }
      navigate("/dashboard", { replace: true });
    } catch {
      showFlash("Can't reach the server. Check your connection and try again.", "error");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className={`${AUTH_LAYOUT_CLS} min-[901px]:h-screen min-[901px]:overflow-hidden`}>
      <AuthBrand
        ordered
        compact
        showLogo={false}
        label="How Taslim works"
        title="Register once. Verified, approved, and ready to publish."
        description="Complete Step 1 verification, then enter your brand details in Step 2."
        foot="New accounts require administrator approval and an active package to generate content."
      >
        <AuthPoint badge="1">
          <strong>Verify Account:</strong> Choose Company or Individual and verify via Email or WhatsApp OTP.
        </AuthPoint>
        <AuthPoint badge="2">
          <strong>Profile & Brand:</strong> Enter your business or personal details and brand logo after OTP verification.
        </AuthPoint>

        {/* Side-by-side Onboarding Assistant Chat (compact, no internal scroll) */}
        <li className="mt-1 w-full max-w-[440px] rounded-xl border border-[rgba(255,255,255,0.18)] bg-[rgba(11,16,32,0.55)] p-3 text-xs text-side-ink backdrop-blur">
          <div className="mb-1.5 flex items-center justify-between">
            <span className="text-[11px] font-bold uppercase tracking-wider text-accent-on-dark">Onboarding Assistant</span>
            <span className="rounded bg-white/15 px-2 py-0.5 text-[10px] font-semibold">
              Step {step} of 2
            </span>
          </div>
          <div className="mb-2 space-y-1.5">
            {chatMessages.slice(-2).map((m, idx) => (
              <div
                key={idx}
                className={`rounded-lg px-2.5 py-1.5 leading-snug ${
                  m.role === "user"
                    ? "ml-6 bg-[#eef2ff] text-[#0b1020] font-medium"
                    : "mr-2 bg-white/10 text-side-ink"
                }`}
              >
                {m.text}
              </div>
            ))}
          </div>
          <div className="mb-2 flex flex-wrap gap-1.5">
            {["How does OTP work?", "Company vs Individual?", "After signup?"].map((prompt) => (
              <button
                key={prompt}
                type="button"
                onClick={() => handleSendChat(prompt)}
                className="rounded-md border border-[rgba(255,255,255,0.22)] bg-[#eef2ff] px-2 py-1 text-[11px] font-semibold text-[#0b1020] transition-colors hover:bg-[#a5b4fc] active:bg-[#8b5cf6]"
              >
                {prompt}
              </button>
            ))}
          </div>
          <div className="flex gap-1.5">
            <input
              value={chatInput}
              onChange={(e) => setChatInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  handleSendChat();
                }
              }}
              placeholder="Ask about signup or OTP..."
              className="w-full rounded-lg border border-[rgba(255,255,255,0.18)] bg-[#eef2ff] px-2.5 py-1 text-xs text-[#0b1020] placeholder:text-[#64748b]"
            />
            <button
              type="button"
              onClick={() => handleSendChat()}
              className="shrink-0 rounded-lg gold-fill border px-3 py-1 text-xs font-semibold"
            >
              Ask
            </button>
          </div>
        </li>
      </AuthBrand>

      <section className={`${AUTH_MAIN_CLS} relative py-4! px-[clamp(1rem,3vw,2.5rem)]! min-[901px]:h-screen min-[901px]:overflow-y-auto`}>
        <button
          type="button"
          onClick={toggleThemeMode}
          className="absolute right-4 top-4 z-10 rounded-full border border-line bg-surface px-3 py-1 text-xs font-semibold text-ink shadow-sm hover:bg-surface-2"
        >
          {themeMode === "dark" ? "☀️ Light" : "🌙 Dark"}
        </button>
        <div className={`${AUTH_CARD_CLS} my-auto max-w-[560px] p-5! max-[540px]:p-4!`}>
          <FlashBanner flash={flash} onDismiss={clearFlash} />

          <div className="mb-3 flex items-center justify-between gap-2">
            <div>
              <h1 className="m-0 mb-0.5 font-display text-2xl font-bold tracking-[-0.02em] text-brand-text">
                Create account
              </h1>
              <p className="m-0 text-sm text-muted">
                {step === 1
                  ? "Step 1 of 2: Choose account type & verify OTP."
                  : `Step 2 of 2: ${accountType === "company" ? "Company" : "Individual"} information.`}
              </p>
            </div>
            <span className="rounded-full border border-brand-line bg-surface px-3 py-1 text-xs font-bold text-brand-text">
              Step {step} / 2
            </span>
          </div>

          {/* Account Type Selector (White default -> Brand Theme selected) */}
          <div className="mb-4 grid grid-cols-2 gap-2">
            {[
              { id: "company", label: "Company" },
              { id: "individual", label: "Individual" },
            ].map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setAccountType(opt.id)}
                className={accountType === opt.id ? THEME_BTN : WHITE_BTN}
              >
                {opt.label}
              </button>
            ))}
          </div>

          {step === 1 ? (
            <div className="grid gap-3">
              <div className="grid grid-cols-2 gap-3 max-[540px]:grid-cols-1">
                <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                  Email
                  <input
                    type="email"
                    required
                    value={form.email}
                    onChange={updateField("email")}
                    placeholder="you@company.com"
                  />
                </label>
                <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                  Username
                  <input
                    value={form.username}
                    onChange={updateField("username")}
                    placeholder="your_handle"
                  />
                </label>
              </div>

              <div className="grid grid-cols-2 gap-3 max-[540px]:grid-cols-1">
                <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                  Country (Name or Code)
                  <input
                    list="postroom-country-codes"
                    value={countryQuery}
                    onChange={handleCountryChange}
                    placeholder="e.g. Saudi Arabia, Pakistan, +92"
                  />
                  <datalist id="postroom-country-codes">
                    {COUNTRY_CODES.map((c) => (
                      <option key={`${c.code}-${c.dial}`} value={`${c.name} (${c.dial})`} />
                    ))}
                  </datalist>
                </label>
                <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                  Contact Number (WhatsApp)
                  <div className="flex items-center overflow-hidden rounded-lg border border-brand-line bg-surface">
                    <span
                      className={`shrink-0 border-r border-brand-line px-2.5 py-2 text-xs font-bold ${
                        dialCode
                          ? "gold-fill"
                          : "bg-surface-2 text-muted"
                      }`}
                    >
                      {dialCode || "Code"}
                    </span>
                    <input
                      type="tel"
                      className="w-full border-0! bg-transparent! focus:ring-0!"
                      value={localPhone}
                      onChange={handleLocalPhoneChange}
                      placeholder="e.g. 5XXXXXXXX"
                      inputMode="tel"
                    />
                  </div>
                </label>
              </div>
              <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                Password
                <input
                  type="password"
                  required
                  minLength={8}
                  maxLength={72}
                  value={form.password}
                  onChange={updateField("password")}
                  placeholder="At least 8 characters"
                />
              </label>

              {/* OTP Verification Section */}
              <div className="grid gap-2.5 rounded-lg border border-line bg-surface-2 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-ink">Verify via OTP</span>
                  <div className="flex items-center gap-1.5">
                    {[
                      { id: "email", label: "Email OTP" },
                      { id: "whatsapp", label: "WhatsApp OTP" },
                    ].map((ch) => (
                      <button
                        key={ch.id}
                        type="button"
                        onClick={() => {
                          setOtpChannel(ch.id);
                          setOtpToken("");
                          setVerifiedTarget("");
                        }}
                        className={`rounded-md border px-2.5 py-1 text-xs font-semibold transition-all ${
                          otpChannel === ch.id
                            ? "gold-fill"
                            : "border-line-strong bg-surface text-ink hover:bg-brand-soft"
                        }`}
                      >
                        {ch.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={handleSendOtp}
                    disabled={otpBusy}
                    className={`${otpSentInfo ? THEME_BTN : WHITE_BTN} py-1.5! px-3! text-xs!`}
                  >
                    {otpBusy ? "Sending…" : otpSentInfo ? "Resend OTP" : "Send OTP"}
                  </button>
                  <input
                    value={otpCode}
                    onChange={(e) => setOtpCode(e.target.value)}
                    placeholder="6-digit code"
                    className="w-32 py-1.5! text-xs"
                  />
                  <button
                    type="button"
                    onClick={handleVerifyOtp}
                    disabled={otpBusy}
                    className={`${otpToken ? THEME_BTN : WHITE_BTN} py-1.5! px-3! text-xs!`}
                  >
                    {otpToken ? "Verified ✓" : "Verify OTP"}
                  </button>
                  {otpSentInfo?.dev_code && (
                    <span className="font-mono text-xs text-brand-text">Dev OTP: {otpSentInfo.dev_code}</span>
                  )}
                </div>
              </div>

              <div className="mt-1 flex items-center justify-between gap-2">
                <span className="text-xs text-muted">
                  {otpToken ? "OTP verified. Ready for Step 2." : "Complete OTP verification to unlock Step 2."}
                </span>
                <button
                  type="button"
                  onClick={handleProceedToStep2}
                  className={otpToken ? THEME_BTN : WHITE_BTN}
                >
                  Continue to Step 2 →
                </button>
              </div>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="grid gap-3">
              <div className="flex items-center justify-between rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-900">
                <span>
                  Verified ({otpChannel}): <strong>{verifiedTarget || form.email}</strong>
                </span>
                <button
                  type="button"
                  onClick={() => setStep(1)}
                  className={`${WHITE_BTN} py-1! px-2.5! text-xs!`}
                >
                  ← Back
                </button>
              </div>

              {accountType === "individual" ? (
                <>
                  <div className="grid grid-cols-2 gap-3 max-[540px]:grid-cols-1">
                    <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                      Full Name
                      <input
                        required
                        value={form.company_name}
                        onChange={updateField("company_name")}
                        placeholder="e.g. Tariq Al-Mansoor"
                      />
                    </label>
                    <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                      Personal / Portfolio Website <span className={HINT_CLS}>optional</span>
                      <input
                        type="url"
                        value={form.website}
                        onChange={updateField("website")}
                        placeholder="https://example.com"
                      />
                    </label>
                  </div>

                  <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                    Personal or Brand Logo <span className={HINT_CLS}>optional · PNG, JPG, WEBP</span>
                    <FileInput
                      accept="image/png,image/jpeg,image/webp"
                      onChange={(e) => setLogoFile(e.target.files?.[0] || null)}
                    />
                  </label>

                  <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                    Profession or Industry
                    <textarea
                      rows={2}
                      required
                      value={form.what_they_do}
                      onChange={updateField("what_they_do")}
                      placeholder="Financial consultant, creator, coach..."
                    />
                  </label>

                  <div className="grid grid-cols-2 gap-3 max-[540px]:grid-cols-1">
                    <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                      Target Audience
                      <input
                        required
                        value={form.audience}
                        onChange={updateField("audience")}
                        placeholder="Founders, SMEs, professionals"
                      />
                    </label>
                    <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                      Products or Services Offered
                      <input
                        required
                        value={form.offer}
                        onChange={updateField("offer")}
                        placeholder="1-on-1 advisory, courses"
                      />
                    </label>
                  </div>

                  <div className="grid grid-cols-2 gap-3 max-[540px]:grid-cols-1">
                    <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                      Credentials / Proof <span className={HINT_CLS}>optional</span>
                      <input
                        value={form.proof}
                        onChange={updateField("proof")}
                        placeholder="10+ years experience"
                      />
                    </label>
                    <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                      Brand Colours <span className={HINT_CLS}>optional</span>
                      <input
                        value={form.brand_colors}
                        onChange={updateField("brand_colors")}
                        placeholder="Navy #0B2436, Teal #0F4C5C"
                      />
                    </label>
                  </div>
                </>
              ) : (
                <>
                  <div className="grid grid-cols-2 gap-3 max-[540px]:grid-cols-1">
                    <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                      Company Name
                      <input
                        required
                        value={form.company_name}
                        onChange={updateField("company_name")}
                        placeholder="Acme Advisory"
                      />
                    </label>
                    <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                      Company Website <span className={HINT_CLS}>optional</span>
                      <input
                        type="url"
                        value={form.website}
                        onChange={updateField("website")}
                        placeholder="https://example.com"
                      />
                    </label>
                  </div>

                  <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                    Company Logo <span className={HINT_CLS}>PNG, JPG, or WEBP (max 5 MB)</span>
                    <FileInput
                      accept="image/png,image/jpeg,image/webp"
                      onChange={(e) => setLogoFile(e.target.files?.[0] || null)}
                    />
                  </label>

                  <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                    Industry / What You Do
                    <textarea
                      rows={2}
                      required
                      value={form.what_they_do}
                      onChange={updateField("what_they_do")}
                      placeholder="Audit, accounting, and advisory services..."
                    />
                  </label>
                  <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                    Target Audience
                    <input
                      required
                      value={form.audience}
                      onChange={updateField("audience")}
                      placeholder="CEOs, CFOs, and growing businesses"
                    />
                  </label>
                  <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                    Products or Services / Offer
                    <input
                      required
                      value={form.offer}
                      onChange={updateField("offer")}
                      placeholder="Book a consultation"
                    />
                  </label>
                  <RegisterLinesField lines={regLines} setLines={setRegLines} />
                  <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                    Proof
                    <input
                      required
                      value={form.proof}
                      onChange={updateField("proof")}
                      placeholder="Licensed CPAs serving 100+ clients"
                    />
                  </label>
                  <div className="grid grid-cols-2 gap-3 max-[540px]:grid-cols-1">
                    <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                      Tone of Voice
                      <input
                        required
                        value={form.voice}
                        onChange={updateField("voice")}
                        placeholder="Warm, clear, authoritative"
                      />
                    </label>
                    <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                      Brand Colours
                      <input
                        required
                        value={form.brand_colors}
                        onChange={updateField("brand_colors")}
                        placeholder="Navy #0B2436, Teal #0F4C5C"
                      />
                    </label>
                  </div>
                </>
              )}

              {catalog.tiers.length > 0 && (
                <fieldset className="mt-1 grid gap-2 rounded-[12px] border border-line p-3">
                  <legend className="px-1 text-[0.8125rem] font-semibold text-ink">Choose your plan</legend>
                  <div className="grid grid-cols-3 max-[540px]:grid-cols-1 gap-2">
                    {catalog.tiers.map((t) => (
                      <button
                        key={t.code}
                        type="button"
                        onClick={() => setReqTier(t.code)}
                        className={`rounded-[10px] border px-3 py-2.5 text-left transition-all ${
                          reqTier === t.code ? "gold-fill shadow-sm" : "border-line bg-surface hover:border-brand"
                        }`}
                      >
                        <span className="block font-semibold">{t.label}</span>
                        <span className="block text-[0.75rem] opacity-80">
                          {t.max_platforms} platform{t.max_platforms === 1 ? "" : "s"}
                          {t.allow_paid_ai ? " · AI video" : ""}
                        </span>
                      </button>
                    ))}
                  </div>
                  <label className="grid gap-1 text-[0.8125rem] font-semibold text-ink">
                    Billing period
                    <select value={reqPeriod} onChange={(e) => setReqPeriod(e.target.value)}>
                      {catalog.periods.map((pr) => (
                        <option key={pr.code} value={pr.code}>
                          {pr.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <p className={`${HINT_CLS} m-0`}>Your account and plan are activated after our team approves them.</p>
                </fieldset>
              )}

              <div className="mt-1 flex items-center justify-end gap-2">
                <button className={THEME_BTN} type="submit" disabled={submitting}>
                  {submitting ? "Creating account…" : "Create account"}
                </button>
              </div>
            </form>
          )}

          <p className="mt-4 mb-0 text-sm text-muted">
            Already registered?{" "}
            <Link to="/login" className="font-semibold text-brand-text no-underline hover:underline">
              Log in
            </Link>
          </p>
        </div>
      </section>
    </main>
  );
}

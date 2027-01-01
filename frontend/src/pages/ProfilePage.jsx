import FileInput from "../components/FileInput";
import React, { useEffect, useState } from "react";
import { apiError, apiGet, apiPatch, apiPost, apiPut } from "../api/client";
import FlashBanner from "../components/FlashBanner";
import OffersCard from "../components/OffersCard";
import BusinessLinesCard from "../components/BusinessLinesCard";
import { BrandSwatches } from "../components/Icons";
import { PlanLicenseCard } from "../components/AccountSettingsCards";
import { useAuth } from "../context/AuthContext";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import { BTN_GHOST, BTN_PRIMARY, HINT_CLS, PAGE_HEAD_CLS, PANEL_CLS } from "../ui/classes";

const SECTION_CLS =
  "grid grid-cols-[minmax(0,260px)_minmax(0,1fr)] max-[900px]:grid-cols-1 gap-x-10 gap-y-4 py-7 border-t border-line first-of-type:border-t-0 first-of-type:pt-1";
const INTRO_CLS = "pl-3.5 border-l-[3px] border-l-accent";
const FOOTER_CLS =
  "sticky bottom-0 z-[5] flex flex-wrap items-center justify-between gap-3 mt-2 py-4 border-t border-brand-line bg-canvas";

export default function ProfilePage() {
  useDocumentTitle("Profile");
  const { company, user, isAdmin, isSuperAdmin, impersonating, applyServerPayload, flash: globalFlash, clearFlash } = useAuth();
  const nameLocked = !isAdmin && !isSuperAdmin && !impersonating;
  const [banner, setBanner] = useState(null);
  const [loading, setLoading] = useState(true);
  const [allAccounts, setAllAccounts] = useState([]);
  const [selectedCompanyId, setSelectedCompanyId] = useState(null);
  const [adminNewPw, setAdminNewPw] = useState("");
  const [adminResettingPw, setAdminResettingPw] = useState(false);

  const [form, setForm] = useState({
    company_name: company?.company_name || "",
    what_they_do: company?.what_they_do || "",
    website: company?.website || "",
    audience: company?.audience || "",
    offer: company?.offer || "",
    proof: company?.proof || "",
    voice: company?.voice || "",
    brand_colors: company?.brand_colors || "",
    business_type: company?.profile_extra?.business_type || "",
    languages: company?.profile_extra?.languages || [],
    objective: company?.profile_extra?.objective || "",
    blocked_wording: (company?.profile_extra?.blocked_wording || []).join(", "),
  });
  const [savingProfile, setSavingProfile] = useState(false);

  const [pwForm, setPwForm] = useState({
    current_password: "",
    new_password: "",
    confirm_password: "",
  });
  const [savingPw, setSavingPw] = useState(false);

  const [brandKit, setBrandKit] = useState({
    display_name: company?.company_name || "",
    primary_colour: "#16325C",
    secondary_colour: "#0F8B8D",
    website: company?.website || "",
    email: company?.email || "",
    phone: "",
    cta_text: "",
    has_logo: false,
    logo_url: null,
    logo_light_url: null,
    logo_dark_url: null,
  });
  const [savingKit, setSavingKit] = useState(false);
  const [uploadingLogo, setUploadingLogo] = useState(false);
  const [dismissKitPrompt, setDismissKitPrompt] = useState(() => {
    try {
      return window.localStorage.getItem("postroom_dismiss_brand_prompt") === "1";
    } catch {
      return false;
    }
  });

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const { resp, data, ok } = await apiGet("/api/profile", { cache: "no-store" });
        const bkRes = await apiGet("/api/brand", { cache: "no-store" });
        if (!active) return;
        if (bkRes.ok && bkRes.data?.brand_kit) {
          setBrandKit(bkRes.data.brand_kit);
        }
        if (ok && data.company) {
          applyServerPayload(data);
          setSelectedCompanyId((prev) => prev || data.company.id);
          setForm({
            company_name: data.company.company_name || "",
            what_they_do: data.company.what_they_do || "",
            website: data.company.website || "",
            audience: data.company.audience || "",
            offer: data.company.offer || "",
            proof: data.company.proof || "",
            voice: data.company.voice || "",
            brand_colors: data.company.brand_colors || "",
            business_type: data.company.profile_extra?.business_type || "",
            languages: data.company.profile_extra?.languages || [],
            objective: data.company.profile_extra?.objective || "",
            blocked_wording: (data.company.profile_extra?.blocked_wording || []).join(", "),
          });
        } else if (!ok) {
          setBanner({ message: apiError(resp, data, "Could not load profile."), kind: "error" });
        }
        if (isSuperAdmin) {
          const accRes = await apiGet("/api/admin/users", { cache: "no-store" });
          if (active && accRes.ok) {
            setAllAccounts(accRes.data.users || []);
          }
        }
      } catch {
        if (active) {
          setBanner({ message: "Can't reach the server. Refresh to try again.", kind: "error" });
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    return () => {
      active = false;
    };
  }, [applyServerPayload]);

  function updateField(name) {
    return (e) => setForm((prev) => ({ ...prev, [name]: e.target.value }));
  }

  async function handleSelectAdminCompany(nextIdStr) {
    const cid = Number(nextIdStr);
    if (!cid) return;
    setSelectedCompanyId(cid);
    clearFlash();
    setBanner(null);
    const res = await apiGet(`/api/admin/companies/${cid}/data`, { cache: "no-store" });
    if (!res.ok) {
      setBanner({ message: apiError(res.resp, res.data, "Could not load selected account."), kind: "error" });
      return;
    }
    const prof = res.data.profile || {};
    setForm({
      company_name: prof.company_name || "",
      what_they_do: prof.what_they_do || "",
      website: prof.website || "",
      audience: prof.audience || "",
      offer: prof.offer || "",
      proof: prof.proof || "",
      voice: prof.voice || "",
      brand_colors: prof.brand_colors || "",
      business_type: prof.profile_extra?.business_type || "",
      languages: prof.profile_extra?.languages || [],
      objective: prof.profile_extra?.objective || "",
      blocked_wording: (prof.profile_extra?.blocked_wording || []).join(", "),
    });
    if (res.data.brand_kit) {
      setBrandKit((prev) => ({ ...prev, ...res.data.brand_kit }));
    }
  }

  async function handleSaveProfile(e) {
    e.preventDefault();
    if (savingProfile) return;
    clearFlash();
    setBanner(null);
    setSavingProfile(true);
    try {
      const editingOther = isSuperAdmin && selectedCompanyId && Number(selectedCompanyId) !== Number(company?.id);
      if (editingOther) {
        const { resp, data, ok } = await apiPatch(`/api/admin/users/${selectedCompanyId}`, form);
        if (!ok) {
          setBanner({ message: apiError(resp, data, "Could not save profile."), kind: "error" });
          return;
        }
        setBanner({ message: `Saved profile & brand details for ${data.user?.company_name || "account"}.`, kind: "ok" });
      } else {
        const { resp, data, ok } = await apiPost("/api/profile", form);
        if (!ok) {
          setBanner({ message: apiError(resp, data, "Could not save profile."), kind: "error" });
          return;
        }
        applyServerPayload(data);
        setBanner({ message: data.message || "Profile saved.", kind: "ok" });
      }
    } catch {
      setBanner({
        message: "Can't reach the server. Check your connection and try again.",
        kind: "error",
      });
    } finally {
      setSavingProfile(false);
    }
  }

  async function handleChangePassword(e) {
    e.preventDefault();
    if (savingPw) return;
    clearFlash();
    setBanner(null);
    setSavingPw(true);
    try {
      const { resp, data, ok } = await apiPost("/api/profile/password", pwForm);
      if (!ok) {
        setBanner({ message: apiError(resp, data, "Could not change password."), kind: "error" });
        return;
      }
      setPwForm({ current_password: "", new_password: "", confirm_password: "" });
      setBanner({ message: data.message || "Password changed successfully.", kind: "ok" });
    } catch {
      setBanner({
        message: "Can't reach the server. Check your connection and try again.",
        kind: "error",
      });
    } finally {
      setSavingPw(false);
    }
  }

  const activeFlash = banner || globalFlash;

  return (
    <>
      <header className={PAGE_HEAD_CLS}>
        <div className="col-start-1 relative">
          <h1 className="mb-0">Settings &amp; security</h1>
          <p className="m-0 text-[0.875rem]">Your company profile, brand, plan and sign-in security.</p>
        </div>
      </header>

      <FlashBanner flash={activeFlash} />

      {isSuperAdmin && (
        <p className={`${HINT_CLS} -mt-1 mb-4`}>
          These are your own company settings. To edit a client's profile, password or license, open
          Control center › Clients.
        </p>
      )}

      {loading && !company ? (
        <p className={HINT_CLS}>Loading brand settings…</p>
      ) : (
        <>
          <form onSubmit={handleSaveProfile} className="gap-0 max-w-[960px]">
            <section className={SECTION_CLS} aria-labelledby="setCompany">
              <div className={INTRO_CLS}>
                <h2 id="setCompany" className="text-[1.0625rem] mb-0 text-brand-text">
                  Company
                </h2>
              </div>
              <div className={`${PANEL_CLS} grid gap-4`}>
                <label>
                  Company name {nameLocked ? <span>Registered name · contact us to change it</span> : null}
                  <input
                    type="text"
                    name="company_name"
                    autoComplete="organization"
                    required
                    readOnly={nameLocked}
                    aria-readonly={nameLocked}
                    className={nameLocked ? "opacity-75 cursor-not-allowed" : undefined}
                    value={form.company_name}
                    onChange={updateField("company_name")}
                  />
                </label>
                <label>
                  What you do
                  <textarea
                    name="what_they_do"
                    rows={3}
                    required
                    value={form.what_they_do}
                    onChange={updateField("what_they_do")}
                  />
                </label>
                <label>
                  Website <span>Optional</span>
                  <input
                    type="url"
                    name="website"
                    placeholder="https://"
                    value={form.website}
                    onChange={updateField("website")}
                  />
                </label>
                <label>
                  Business type
                  <input
                    name="business_type"
                    dir="auto"
                    maxLength={80}
                    placeholder="e.g. Travel agency, accounting firm, chauffeur service"
                    value={form.business_type}
                    onChange={updateField("business_type")}
                  />
                </label>
                <label>
                  Marketing objective <span>Optional</span>
                  <input
                    name="objective"
                    dir="auto"
                    maxLength={200}
                    placeholder="e.g. More bookings on WhatsApp"
                    value={form.objective}
                    onChange={updateField("objective")}
                  />
                </label>
                <fieldset className="m-0 p-0 border-0 grid gap-1">
                  <legend className="text-[0.875rem] font-semibold mb-1">Languages you publish in</legend>
                  <div className="flex gap-4">
                    {[
                      ["en", "English"],
                      ["ar", "Arabic"],
                    ].map(([code, label]) => (
                      <label key={code} className="inline-flex items-center gap-2 m-0 font-normal">
                        <input
                          type="checkbox"
                          className="!w-auto !min-h-0"
                          checked={(form.languages || []).includes(code)}
                          onChange={(e) =>
                            setForm((f) => ({
                              ...f,
                              languages: e.target.checked
                                ? [...(f.languages || []), code]
                                : (f.languages || []).filter((x) => x !== code),
                            }))
                          }
                        />
                        {label}
                      </label>
                    ))}
                  </div>
                </fieldset>
                <label>
                  Blocked wording <span>Never used in any post or video</span>
                  <textarea
                    name="blocked_wording"
                    dir="auto"
                    rows={2}
                    placeholder="Comma separated, e.g. guaranteed, cheapest, best in Saudi"
                    value={form.blocked_wording}
                    onChange={updateField("blocked_wording")}
                  />
                </label>
              </div>
            </section>

            <section className={SECTION_CLS} aria-labelledby="setAudience">
              <div className={INTRO_CLS}>
                <h2 id="setAudience" className="text-[1.0625rem] mb-1 text-brand-text">
                  Audience and offer
                </h2>
                <p className="text-muted text-[0.8125rem] m-0">
                  Who the content is written for, and what it should lead them to.
                </p>
              </div>
              <div className={`${PANEL_CLS} grid gap-4`}>
                <label>
                  Who you serve
                  <textarea
                    name="audience"
                    rows={2}
                    required
                    value={form.audience}
                    onChange={updateField("audience")}
                  />
                </label>
                <label>
                  What you offer
                  <textarea
                    name="offer"
                    rows={2}
                    required
                    value={form.offer}
                    onChange={updateField("offer")}
                  />
                </label>
                <label>
                  A proof point <span>A result, a number, or a customer moment</span>
                  <textarea
                    name="proof"
                    rows={2}
                    required
                    value={form.proof}
                    onChange={updateField("proof")}
                  />
                </label>
              </div>
            </section>

            <section className={SECTION_CLS} aria-labelledby="setVoice">
              <div className={INTRO_CLS}>
                <h2 id="setVoice" className="text-[1.0625rem] mb-1 text-brand-text">
                  Voice and look
                </h2>
                <p className="text-muted text-[0.8125rem] m-0">
                  The tone of every caption and the colours used in images and video graphics.
                </p>
              </div>
              <div className={`${PANEL_CLS} grid gap-4`}>
                <label>
                  Voice
                  <input
                    type="text"
                    name="voice"
                    required
                    value={form.voice}
                    onChange={updateField("voice")}
                  />
                </label>
                <label>
                  Brand colours <span>Names or hex codes, separated by commas</span>
                  <input
                    type="text"
                    name="brand_colors"
                    required
                    value={form.brand_colors}
                    onChange={updateField("brand_colors")}
                  />
                </label>
                <div className={HINT_CLS}>
                  Current colours: <BrandSwatches text={form.brand_colors} inline />
                </div>
              </div>
            </section>

            <div className={FOOTER_CLS}>
              <p className={`${HINT_CLS} m-0`}>Signed in as {user?.email || company?.email}.</p>
              <button type="submit" className={BTN_PRIMARY} disabled={savingProfile}>
                {savingProfile ? "Saving…" : "Save profile"}
              </button>
            </div>
          </form>

          {(!isSuperAdmin || impersonating) && <BusinessLinesCard onMessage={setBanner} />}
          {(!isSuperAdmin || impersonating) && <OffersCard onMessage={setBanner} />}
          <p className={`${HINT_CLS} mt-2 mb-4`}>
            <a href="/terms">Terms</a> · <a href="/privacy">Privacy</a> · <a href="/help">Help</a> ·{" "}
            <a href="/support">Support</a> (English and Arabic)
          </p>

          {!isSuperAdmin || impersonating ? (
            <div className="max-w-[960px] mt-8">
              {!isSuperAdmin && <PlanLicenseCard onMessage={setBanner} />}
            </div>
          ) : null}

          <form onSubmit={handleChangePassword} className="gap-0 max-w-[960px] mt-8">
            <section className={SECTION_CLS} aria-labelledby="setSecurity">
              <div className={INTRO_CLS}>
                <h2 id="setSecurity" className="text-[1.0625rem] mb-1 text-brand-text">
                  Password &amp; security
                </h2>
                <p className="text-muted text-[0.8125rem] m-0">
                  Change the password for {company?.email}.
                </p>
              </div>
              <div className={`${PANEL_CLS} grid gap-4`}>
                <label>
                  Current password
                  <input
                    type="password"
                    name="current_password"
                    autoComplete="current-password"
                    required
                    value={pwForm.current_password}
                    onChange={(e) =>
                      setPwForm((prev) => ({ ...prev, current_password: e.target.value }))
                    }
                  />
                </label>
                <label>
                  New password <span>At least 8 characters</span>
                  <input
                    type="password"
                    name="new_password"
                    minLength={8}
                    autoComplete="new-password"
                    required
                    value={pwForm.new_password}
                    onChange={(e) =>
                      setPwForm((prev) => ({ ...prev, new_password: e.target.value }))
                    }
                  />
                </label>
                <label>
                  Confirm new password
                  <input
                    type="password"
                    name="confirm_password"
                    minLength={8}
                    autoComplete="new-password"
                    required
                    value={pwForm.confirm_password}
                    onChange={(e) =>
                      setPwForm((prev) => ({ ...prev, confirm_password: e.target.value }))
                    }
                  />
                </label>
              </div>
            </section>
            <div className={FOOTER_CLS}>
              <p className={`${HINT_CLS} m-0`}>Takes effect immediately.</p>
              <button type="submit" className={BTN_PRIMARY} disabled={savingPw}>
                {savingPw ? "Changing…" : "Change password"}
              </button>
            </div>
          </form>

          {/* Per-tenant Brand Kit */}
          {!brandKit.has_logo && !dismissKitPrompt && (
            <div className="mt-4 rounded-xl border border-amber-300 bg-amber-50/85 px-4 py-3 text-sm text-amber-950 flex flex-wrap items-center justify-between gap-2">
              <span>
                <strong>Complete your Brand Kit:</strong> Upload your company logo and default CTA so every video and post uses your own brand.
              </span>
              <button
                type="button"
                className="text-xs font-semibold underline"
                onClick={() => {
                  setDismissKitPrompt(true);
                  try {
                    window.localStorage.setItem("postroom_dismiss_brand_prompt", "1");
                  } catch {
                    // ignore
                  }
                }}
              >
                Dismiss
              </button>
            </div>
          )}

          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (savingKit) return;
              setSavingKit(true);
              setBanner(null);
              try {
                const editingOther = isSuperAdmin && selectedCompanyId && Number(selectedCompanyId) !== Number(company?.id);
                const brandUrl = editingOther ? `/api/admin/companies/${selectedCompanyId}/brand` : "/api/brand";
                const { resp, data, ok } = await apiPut(brandUrl, {
                  display_name: brandKit.display_name,
                  primary_colour: (form.brand_colors || "").split(",")[0]?.trim() || brandKit.primary_colour,
                  secondary_colour: (form.brand_colors || "").split(",")[1]?.trim() || brandKit.secondary_colour,
                  website: form.website || brandKit.website,
                  email: brandKit.email,
                  phone: brandKit.phone,
                  cta_text: brandKit.cta_text,
                });
                if (!ok) {
                  setBanner({ message: apiError(resp, data, "Could not save Brand Kit."), kind: "error" });
                  return;
                }
                if (data.brand_kit) setBrandKit(data.brand_kit);
                setBanner({ message: data.message || "Brand kit saved.", kind: "ok" });
              } finally {
                setSavingKit(false);
              }
            }}
            className={`${PANEL_CLS} mt-5`}
          >
            <section className={SECTION_CLS}>
              <div className={INTRO_CLS}>
                <h2 className="m-0 text-base font-bold text-ink">Brand Kit &amp; Logo</h2>
                <p className={`${HINT_CLS} m-0 mt-1`}>
                  Only your company&apos;s logo, colours, and CTA are used on your videos and captions.
                </p>
              </div>
              <div className="grid gap-4">
                <div className="grid gap-2">
                  <label className="text-xs font-semibold text-ink">
                    Company Logo (PNG, SVG, JPG, WEBP — max 5 MB)
                    <FileInput
                      accept=".png,.svg,.jpg,.jpeg,.webp,image/png,image/svg+xml,image/jpeg,image/webp"
                      disabled={uploadingLogo}
                      onChange={async (e) => {
                        const file = e.target.files?.[0];
                        if (!file) return;
                        setUploadingLogo(true);
                        setBanner(null);
                        try {
                          const fd = new FormData();
                          fd.append("logo", file);
                          const editingOther = isSuperAdmin && selectedCompanyId && Number(selectedCompanyId) !== Number(company?.id);
                          const logoUploadUrl = editingOther ? `/api/admin/companies/${selectedCompanyId}/logo` : "/api/brand/logo";
                          const resp = await fetch(logoUploadUrl, {
                            method: "POST",
                            credentials: "same-origin",
                            body: fd,
                          });
                          const data = await resp.json().catch(() => ({}));
                          if (!resp.ok || data.ok === false) {
                            setBanner({ message: apiError(resp, data, "Logo upload failed."), kind: "error" });
                            return;
                          }
                          if (data.brand_kit) setBrandKit(data.brand_kit);
                          setBanner({ message: "Brand logo uploaded (light & dark variants generated).", kind: "ok" });
                        } finally {
                          setUploadingLogo(false);
                        }
                      }}
                    />
                  </label>
                  {brandKit.has_logo && (
                    <div className="grid grid-cols-2 gap-3 max-[600px]:grid-cols-1">
                      <div className="rounded-xl border border-line bg-white p-3 flex flex-col items-center gap-1.5">
                        <span className="text-[11px] font-semibold text-slate-600">Preview on Light</span>
                        <img
                          src={brandKit.logo_dark_url || brandKit.logo_url}
                          alt="Logo on light background"
                          className="h-12 w-auto max-w-[180px] object-contain"
                        />
                      </div>
                      <div className="rounded-xl border border-line bg-[#111827] p-3 flex flex-col items-center gap-1.5">
                        <span className="text-[11px] font-semibold text-slate-300">Preview on Dark</span>
                        <img
                          src={brandKit.logo_light_url || brandKit.logo_url}
                          alt="Logo on dark background"
                          className="h-12 w-auto max-w-[180px] object-contain"
                        />
                      </div>
                    </div>
                  )}
                </div>

                <div className="grid grid-cols-2 gap-3 max-[600px]:grid-cols-1">
                  <label>
                    Brand Display Name
                    <input
                      value={brandKit.display_name}
                      onChange={(e) => setBrandKit((p) => ({ ...p, display_name: e.target.value }))}
                    />
                  </label>
                  <label>
                    Default CTA
                    <input
                      placeholder="e.g. Book a demo at yoursite.com"
                      value={brandKit.cta_text}
                      onChange={(e) => setBrandKit((p) => ({ ...p, cta_text: e.target.value }))}
                    />
                  </label>
                  <p className={`${HINT_CLS} col-span-full m-0`}>
                    Colours and website are entered once, in your profile above, and used everywhere (logo, end
                    cards, captions). Current: {form.brand_colors || "no colours yet"}
                    {form.website ? ` · ${form.website}` : ""}.
                  </p>
                  <label>
                    Contact Email / Phone
                    <input
                      value={brandKit.email}
                      onChange={(e) => setBrandKit((p) => ({ ...p, email: e.target.value }))}
                    />
                  </label>
                </div>
              </div>
            </section>
            <div className={FOOTER_CLS}>
              <p className={`${HINT_CLS} m-0`}>Used for video watermarks, end cards, and social captions.</p>
              <button type="submit" className={BTN_PRIMARY} disabled={savingKit}>
                {savingKit ? "Saving…" : "Save Brand Kit"}
              </button>
            </div>
          </form>
        </>
      )}
    </>
  );
}

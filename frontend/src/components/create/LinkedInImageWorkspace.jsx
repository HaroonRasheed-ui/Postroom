import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiGet, apiPost } from "../../api/client";
import {
  BTN_GHOST,
  BTN_PRIMARY,
  CARD_CLS,
  HINT_CLS,
  SPINNER_CLS,
} from "../../ui/classes";
import FlashBanner from "../FlashBanner";
import { useAuth } from "../../context/AuthContext";
import { UiIcon } from "../Icons";
import { accountMismatch } from "../../ui/accountMatch";
import ScheduleBox, { LiveLinks } from "./ScheduleBox";
import ImageTextEditor from "./ImageTextEditor";
import ChannelVersions from "./ChannelVersions";

const STEP_RAIL_CARD =
  "relative ml-11 mb-3.5 max-[720px]:ml-0 bg-surface border border-line rounded-[14px] pt-4 px-5 pb-5 max-[720px]:p-4 shadow-card transition-[border-color,box-shadow] duration-150 focus-within:border-brand-line focus-within:shadow-[0_0_0_3px_var(--brand-soft),var(--shadow-card)] before:content-[''] before:absolute before:-left-[1.875rem] before:top-11 before:-bottom-3.5 before:w-0.5 before:bg-[linear-gradient(180deg,var(--brand-line),var(--accent-line))] last:before:hidden max-[720px]:before:hidden";

const STEP_NUM_CLS =
  "absolute -left-11 top-4 max-[720px]:static inline-grid place-items-center w-[1.875rem] h-[1.875rem] rounded-full gold-fill border font-sans text-[0.8125rem] font-bold shrink-0 tabular-nums";

const CARD_HEAD_CLS =
  "py-4 px-[1.125rem] flex gap-3 items-center border-b border-brand-line bg-[linear-gradient(180deg,var(--brand-soft),var(--surface))]";

const AVATAR_CLS =
  "w-10 h-10 rounded-full grid place-items-center shrink-0 bg-brand text-brand-ink font-display font-semibold shadow-[0_0_0_2px_var(--surface),0_0_0_4px_var(--accent)]";

/** D-07: what is being approved: the facts this version keeps and where it will go. */
function ReviewFacts({ draft, missing, notNeeded, setNotNeeded, destination }) {
  const facts = (draft?.facts || []).map((f) => (typeof f === "string" ? { fact: f, kept: true } : f));
  const lost = new Set((missing || []).map((m) => m.toLowerCase()));
  return (
    <div className="mb-3 p-3 rounded-[10px] border border-line bg-sunken/40 text-[0.8125rem] grid gap-1.5">
      <p className="m-0">
        <strong>Goes to:</strong> {destination}
      </p>
      {facts.length > 0 && (
        <>
          <p className="m-0 font-semibold">Facts in this version</p>
          <ul className="m-0 pl-0 list-none grid gap-1">
            {facts.map((f) => {
              const isLost = lost.has(String(f.fact).toLowerCase()) || (!lost.size && f.kept === false && !f.not_needed);
              const skip = notNeeded.includes(f.fact) || f.not_needed;
              return (
                <li key={f.fact} className={skip ? "text-muted" : isLost ? "text-danger" : "text-accent-text"} dir="auto">
                  {skip ? "–" : isLost ? "!" : "✓"} {f.fact}
                  {isLost && !f.not_needed && (
                    <label className="inline-flex items-center gap-1 ml-2 m-0 font-normal text-muted">
                      <input type="checkbox" className="!w-auto !min-h-0" checked={notNeeded.includes(f.fact)}
                        onChange={(e) =>
                          setNotNeeded(e.target.checked ? [...notNeeded, f.fact] : notNeeded.filter((x) => x !== f.fact))
                        } />
                      Not needed here
                    </label>
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );
}

export default function LinkedInImageWorkspace({
  company,
  initialDraft,
  initialHasImage,
  linkedin,
  linkedinReady,
  openaiModels,
  linkedinFormats,
  initialFlash,
  platformKey = "linkedin",
  initialBrief = "",
  initialLanguage = "",
  platformName = "LinkedIn",
  publishKey = "linkedin_personal",
}) {
  const isLinkedIn = platformKey === "linkedin";
  const { impersonating } = useAuth();
  const [sendingApproval, setSendingApproval] = useState(false);

  async function handleSendForApproval() {
    if (!draft || sendingApproval) return;
    setSendingApproval(true);
    setBanner(null);
    try {
      const { resp, data, ok } = await apiPost("/api/approvals/request", {
        item_type: "draft",
        item_id: draft.id,
        platforms: [publishKey],
        caption: draft.caption || captionText,
      });
      setBanner({ message: ok ? data.message : apiError(resp, data, "Could not send for approval."), kind: ok ? "ok" : "error" });
    } finally {
      setSendingApproval(false);
    }
  }
  // Non-LinkedIn platforms: connection state comes from the Accounts cards.
  const [account, setAccount] = useState(null);
  useEffect(() => {
    if (isLinkedIn) return undefined;
    let alive = true;
    apiGet("/api/accounts", { cache: "no-store" })
      .then(({ data, ok }) => {
        if (!alive || !ok) return;
        const card = (data.cards || []).find((c) => c.platform === publishKey);
        setAccount(card && card.status === "connected" ? card : card ? { ...card, missing: true } : null);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [isLinkedIn, publishKey]);
  const connected = isLinkedIn ? Boolean(linkedin) : Boolean(account && !account.missing);
  const postingAs = isLinkedIn
    ? linkedin?.display_name || "LinkedIn"
    : account?.account_name || platformName;
  const [draft, setDraft] = useState(initialDraft || null);
  const [hasImage, setHasImage] = useState(Boolean(initialHasImage));
  const [captionText, setCaptionText] = useState(initialDraft?.caption || "");
  const [imageTick, setImageTick] = useState(0);

  // A reopened draft keeps its brief, language and format, so earlier work can be refined or repeated.
  const [brief, setBrief] = useState(initialBrief || initialDraft?.brief || "");
  const [contentLanguage, setContentLanguage] = useState(initialLanguage || initialDraft?.content_language || "en");
  const [imageFormat, setImageFormat] = useState(
    initialDraft?.image_format || linkedinFormats?.[0]?.key || "square"
  );
  const [banner, setBanner] = useState(initialFlash || null);

  const [generating, setGenerating] = useState(false);
  const [approving, setApproving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [revising, setRevising] = useState(false);
  const [regenerating, setRegenerating] = useState(false);

  useEffect(() => {
    setDraft(initialDraft || null);
    setHasImage(Boolean(initialHasImage));
    setCaptionText(initialDraft?.caption || "");
  }, [initialDraft, initialHasImage]);

  useEffect(() => {
    if (initialFlash && initialFlash.message) {
      setBanner(initialFlash);
    }
  }, [initialFlash]);

  const anyBusy = generating || approving || publishing || revising || regenerating;

  const [priceConflict, setPriceConflict] = useState(null);
  const [alsoFor, setAlsoFor] = useState([]);

  async function handleGenerate(e, priceChoice = "") {
    e?.preventDefault?.();
    if (anyBusy) return;
    setBanner(null);
    setPriceConflict(null);
    setGenerating(true);
    try {
      const { resp, data, ok } = await apiPost("/api/studio/generate", {
        provider: "openai",
        model_openai: openaiModels?.[0] || "",
        visual_style: "auto",
        brief,
        content_language: contentLanguage,
        image_format: imageFormat,
        platform: platformKey,
        price_choice: priceChoice,
      });
      if (data?.code === "price_conflict") {
        setPriceConflict(data);
        return;
      }
      if (!ok) {
        setBanner({
          message: apiError(resp, data, "Could not generate the post."),
          kind: "error",
        });
        return;
      }
      setDraft(data.draft || null);
      setHasImage(Boolean(data.has_image));
      setCaptionText(data.draft?.caption || "");
      setImageTick((t) => t + 1);
      setBanner({ message: data.message, kind: "ok" });
      // D-03: the same brief, written for the other channels chosen, shown side by side below.
      const done = [];
      for (const ch of alsoFor.filter((c) => c !== platformKey)) {
        const label = OTHER_CHANNELS.find((c) => c.key === ch)?.label || ch;
        setBanner({ message: `${data.message} Making the ${label} version…`, kind: "ok" });
        const r = await apiPost("/api/studio/generate", {
          provider: "openai",
          model_openai: openaiModels?.[0] || "",
          visual_style: "auto",
          brief,
          content_language: contentLanguage,
          image_format: imageFormat,
          platform: ch,
          price_choice: priceChoice || "brief",
        });
        done.push(`${label}: ${r.ok ? "ready" : apiError(r.resp, r.data, "failed")}`);
      }
      if (done.length) {
        setImageTick((t) => t + 1);
        setBanner({ message: `Versions from this brief: ${done.join(" · ")}. Compare them below.`, kind: "ok" });
      }
    } catch {
      setBanner({
        message: "Can't reach the server. Check your connection and try again.",
        kind: "error",
      });
    } finally {
      setGenerating(false);
    }
  }

  const [accountWarning, setAccountWarning] = useState("");
  const [accountConfirmed, setAccountConfirmed] = useState(false);
  const [missingFacts, setMissingFacts] = useState([]);
  const [notNeeded, setNotNeeded] = useState([]);
  const [comment, setComment] = useState("");

  async function handleApprove(e, confirmAccount = false) {
    e?.preventDefault?.();
    if (anyBusy || !draft) return;
    setBanner(null);
    setApproving(true);
    const confirmed = confirmAccount || accountConfirmed;
    if (confirmAccount) setAccountConfirmed(true);
    try {
      const { resp, data, ok } = await apiPost("/api/studio/approve", {
        draft_id: draft.id,
        caption: captionText,
        confirm_account: confirmed,
        not_needed: notNeeded,
      });
      if (data?.code === "account_mismatch") {
        setAccountWarning(data.message);
        return;
      }
      setAccountWarning("");
      if (data?.code === "missing_facts") {
        setMissingFacts(data.missing || []);
        setBanner({ message: data.message, kind: "error" });
        return;
      }
      setMissingFacts([]);
      if (!ok) {
        setBanner({ message: apiError(resp, data, "Could not approve caption."), kind: "error" });
        return;
      }
      setDraft(data.draft || draft);
      setHasImage(Boolean(data.has_image));
      setCaptionText(data.draft?.caption || captionText);
      setBanner({ message: data.message, kind: "ok" });
    } catch {
      setBanner({ message: "Can't reach the server. Try again.", kind: "error" });
    } finally {
      setApproving(false);
    }
  }

  async function handlePublish(e) {
    e.preventDefault();
    if (anyBusy || !draft) return;
    setBanner(null);
    setPublishing(true);
    try {
      if (!isLinkedIn) {
        const { resp, data, ok } = await apiPost("/api/social/publish", {
          platforms: [publishKey],
          draft_id: draft.id,
          caption: draft.caption || captionText,
        });
        const res = (data.results || [])[0] || {};
        if (!ok || !res.ok) {
          setBanner({
            message: res.message || apiError(resp, data, `Could not publish to ${platformName}.`),
            kind: "error",
          });
          return;
        }
        const extra = (res.warnings || []).length ? ` ${res.warnings.join(" ")}` : "";
        setBanner({ message: `Posted to ${platformName}.${extra}`, kind: "ok" });
        return;
      }
      const { resp, data, ok } = await apiPost("/api/studio/publish", {
        draft_id: draft.id,
      });
      if (data.draft) {
        setDraft(data.draft);
      }
      if (!ok) {
        setBanner({ message: apiError(resp, data, "Could not publish post."), kind: "error" });
        return;
      }
      setHasImage(Boolean(data.has_image));
      setBanner({ message: data.message || "Posted to your LinkedIn profile.", kind: "ok" });
    } catch {
      setBanner({
        message: `Can't reach the server. Check ${platformName} before trying again.`,
        kind: "error",
      });
    } finally {
      setPublishing(false);
    }
  }

  async function handleRevise(e) {
    e.preventDefault();
    if (anyBusy || !draft) return;
    setBanner(null);
    setRevising(true);
    try {
      const { resp, data, ok } = await apiPost("/api/studio/revise", {
        draft_id: draft.id,
      });
      if (!ok) {
        setBanner({ message: apiError(resp, data, "Could not reopen caption."), kind: "error" });
        return;
      }
      setDraft(data.draft || draft);
      setCaptionText(data.draft?.caption || captionText);
      setBanner({ message: data.message, kind: "ok" });
    } catch {
      setBanner({ message: "Can't reach the server. Try again.", kind: "error" });
    } finally {
      setRevising(false);
    }
  }

  async function handleRegenerateImage(e) {
    e.preventDefault();
    if (anyBusy || !draft) return;
    setBanner(null);
    setRegenerating(true);
    try {
      const { resp, data, ok } = await apiPost("/api/studio/regenerate-image", {
        draft_id: draft.id,
        image_format: draft.image_format || "square",
        visual_style: draft.visual_style || "auto",
        image_prompt: draft.image_prompt || "",
      });
      if (!ok) {
        setBanner({
          message: apiError(resp, data, "Could not regenerate the image."),
          kind: "error",
        });
        return;
      }
      setDraft(data.draft || draft);
      setHasImage(Boolean(data.has_image));
      setImageTick((t) => t + 1);
      setBanner({ message: data.message, kind: "ok" });
    } catch {
      setBanner({ message: "Can't reach the server. Try again.", kind: "error" });
    } finally {
      setRegenerating(false);
    }
  }

  const authorName = isLinkedIn
    ? linkedin && linkedin.display_name
      ? linkedin.display_name
      : company?.company_name || "Company"
    : account?.account_name || company?.company_name || "Company";
  const imageSrc = draft ? `/media/${draft.id}${imageTick ? `?t=${imageTick}` : ""}` : "";

  return (
    <section
      id="linkedinWorkspace"
      className="grid grid-cols-[minmax(0,1fr)_minmax(340px,440px)] max-[1100px]:grid-cols-1 gap-x-8 gap-y-6 items-start"
      aria-label={`${platformName} image post`}
    >
      <section>
        <div className="mb-4">
          <h2 className="mb-0.5 text-[1.5rem] text-brand-text">{platformName} image post</h2>
        </div>
        <FlashBanner flash={banner} />

        <form onSubmit={handleGenerate} className="gap-0">
          <div className={STEP_RAIL_CARD}>
            <p className="flex items-center gap-2.5 m-0 mb-4 pt-0.5 font-display font-semibold text-[1.0625rem] text-brand-text">
              <span className={STEP_NUM_CLS}>1</span>Describe the post
            </p>
            <label>
              Post idea <span>Optional. Leave blank to write from your company profile.</span>
              <textarea dir="auto"
                name="brief"
                rows={4}
                placeholder="e.g. Our Q4 ZATCA e-invoicing readiness review for Riyadh CFOs"
                value={brief}
                onChange={(e) => setBrief(e.target.value)}
              />
            </label>
          </div>

          <div className={STEP_RAIL_CARD}>
            <p className="flex items-center gap-2.5 m-0 mb-4 pt-0.5 font-display font-semibold text-[1.0625rem] text-brand-text">
              <span className={STEP_NUM_CLS}>2</span>Language and format
            </p>
            <div className="grid grid-cols-2 max-[720px]:grid-cols-1 gap-x-4 gap-y-3.5">
              <label>
                Language
                <select
                  name="content_language"
                  value={contentLanguage}
                  onChange={(e) => setContentLanguage(e.target.value)}
                >
                  <option value="en">English</option>
                  <option value="ar">Arabic</option>
                  <option value="both">English and Arabic</option>
                </select>
              </label>
              <label>
                Image format
                <select
                  name="image_format"
                  value={imageFormat}
                  onChange={(e) => setImageFormat(e.target.value)}
                >
                  {(linkedinFormats || []).map((fmt) => (
                    <option key={fmt.key} value={fmt.key}>
                      {fmt.label}
                    </option>
                  ))}
                </select>
              </label>
              <fieldset className="col-span-full m-0 p-0 border-0">
                <legend className="text-[0.875rem] font-semibold mb-1">Also make versions for</legend>
                <div className="flex flex-wrap gap-4">
                  {OTHER_CHANNELS.filter((c) => c.key !== platformKey).map((c) => (
                    <label key={c.key} className="inline-flex items-center gap-2 m-0 font-normal">
                      <input type="checkbox" className="!w-auto !min-h-0" checked={alsoFor.includes(c.key)}
                        onChange={(e) =>
                          setAlsoFor(e.target.checked ? [...alsoFor, c.key] : alsoFor.filter((x) => x !== c.key))
                        } />
                      {c.label}
                    </label>
                  ))}
                </div>
                <p className={`${HINT_CLS} m-0 mt-1`}>One brief, a version for each channel with the same facts.</p>
              </fieldset>
              <label className="col-span-full" hidden={!isLinkedIn}>
                Publish to
                <select name="linkedin_destination" defaultValue="personal">
                  <option value="personal">
                    Personal profile
                    {linkedin && linkedin.display_name ? ` (${linkedin.display_name})` : ""}
                  </option>
                  <option value="company" disabled>
                    Company page (needs organization access)
                  </option>
                </select>
              </label>
            </div>
          </div>

          <div
            className={`${STEP_RAIL_CARD} border-accent-line border-t-4 border-t-accent shadow-pop`}
          >
            <p className="flex items-center gap-2.5 m-0 mb-4 pt-0.5 font-display font-semibold text-[1.0625rem] text-brand-text">
              <span className={STEP_NUM_CLS}>3</span>Generate and review
            </p>
            <p className={`${HINT_CLS} -mt-2.5 mb-4`}>
              Taslim writes the caption and designs the image. You can edit the caption and
              approve it before anything is published.
            </p>
            {priceConflict && (
              <div className="mb-3 p-3 rounded-[10px] border border-warn bg-warn-soft grid gap-2" role="alert">
                <p className="m-0 font-semibold text-warn">Two different prices</p>
                <p className="m-0 text-[0.875rem]" dir="auto">{priceConflict.message}</p>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className={BTN_PRIMARY} onClick={() => handleGenerate(null, "saved")}>
                    Use the saved price ({priceConflict.conflicts?.[0]?.saved_price})
                  </button>
                  <button type="button" className={BTN_GHOST} onClick={() => handleGenerate(null, "brief")}>
                    Use the brief&apos;s price ({priceConflict.conflicts?.[0]?.brief_price})
                  </button>
                </div>
                <p className={`${HINT_CLS} m-0`}>
                  To change a saved price, edit it in Settings › Services, offers and approved facts.
                </p>
              </div>
            )}
            <button
              type="submit"
              className={`${BTN_PRIMARY} w-full min-h-12 text-[1.0625rem]`}
              id="generatePostBtn"
              disabled={anyBusy}
              aria-busy={generating ? "true" : undefined}
            >
              {generating ? (
                <>
                  <span className={SPINNER_CLS} aria-hidden="true" />
                  Generating…
                </>
              ) : (
                "Generate post"
              )}
            </button>
            <p
              className={`${HINT_CLS} text-center mt-3 mb-0`}
              role="status"
              hidden={!generating}
            >
              Writing the caption and designing the image. This usually takes under a minute, so
              keep this page open.
            </p>
            <p className={`${HINT_CLS} mt-3 mb-0`}>
              {!isLinkedIn ? (
                connected ? (
                  <>
                    Posting as <strong>{postingAs}</strong> on {platformName}.
                    {accountMismatch(postingAs, company?.company_name) && (
                      <span className="block mt-1 text-warn">
                        This account does not look like {company?.company_name}. Check it is the right account
                        before you publish.
                      </span>
                    )}
                  </>
                ) : (
                  <>
                    {platformName} isn't connected. <Link to="/accounts">Connect it</Link> to publish
                    directly, or generate and download.
                  </>
                )
              ) : linkedin ? (
                <>
                  Posting as <strong>{linkedin.display_name || "LinkedIn"}</strong>.
                </>
              ) : linkedinReady ? (
                <>
                  LinkedIn isn't connected. <a href="/auth/linkedin">Connect LinkedIn</a> to publish
                  directly, or generate and download.
                </>
              ) : (
                "LinkedIn sign-in isn't configured yet. You can still generate and download images."
              )}
            </p>
          </div>
        </form>
      </section>

      <section
        className="sticky top-6 max-[1100px]:static min-[1101px]:max-h-[calc(100vh-3rem)] min-[1101px]:overflow-y-auto min-[1101px]:overscroll-contain min-[1101px]:rounded-[14px] [scrollbar-width:thin]"
        aria-label={`${platformName} post preview`}
      >
        {!draft ? (
          <article className={CARD_CLS}>
            <header className={CARD_HEAD_CLS}>
              <span className={AVATAR_CLS} aria-hidden="true">
                {(company?.company_name || "P").slice(0, 1)}
              </span>
              <div className="min-w-0">
                <strong className="block text-[0.9375rem]">{company?.company_name}</strong>
                <span className="block text-muted text-[0.8125rem]">
                  {platformName} image post preview
                </span>
              </div>
            </header>
            <div className="w-full aspect-square bg-sunken grid place-items-center content-center gap-3 text-muted p-8 text-center text-[0.9375rem]">
              <UiIcon name="image" size={28} />
              <span>Your post preview appears here after you choose Generate post.</span>
            </div>
          </article>
        ) : (
          <article className={CARD_CLS}>
            <header className={CARD_HEAD_CLS}>
              <span className={AVATAR_CLS} aria-hidden="true">
                {authorName.slice(0, 1)}
              </span>
              <div className="min-w-0">
                <strong className="block text-[0.9375rem]">{authorName}</strong>
                <span className="block text-muted text-[0.8125rem]">{platformName} image post</span>
              </div>
            </header>

            {hasImage ? (
              <img
                src={imageSrc}
                alt={draft.alt_text || `Generated ${platformName} post image`}
                className="w-full aspect-square object-cover block bg-sunken"
              />
            ) : (
              <div className="w-full aspect-square bg-sunken grid place-items-center content-center gap-3 text-muted p-8 text-center text-[0.9375rem]">
                {draft.image_status === "DELETED"
                  ? "This temporary image expired and was deleted."
                  : "The image isn't ready yet."}
              </div>
            )}

            {draft.linkedin_post_id ? (
              <div className="py-4 px-[1.125rem]">
                <p className="m-0 mb-1 font-semibold text-accent-text text-[0.8125rem]">
                  Published to LinkedIn
                </p>
                <p className="mt-1.5 mb-3 whitespace-pre-wrap" dir="auto" data-no-translate>{draft.caption}</p>
              </div>
            ) : !(draft.approval_valid ?? draft.approved) ? (
              <form onSubmit={handleApprove} className="py-4 px-[1.125rem]">
                <details className="mb-3 text-[0.8125rem]">
                  <summary className="cursor-pointer font-semibold">Request changes instead</summary>
                  <div className="grid gap-2 mt-2">
                    <textarea dir="auto" rows={2} maxLength={500} placeholder="What should change?" value={comment}
                      onChange={(e) => setComment(e.target.value)} />
                    <button type="button" className={`${BTN_GHOST} justify-self-start`} disabled={anyBusy || !comment.trim()}
                      onClick={async () => {
                        const { resp, data, ok } = await apiPost("/api/studio/request-changes", { draft_id: draft.id, comment });
                        if (ok) {
                          setDraft(data.draft || draft);
                          setComment("");
                        }
                        setBanner({ message: ok ? data.message : apiError(resp, data, "Could not send the request."), kind: ok ? "ok" : "error" });
                      }}>
                      Request changes
                    </button>
                  </div>
                </details>
                <label className="mt-1">
                  Caption
                  <textarea dir="auto"
                    name="caption"
                    rows={6}
                    maxLength={3000}
                    required
                    value={captionText}
                    onChange={(e) => setCaptionText(e.target.value)}
                  />
                </label>
                <ReviewFacts
                  draft={draft}
                  missing={missingFacts}
                  notNeeded={notNeeded}
                  setNotNeeded={setNotNeeded}
                  destination={`${platformName}${postingAs ? ` · ${postingAs}` : ""}`}
                />
                {accountWarning && (
                  <div className="mb-2 p-2.5 rounded-[10px] border border-danger bg-danger-soft text-[0.8125rem] grid gap-1.5" role="alert">
                    <span className="text-danger">{accountWarning}</span>
                    <span className="flex gap-2 flex-wrap">
                      <Link to="/accounts">Connect the right account</Link>
                      <button type="button" className="underline" onClick={() => handleApprove(null, true)}>
                        This account is correct, approve
                      </button>
                    </span>
                  </div>
                )}
                <div className="flex flex-wrap gap-2 items-center">
                  <button
                    type="submit"
                    className={BTN_PRIMARY}
                    disabled={anyBusy}
                    aria-busy={approving ? "true" : undefined}
                  >
                    {approving ? (
                      <>
                        <span className={SPINNER_CLS} aria-hidden="true" />
                        Saving…
                      </>
                    ) : (
                      "Approve caption"
                    )}
                  </button>
                  {missingFacts.length > 0 && notNeeded.length > 0 && (
                    <span className="text-[0.8125rem] text-muted">Approve again to apply your choices.</span>
                  )}
                  {hasImage && (
                    <a href={`/media/${draft.id}?download=1`} className={BTN_GHOST}>
                      Download image
                    </a>
                  )}
                </div>
              </form>
            ) : (
              <div className="py-4 px-[1.125rem]">
                <p className="m-0 mb-1 font-semibold text-accent-text text-[0.8125rem]">
                  Approved
                </p>
                <p className="mt-1.5 mb-3 whitespace-pre-wrap" dir="auto" data-no-translate>{draft.caption}</p>
                <div className="flex flex-wrap gap-2 items-center">
                  {impersonating && (
                    <button type="button" className={BTN_PRIMARY} disabled={sendingApproval || !hasImage} onClick={handleSendForApproval}>
                      {sendingApproval ? "Sending…" : "Send to client for approval"}
                    </button>
                  )}
                  <form onSubmit={handlePublish} className="inline-flex" hidden={impersonating}>
                    <button
                      type="submit"
                      className={BTN_PRIMARY}
                      disabled={anyBusy || !connected || !hasImage}
                      aria-busy={publishing ? "true" : undefined}
                    >
                      {publishing ? (
                        <>
                          <span className={SPINNER_CLS} aria-hidden="true" />
                          Publishing…
                        </>
                      ) : (
                        `Publish to ${platformName}`
                      )}
                    </button>
                  </form>
                  <form onSubmit={handleRevise} className="inline-flex">
                    <button
                      type="submit"
                      className={BTN_GHOST}
                      disabled={anyBusy}
                      aria-busy={revising ? "true" : undefined}
                    >
                      {revising ? (
                        <>
                          <span className={SPINNER_CLS} aria-hidden="true" />
                          Opening…
                        </>
                      ) : (
                        "Edit caption"
                      )}
                    </button>
                  </form>
                  {hasImage && (
                    <a href={`/media/${draft.id}?download=1`} className={BTN_GHOST}>
                      Download image
                    </a>
                  )}
                </div>
                {!connected && (
                  <p className={`${HINT_CLS} mt-2.5`}>
                    <Link to="/accounts">Connect {platformName}</Link> to publish, or download the image.
                  </p>
                )}
                {!impersonating && hasImage && (
                  <ScheduleBox
                    kind="image"
                    draftId={draft.id}
                    platforms={[publishKey]}
                    disabled={anyBusy || !connected}
                    onDone={(msg, ok) => setBanner({ message: msg, kind: ok ? "ok" : "error" })}
                  />
                )}
                <LiveLinks published={draft.published} />
                <p className={`${HINT_CLS} mt-2 mb-0`}>
                  Version {draft.version || 1}. Editing the caption or picture creates a new version that needs approval
                  again.
                </p>
              </div>
            )}

            {hasImage && !draft.linkedin_post_id && !Object.keys(draft.published || {}).length && (
              <div className="py-4 px-[1.125rem] border-t border-line">
                <ImageTextEditor
                  draft={draft}
                  disabled={anyBusy}
                  onSaved={(fresh, message, ok) => {
                    if (fresh) {
                      setDraft(fresh);
                      setCaptionText(fresh.caption || captionText);
                      setImageTick((t) => t + 1);
                    }
                    setBanner({ message, kind: ok ? "ok" : "error" });
                  }}
                />
              </div>
            )}

            {!draft.linkedin_post_id && (
              <form
                onSubmit={handleRegenerateImage}
                className="py-4 px-[1.125rem] border-t border-line"
              >
                <div className="flex flex-wrap gap-2 items-center">
                  <button
                    type="submit"
                    className={BTN_GHOST}
                    disabled={anyBusy}
                    aria-busy={regenerating ? "true" : undefined}
                  >
                    {regenerating ? (
                      <>
                        <span className={SPINNER_CLS} aria-hidden="true" />
                        Regenerating image…
                      </>
                    ) : (
                      "Regenerate image"
                    )}
                  </button>
                </div>
              </form>
            )}

            {(draft.brief || brief).trim() && (
              <div className="py-3 px-[1.125rem] border-t border-line">
                <p className={`${HINT_CLS} m-0 mb-2`}>
                  Same brief and facts for another channel (each version is written for that channel):
                </p>
                <div className="flex flex-wrap gap-2">
                  {OTHER_CHANNELS.filter((c) => c.key !== platformKey).map((c) => (
                    <Link
                      key={c.key}
                      to={`/create?platform=${c.key}&lang=${contentLanguage}&brief=${encodeURIComponent(draft.brief || brief)}`}
                      className={`${BTN_GHOST} py-1 px-3 text-xs no-underline`}
                    >
                      {c.label} version
                    </Link>
                  ))}
                </div>
              </div>
            )}
          </article>
        )}
        {draft && <ChannelVersions draftId={draft.id} tick={imageTick} />}
      </section>
    </section>
  );
}

const OTHER_CHANNELS = [
  { key: "linkedin", label: "LinkedIn" },
  { key: "facebook_page", label: "Facebook" },
  { key: "instagram_reels", label: "Instagram" },
  { key: "twitter_x", label: "X" },
];

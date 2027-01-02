import ScheduleBox from "./ScheduleBox";
import StoryboardPanel from "./StoryboardPanel";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { apiError, apiGet, apiPost } from "../../api/client";
import {
  BTN_GHOST,
  BTN_PRIMARY,
  CARD_CLS,
  CHECKLINE_CLS,
  HINT_CLS,
  statusPillClass,
} from "../../ui/classes";
import FlashBanner from "../FlashBanner";
import FootagePanel from "./FootagePanel";
import { UiIcon } from "../Icons";
import { useAuth } from "../../context/AuthContext";
import { accountMismatch } from "../../ui/accountMatch";

// OmniHuman 2.0 first: lip sync plus gestures that follow the speech, body language and natural
// camera/background motion (about $0.105/s). Kling Avatar Standard is the budget choice (about $0.056/s).
// The talking presenter is switched off for now (owner's decision); VITE_SHOW_PRESENTER=1 brings it back.
const PRESENTER_ENABLED = import.meta.env.VITE_SHOW_PRESENTER === "1";
// Glass Promo and Commercial 3D are fixed templates outside the blueprint; hidden unless VITE_SHOW_PROMO_STYLES=1.
const PROMO_STYLES_ENABLED = import.meta.env.VITE_SHOW_PROMO_STYLES === "1";
// AI models the client can pick for realistic AI scenes (Higgsfield plan credits first, fal.ai as the fallback).
const AI_MODEL_OPTIONS = [
  { id: "auto", label: "Auto (recommended): low-credit model for Recommended, best model for Cinematic" },
  { id: "wan2_7", label: "Wan 2.7: good quality, lowest credits (about 7.5 per 5 s scene)" },
  { id: "seedance_2_5", label: "Seedance 2.5: best people and motion (about 35 per 5 s scene)" },
  { id: "seedance_2_6", label: "Seedance 2.6: newest Seedance" },
  { id: "kling3_0", label: "Kling 3.0: cinematic camera moves" },
  { id: "kling2_6", label: "Kling 2.6: realistic people, mid credits" },
  { id: "minimax_h3", label: "MiniMax H3: fast, dynamic scenes" },
];
const ANIM_AI_MODEL_ID = "fal-ai/kling-video/v2.5-turbo/pro/text-to-video";

/** True when a job was made by a paid AI provider (fal.ai or OpenAI video). */
export function jobUsesCredits(job) {
  const p = String(job?.provider || "");
  return p === "fal" || p === "openai_video";
}

/** "Free (built-in engine)" or "AI credits: $0.84 spent (estimate $0.90)". */
export function jobCreditsText(job) {
  if (!job) return "";
  if (!jobUsesCredits(job)) return "Free (made on this server, no AI credits)";
  const est = Number(job.estimated_cost_usd || 0);
  const act = job.actual_cost_usd == null ? null : Number(job.actual_cost_usd);
  if (act != null && act > 0) return `AI credits used: $${act.toFixed(2)} (estimate $${est.toFixed(2)})`;
  return `Uses AI credits: estimate $${est.toFixed(2)}`;
}

/** Credits a provider cost is billed at (same rule as the server: cost x markup / credit price, rounded up). */
export function creditsForUsd(usd, info) {
  const u = Number(usd || 0);
  if (!info || !info.enabled || u <= 0) return 0;
  return Math.max(1, Math.ceil(Number((u * Number(info.markup || 2)) / Number(info.credit_usd || 0.1)).toFixed(6)));
}

/** Quality choices per paid style: cheaper to better, each with its model. Credits are worked out per length. */
const QUALITY_OPTIONS = {
  talking_avatar: [
    { id: "fal-ai/kling-video/ai-avatar/v2/standard", title: "Budget", hint: "Lip sync and small gestures." },
    { id: "fal-ai/bytedance/omnihuman/v1.5", title: "Recommended", hint: "Natural body language, moving background." },
    { id: "minimax/h3-max/lip-sync/image-to-video", title: "Fastest", hint: "Ready in about a minute." },
    { id: "fal-ai/kling-video/ai-avatar/v2/pro", title: "Best", hint: "Most realistic face and lips." },
  ],
  realistic: [
    { id: "minimax/h3-max-turbo/text-to-video", title: "Recommended", hint: "Custom AI scenes at the lowest cost." },
    { id: "fal-ai/kling-video/v2.5-turbo/pro/text-to-video", title: "Cinematic", hint: "Richer people and camera moves, about 2x the cost." },
    ...(import.meta.env.VITE_SHOW_PRESENTER === "1"
      ? [{ id: "fal-ai/veo3.1/fast", title: "Premium", hint: "People speak on camera with lip sync." }]
      : []),
  ],
};

/** Small badge that says up front whether a choice spends AI credits. */
function CostPill({ paid }) {
  return (
    <span
      className={`inline-flex w-fit shrink-0 whitespace-nowrap items-center gap-1 rounded-full px-2 py-0.5 text-[0.6875rem] font-semibold uppercase tracking-wide ${
        paid ? "bg-warn-soft text-warn border border-warn/30" : "bg-accent-soft text-accent-text border border-accent-line"
      }`}
    >
      {paid ? "Uses AI credits" : "Free"}
    </span>
  );
}

const AVATAR_MODEL_IDS = [
  "fal-ai/bytedance/omnihuman/v1.5",
  "fal-ai/kling-video/ai-avatar/v2/standard",
  "minimax/h3-max/lip-sync/image-to-video",
  "fal-ai/kling-video/ai-avatar/v2/pro",
];
const VEO_DIALOGUE_MODEL = "fal-ai/veo3.1/fast";
const DEFAULT_SCENE_MODEL = "minimax/h3-max-turbo/text-to-video"; // cheapest good AI scenes (~$0.04/s at 768p)
const STATUS_LABELS = {
  QUEUED: "Queued",
  CLAIMED: "Starting",
  SUBMITTING: "Starting",
  PROCESSING: "Generating",
  DOWNLOADING: "Editing",
  COMPOSING: "Finishing",
  COMPLETED: "Ready",
  FAILED: "Failed",
  CANCEL_REQUESTED: "Cancelling…",
  CANCELLED: "Cancelled",
  EXPIRED: "Expired",
};
const TERMINAL_STATUSES = ["COMPLETED", "FAILED", "CANCELLED", "EXPIRED"];
const STAGE_FOR_STATUS = {
  QUEUED: 0,
  CLAIMED: 1,
  SUBMITTING: 2,
  PROCESSING: 2,
  DOWNLOADING: 3,
  COMPOSING: 4,
};
const OPENAI_VIDEO_USD_PER_SECOND = 0.012;
const RESOLUTION_LABELS = {
  "480P": "480p",
  "512P": "512p",
  "720P": "720p",
  "768P": "720p",
  "1080P": "1080p",
};
const DURATION_OPTIONS = new Set(["auto", "5", "10", "15", "20", "30", "40", "45", "60"]);
const POLL_MIN_MS = 2500;
const POLL_MAX_MS = 10000;
const QUEUE_WARN_MS = 60000;
const PROGRESS_STEPS = [
  "Understanding your idea",
  "Planning the scenes",
  "Recording the voiceover and generating footage",
  "Editing the cut and adding captions and music",
  "Finishing the video",
];

const STEP_RAIL_CARD =
  "relative ml-11 mb-3.5 max-[720px]:ml-0 bg-surface border border-line rounded-[14px] pt-4 px-5 pb-5 max-[720px]:p-4 shadow-card transition-[border-color,box-shadow] duration-150 focus-within:border-brand-line focus-within:shadow-[0_0_0_3px_var(--brand-soft),var(--shadow-card)] before:content-[''] before:absolute before:-left-7.5 before:top-11 before:-bottom-3.5 before:w-0.5 before:bg-linear-to-b before:from-brand-line before:to-accent-line last:before:hidden max-[720px]:before:hidden";

const STEP_NUM_CLS =
  "absolute -left-11 top-4 max-[720px]:static inline-grid place-items-center w-7.5 h-7.5 rounded-full gold-fill border font-sans text-[0.8125rem] font-bold shrink-0 tabular-nums";

const STEP_TITLE_CLS =
  "flex items-center gap-2.5 m-0 mb-4 pt-0.5 font-display font-semibold text-[1.0625rem] text-brand-text";

function statusLabel(status) {
  return (
    STATUS_LABELS[status] ||
    String(status || "")
      .replace(/_/g, " ")
      .toLowerCase()
      .replace(/^./, (c) => c.toUpperCase())
  );
}

function styleCardClass(selected, disabled) {
  const base =
    "relative flex flex-col gap-1.5 pt-3.5 px-4 pb-4 rounded-[10px] border text-left transition-all duration-200";
  if (disabled) {
    return `${base} opacity-60 cursor-not-allowed bg-surface-2 border-line-strong text-inherit`;
  }
  if (selected) {
    return `${base} border-brand bg-brand-soft text-inherit shadow-[inset_0_0_0_1px_var(--brand)] hover:-translate-y-0.5 hover:border-accent hover:shadow-[0_10px_24px_-12px_rgba(23,105,170,0.28)]`;
  }
  return `${base} border-line-strong bg-surface text-inherit hover:-translate-y-0.5 hover:border-accent hover:shadow-[0_10px_24px_-12px_rgba(23,105,170,0.28)]`;
}

export default function VideoWorkspace({
  company,
  models,
  platformsMap,
  selectedPlatform,
  initialPrompt = "",
  linkedinPageName,
  visible,
  onTestModeChange,
}) {
  const meta = platformsMap[selectedPlatform] || {
    key: selectedPlatform,
    display_name: selectedPlatform || "Video",
    formats: ["video"],
    default_aspect: "16:9",
    aspect_hint: "",
  };

  const promptRef = useRef(null);
  const customDurRef = useRef(null);
  const costApproveRef = useRef(null);
  const costWrapRef = useRef(null);

  const [banner, setBanner] = useState(null);
  const [validatedPlan, setValidatedPlan] = useState(null);
  const [validatingPlan, setValidatingPlan] = useState(false);
  const [prompt, setPrompt] = useState(initialPrompt || "");
  const [selectedStyle, setSelectedStyle] = useState("realistic");
  const [footageSource, setFootageSource] = useState("auto");
  const [animationStyle, setAnimationStyle] = useState("anim_3d");
  const [cartoonCharacter, setCartoonCharacter] = useState("auto");

  const [durationSelect, setDurationSelect] = useState("15");
  const [customDuration, setCustomDuration] = useState("25");
  const [durationHint, setDurationHint] = useState("15 seconds selected.");
  const [aspectRatio, setAspectRatio] = useState(meta.default_aspect || "9:16");

  const [language, setLanguage] = useState("en");
  const [voiceover, setVoiceover] = useState("en");
  const [voiceGender, setVoiceGender] = useState("auto");
  const [presenterAge, setPresenterAge] = useState("auto");
  const [voiceStyle, setVoiceStyle] = useState("auto");
  const [subtitles, setSubtitles] = useState("en");
  const [music, setMusic] = useState("auto"); // a track that fits the content (paid ads always have music)
  // A storyboard belongs to one brief, length, language and style: changing any of them needs a new one.
  useEffect(() => {
    setBoard(null);
  }, [prompt, durationSelect, language, selectedStyle, aspectRatio]);
  // The language is the one choice a new user makes: voiceover and subtitles follow it (they can still change them).
  useEffect(() => {
    setSubtitles(language);
    setVoiceover((v) => (v === "none" ? v : language === "en" ? "en" : "ar"));
  }, [language]);

  const [falModel, setFalModel] = useState(DEFAULT_SCENE_MODEL);
  const [falRes, setFalRes] = useState("768P");
  const [subtitleSize, setSubtitleSize] = useState(20);
  const [subtitlePos, setSubtitlePos] = useState("bottom");
  const [musicVolume, setMusicVolume] = useState(0.2);

  const [readinessLoaded, setReadinessLoaded] = useState(false);
  const [readinessFailed, setReadinessFailed] = useState(false);
  const [freeMode, setFreeMode] = useState(false);
  const [falVideoReady, setFalVideoReady] = useState(false);
  const [openaiVideoReady, setOpenaiVideoReady] = useState(false);
  const [realisticReady, setRealisticReady] = useState(true);
  const [presenterReady, setPresenterReady] = useState(PRESENTER_ENABLED);
  const [aiModel, setAiModel] = useState("auto");
  // "classic" = free built-in look; "modern3d" = AI 3D animated characters (fal, uses credits).
  const [aiLook, setAiLook] = useState("classic");
  // Realistic videos: "free" = real stock footage or the client's own clips (made on this server, no credits);
  // "ai" = every scene generated by an AI video model (uses credits). Free is the default.
  const [realisticEngine, setRealisticEngine] = useState("free");
  const [planAllowsPaid, setPlanAllowsPaid] = useState(true);
  const [workerOnline, setWorkerOnline] = useState(true);
  const [voReady, setVoReady] = useState(true);
  const [animationStylesList, setAnimationStylesList] = useState([
    { key: "anim_3d", label: "3D Realistic Presenter" },
    { key: "anim_2d", label: "2D Anime Character" },
  ]);
  const [cartoonCharactersList, setCartoonCharactersList] = useState([
    { key: "auto", label: "Auto (match the voiceover)" },
    { key: "male", label: "Saudi professional man (thobe & shemagh)" },
    { key: "female", label: "Saudi professional woman (abaya & hijab)" },
  ]);
  const [musicTracks, setMusicTracks] = useState([]);

  const [costApproved, setCostApproved] = useState(false);
  const [estimateState, setEstimateState] = useState("loading");
  const [estimateMeta, setEstimateMeta] = useState("Checking the cost estimate…");
  // Credits: rates per model, credit price, markup and this client's balance (from /api/video/capabilities).
  const [creditInfo, setCreditInfo] = useState(null);
  const creditRef = useRef(null);
  const [needMoreCredits, setNeedMoreCredits] = useState(0);
  const [estimateCredits, setEstimateCredits] = useState(0); // exact credits of the current estimate
  const [creditAsk, setCreditAsk] = useState({ open: false, amount: "", note: "", msg: null, busy: false });
  const estimateSeqRef = useRef(0);
  const estimateTimerRef = useRef(null);

  const [planBox, setPlanBox] = useState(null);
  // D-06: storyboard of a free video, approved before rendering.
  const [board, setBoard] = useState(null);
  const [boardRequest, setBoardRequest] = useState(null);
  const approvedBoardRef = useRef(null);
  const lastPlanRef = useRef(null);
  const [publishCaption, setPublishCaption] = useState("");
  // Videos follow the same rule as image posts: a person approves this exact video and caption before it can
  // be published. Any caption edit or a different video removes the approval.
  const [videoApproved, setVideoApproved] = useState(false);
  const lastAutoCaptionRef = useRef("");
  const [captionOptions, setCaptionOptions] = useState([]);
  const [captionOptionIdx, setCaptionOptionIdx] = useState(0);
  const [captionSourceHint, setCaptionSourceHint] = useState("");

  const [suggesting, setSuggesting] = useState(false);
  const [planning, setPlanning] = useState(false);
  const [recommendingDur, setRecommendingDur] = useState(false);
  const [videoSubmitting, setVideoSubmitting] = useState(false);

  const [activeJob, setActiveJob] = useState(null);
  useEffect(() => {
    setVideoApproved(false);
  }, [publishCaption, activeJob?.id]);
  const { impersonating, isAdmin } = useAuth();
  const isAdminUser = Boolean(isAdmin && !impersonating);
  const [sendingApproval, setSendingApproval] = useState(false);
  const [progressStage, setProgressStage] = useState(0);
  const [cancelling, setCancelling] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [publishResults, setPublishResults] = useState("");
  const [showManualConfirm, setShowManualConfirm] = useState(false);
  const [manualPostUrl, setManualPostUrl] = useState("");
  const [xEngine, setXEngine] = useState("api");
  const [xAuthStatus, setXAuthStatus] = useState(null);
  const [xReview, setXReview] = useState(null);
  const [xBusy, setXBusy] = useState(false);
  const [tiktokCreatorInfo, setTiktokCreatorInfo] = useState(null);
  const [tiktokCreatorError, setTiktokCreatorError] = useState("");
  const [tiktokPrivacy, setTiktokPrivacy] = useState("");
  const [tiktokAllowComment, setTiktokAllowComment] = useState(true);
  const [tiktokAllowDuet, setTiktokAllowDuet] = useState(true);
  const [tiktokAllowStitch, setTiktokAllowStitch] = useState(true);
  const [linkedinAs, setLinkedinAs] = useState("linkedin_personal");
  const [platformsCache, setPlatformsCache] = useState([]);
  const [followScriptExactly, setFollowScriptExactly] = useState(true);
  const [addHighlightChips, setAddHighlightChips] = useState(false);
  const [brandChoice, setBrandChoice] = useState("use_company");
  const [captionVariants, setCaptionVariants] = useState([]);
  const [loadingCaptions, setLoadingCaptions] = useState(false);
  const [qaReport, setQaReport] = useState(null);
  const [loadingQa, setLoadingQa] = useState(false);

  const pollRef = useRef({
    id: null,
    timer: null,
    inFlight: false,
    delay: POLL_MIN_MS,
    failures: 0,
    gen: 0,
    lastStatus: null,
    queuedSince: 0,
    queueWarned: false,
  });

  const workerOnlineRef = useRef(workerOnline);
  workerOnlineRef.current = workerOnline;
  const visibleRef = useRef(visible);
  visibleRef.current = visible;
  const selectedPlatformRef = useRef(selectedPlatform);
  selectedPlatformRef.current = selectedPlatform;

  useEffect(() => {
    if (meta.default_aspect && meta.default_aspect !== aspectRatio) {
      setAspectRatio(meta.default_aspect);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedPlatform]);

  const resolvedDurationValue = useCallback(
    (durSel = durationSelect, customVal = customDuration) => {
      if (durSel === "auto") return null;
      if (durSel === "custom") {
        const n = Number(customVal);
        return Number.isFinite(n) && customVal !== "" ? n : NaN;
      }
      return Number(durSel);
    },
    [durationSelect, customDuration]
  );

  const isCustomDurationInvalid = useCallback(
    (durSel = durationSelect, customVal = customDuration) => {
      if (durSel !== "custom") return false;
      const n = resolvedDurationValue(durSel, customVal);
      return !Number.isFinite(n) || n < 5 || n > 60;
    },
    [durationSelect, customDuration, resolvedDurationValue]
  );

  const defaultRealisticModel = useCallback(
    (style = selectedStyle, modelId = falModel, look = aiLook) => {
      if (style === "animated" && look === "modern3d") {
        return models.find((m) => m.id === ANIM_AI_MODEL_ID) ||
          models.find((m) => m.mode === "realistic" && m.generation_mode === "text_to_video") ||
          models[0];
      }
      const chosenId =
        style === "talking_avatar"
          ? AVATAR_MODEL_IDS.includes(modelId)
            ? modelId
            : AVATAR_MODEL_IDS[0]
          : modelId;
      return (
        models.find((m) => m.id === chosenId) ||
        models.find((m) => m.mode === "realistic" && m.generation_mode === "text_to_video") ||
        models[0]
      );
    },
    [models, selectedStyle, falModel, aiLook]
  );

  const videoCostKind = useCallback(
    (style = selectedStyle, look = aiLook, engine = realisticEngine) => {
      if (freeMode) return "free";
      if (style === "glass_promo" || style === "commercial_3d") return "free"; // built on this server
      if (style === "animated" && !(look === "modern3d" && falVideoReady)) return "free";
      if (style === "realistic" && engine !== "ai") return "free";
      if (falVideoReady) return "fal";
      if (style === "realistic" && openaiVideoReady) return "openai";
      return "free";
    },
    [freeMode, falVideoReady, openaiVideoReady, selectedStyle, aiLook, realisticEngine]
  );

  const refreshEstimate = useCallback(
    ({
      delay = 0,
      style = selectedStyle,
      durSel = durationSelect,
      customVal = customDuration,
      modelId = falModel,
      resVal = falRes,
      loaded = readinessLoaded,
      look = aiLook,
      engine = realisticEngine,
    } = {}) => {
      const seq = ++estimateSeqRef.current;
      clearTimeout(estimateTimerRef.current);
      setCostApproved(false);

      const kind = videoCostKind(style, look, engine);
      if (!loaded) {
        setEstimateState("loading");
        return;
      }
      if (kind === "free") {
        setEstimateState("none");
        return;
      }

      if (isCustomDurationInvalid(durSel, customVal)) {
        setEstimateState("error");
        setEstimateMeta("Enter a custom length between 5 and 60 seconds to see the cost estimate.");
        return;
      }

      setEstimateState("loading");
      setEstimateMeta("Checking the cost estimate…");

      const finish = (ok, text, short = 0, exact = 0) => {
        if (seq !== estimateSeqRef.current) return;
        setEstimateState(ok ? "ok" : "error");
        setEstimateMeta(text);
        setNeedMoreCredits(short);
        setEstimateCredits(exact);
      };

      estimateTimerRef.current = setTimeout(async () => {
        const requested = resolvedDurationValue(durSel, customVal);
        if (kind === "openai") {
          const secs = requested === null ? 60 : Math.max(5, Math.min(60, Math.round(requested)));
          let usdNum = OPENAI_VIDEO_USD_PER_SECOND * secs;
          try {
            const { resp, data } = await apiPost("/api/video/estimate", {
              model: "openai/ai-scene-video-v1",
              duration: secs,
              resolution: "720P",
              scene_count: 1,
            });
            if (resp.ok && data?.estimate && typeof data.estimate.estimated_total_usd === "number") {
              usdNum = data.estimate.estimated_total_usd;
            }
          } catch {
            // keep local rate
          }
          if (seq !== estimateSeqRef.current) return;
          const usd = usdNum.toFixed(2);
          const text =
            requested === null
              ? `Estimated cost: up to about $${usd} (AI-generated scenes; the AI picks the length, at most 60 seconds).`
              : `Estimated cost: about $${usd} (${secs} seconds of AI-generated scenes with narration).`;
          finish(true, text);
          return;
        }

        const m = defaultRealisticModel(style, modelId, look);
        if (!m) {
          finish(false, "No video model is configured.");
          return;
        }
        const requestedDur = requested || 15;
        const isPresenter = (m.generation_mode || m.mode) === "talking_avatar";
        const isMulti =
          !isPresenter && requestedDur >= 10 && (m.generation_mode || m.mode) === "text_to_video";
        const supported = m.durations || [5];
        const candidates = supported.filter((d) => d <= Math.min(15, requestedDur));
        const dur = isPresenter
          ? Math.max(5, Math.min(60, Math.round(requestedDur)))
          : isMulti
            ? 5
            : candidates.length
              ? Math.max(...candidates)
              : m.default_duration || 5;
        const rawRes = resVal || m.default_resolution;
        const resCode = (m.supported_resolutions || []).includes(rawRes)
          ? rawRes
          : m.default_resolution;
        const resLabel =
          RESOLUTION_LABELS[String(resCode).toUpperCase()] || String(resCode).toLowerCase();

        let resp = null;
        let data = {};
        try {
          const result = await apiPost(
            "/api/video/estimate",
            isMulti
              ? {
                  model: m.id,
                  duration: Math.max(10, Math.min(60, Math.round(requestedDur))),
                  resolution: resCode,
                  multi_scene: true,
                  prompt: (prompt || "").slice(0, 8000),
                }
              : {
                  model: m.id,
                  duration: dur,
                  resolution: resCode,
                  scene_count: 1,
                }
          );
          resp = result.resp;
          data = result.data;
        } catch {
          finish(
            false,
            "Couldn't check the cost estimate because the server can't be reached. Check your connection, then change a setting to try again."
          );
          return;
        }

        if (!resp.ok || !data.ok || !data.estimate) {
          finish(
            false,
            `Couldn't check the cost estimate: ${apiError(
              resp,
              data,
              "the server didn't return one"
            )}. Change a setting to try again.`
          );
          return;
        }

        const clips = Number(data.broll_clips || 0);
        const lay = data.layout;
        const usdTotal = Number(data.estimate.estimated_total_usd);
        if (data.estimate.within_spend_limit === false) {
          finish(
            false,
            `This video would cost about $${usdTotal.toFixed(2)}, above the $${Number(
              data.estimate.max_spend_limit_usd
            ).toFixed(2)} limit per video. Choose a shorter length or a lower resolution.`
          );
          return;
        }
        const budget = data.daily_budget;
        if (budget && usdTotal > 0 && usdTotal > Number(budget.remaining_usd) + 1e-9) {
          finish(
            false,
            `This video would cost about $${usdTotal.toFixed(2)}, but only $${Number(
              budget.remaining_usd
            ).toFixed(2)} of today's $${Number(budget.limit_usd).toFixed(
              2
            )} video budget is left. Choose a shorter length or try again later.`
          );
          return;
        }

        const desc =
          isMulti && lay
            ? `${lay.target_seconds} seconds: ${lay.scene_count} AI scenes of ${
                lay.clip_seconds
              } seconds at ${resLabel}${
                lay.end_card_seconds ? ` and a ${lay.end_card_seconds}-second branded end card` : ""
              }`
            : clips
              ? `${dur}-second presenter at ${resLabel} and ${clips} B-roll cutaway${
                  clips === 1 ? "" : "s"
                }`
              : !isPresenter && requested && Math.round(requested) !== dur
                ? `a ${dur}-second AI clip at ${resLabel}, extended to ${Math.round(requested)} seconds`
                : `${dur} seconds at ${resLabel}`;
        const ci = creditRef.current;
        if (ci && ci.enabled && !ci.exempt) {
          const need = creditsForUsd(usdTotal, ci);
          const have = Number(ci.available || 0);
          if (need > have) {
            finish(
              false,
              `This video needs about ${need} AI credits and you have ${have}. Pick a cheaper quality, a shorter length or a free style, or ask for more credits.`,
              need - have,
              need
            );
            return;
          }
          finish(
            true,
            `This video uses about ${need} AI credits, you have ${have} (${desc}, with voiceover, captions and music). Unused credits come back, and a failed video costs nothing.`,
            0,
            need
          );
          return;
        }
        finish(
          true,
          data.plan_credits
            ? `Made from Higgsfield plan credits first (${desc}; voiceover, captions and music are free). If plan credits are not available it falls back to fal at about $${usdTotal.toFixed(2)}.${
                ci && ci.exempt ? " Admin account: no client credits are used." : ""
              }`
            : `Estimated cost: about $${usdTotal.toFixed(2)} (${desc}, plus voiceover, captions and music).${
                ci && ci.exempt ? " Admin account: no client credits are used." : ""
              }`
        );
      }, delay);
    },
    [
      selectedStyle,
      durationSelect,
      customDuration,
      falModel,
      falRes,
      readinessLoaded,
      videoCostKind,
      isCustomDurationInvalid,
      resolvedDurationValue,
      defaultRealisticModel,
      aiLook,
      realisticEngine,
    ]
  );

  useEffect(() => {
    if (readinessLoaded) {
      refreshEstimate();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [readinessLoaded, aspectRatio]);

  const fetchPlan = useCallback(
    async (applyDuration) => {
      const promptText = prompt.trim() || "Corporate business overview";
      const before = resolvedDurationValue();
      let resp = null;
      let data = {};
      try {
        const res = await apiPost("/api/video/plan", {
          prompt: promptText,
          target_platform: selectedPlatformRef.current,
          video_mode: selectedStyle,
          animation_style: selectedStyle === "animated" ? animationStyle || "anim_3d" : "anim_3d",
          duration: applyDuration || isCustomDurationInvalid() ? null : resolvedDurationValue(),
          aspect_ratio: aspectRatio,
          language,
          follow_script_exactly: followScriptExactly,
          brand_choice: brandChoice,
          add_highlight_chips: addHighlightChips,
        });
        resp = res.resp;
        data = res.data;
      } catch {
        return {
          ok: false,
          message: "Can't reach the server. Check your connection and try again.",
        };
      }
      if (!resp.ok || !data.ok || !data.plan) {
        return {
          ok: false,
          message: apiError(resp, data, "The scene plan couldn't be prepared. Try again."),
        };
      }

      const plan = data.plan;
      lastPlanRef.current = plan;
      let durationChanged = false;
      let nextDurSel = durationSelect;
      let nextCustom = customDuration;

      if (applyDuration && plan.duration_seconds) {
        const recDur = String(plan.duration_seconds);
        if (DURATION_OPTIONS.has(recDur)) {
          nextDurSel = recDur;
          setDurationSelect(recDur);
        } else {
          nextDurSel = "custom";
          nextCustom = recDur;
          setDurationSelect("custom");
          setCustomDuration(recDur);
        }
        setDurationHint(
          `Recommended: ${recDur} seconds. ${plan.duration_recommendation?.reason || ""}`
        );
        durationChanged = resolvedDurationValue(nextDurSel, nextCustom) !== before;
      }

      setPlanBox({
        trendNote: plan.trend_context?.trend_note || "",
        scenes: plan.scenes || [],
      });

      // Only a caption the client wrote in the brief is used before the video exists. Otherwise the caption is
      // written from the finished video's voiceover (job.settings.caption) and the plan never touches the box.
      const planCaption = plan.caption_detected ? plan.platform_caption || "" : "";
      if (planCaption) {
        setCaptionOptions([planCaption]);
        setCaptionOptionIdx(0);
        setCaptionSourceHint("Detected caption from your brief.");
        if (!publishCaption.trim() || publishCaption === lastAutoCaptionRef.current) {
          setPublishCaption(planCaption);
          lastAutoCaptionRef.current = planCaption;
        }
      }

      if (durationChanged) {
        refreshEstimate({ durSel: nextDurSel, customVal: nextCustom });
      }
      return {
        ok: true,
        durationChanged,
        nextDurationValue: resolvedDurationValue(nextDurSel, nextCustom),
      };
    },
    [
      prompt,
      selectedStyle,
      animationStyle,
      aspectRatio,
      language,
      durationSelect,
      customDuration,
      publishCaption,
      resolvedDurationValue,
      isCustomDurationInvalid,
      refreshEstimate,
    ]
  );

  const fetchPlanRef = useRef(fetchPlan);
  fetchPlanRef.current = fetchPlan;

  const stopPolling = useCallback(() => {
    clearTimeout(pollRef.current.timer);
    pollRef.current.timer = null;
    pollRef.current.id = null;
    pollRef.current.gen += 1;
  }, []);

  const checkQueueWait = useCallback(async (job) => {
    const p = pollRef.current;
    if (job.status !== "QUEUED") {
      if (p.queueWarned) {
        p.queueWarned = false;
        setBanner(null);
      }
      p.queuedSince = 0;
      return;
    }
    if (!p.queuedSince) {
      const created = Date.parse(job.created_at || "");
      p.queuedSince = Number.isFinite(created) ? Math.min(Date.now(), created) : Date.now();
    }
    if (p.queueWarned || Date.now() - p.queuedSince < QUEUE_WARN_MS) return;
    p.queueWarned = true;
    let online = workerOnlineRef.current;
    try {
      const { resp, data } = await apiGet("/api/video/capabilities");
      if (resp.ok && data.ok) online = data.worker_online !== false;
    } catch {
      // keep last known worker state
    }
    if (p.id !== job.id || p.lastStatus !== "QUEUED") return;
    setBanner({
      message: online
        ? `Video #${job.id} is still waiting in the queue behind other videos. It starts automatically, so you can keep this page open or come back later.`
        : `Video #${job.id} is waiting to start. It begins automatically as soon as the video service is back. You can leave this page; it will appear in Content history.`,
      kind: online ? "ok" : "error",
    });
  }, []);

  const pollOnce = useCallback(async () => {
    const p = pollRef.current;
    if (!p.id || p.inFlight || document.hidden) return;
    const gen = p.gen;
    const id = p.id;
    p.inFlight = true;
    let resp = null;
    let data = null;
    try {
      const res = await apiGet(`/api/video/jobs/${id}`, { cache: "no-store" });
      resp = res.resp;
      data = res.data;
    } catch {
      data = null;
    } finally {
      p.inFlight = false;
    }
    if (gen !== p.gen) {
      if (p.id) pollOnce();
      return;
    }
    if (resp && [401, 403, 404].includes(resp.status)) {
      stopPolling();
      setBanner({
        message:
          resp.status === 404
            ? `Video #${id} is no longer available. It may have expired.`
            : "Your session has expired. Sign in again to keep following this video.",
        kind: "error",
      });
      return;
    }
    if (!resp || !resp.ok || !data || !data.ok || !data.job) {
      p.failures += 1;
      if (p.failures >= 8) {
        stopPolling();
        setBanner({
          message:
            "Can't reach the server to check progress. Check your connection and refresh the page.",
          kind: "error",
        });
        return;
      }
      p.delay = Math.min(POLL_MAX_MS, Math.round(p.delay * 1.5));
      clearTimeout(p.timer);
      p.timer = document.hidden ? null : setTimeout(pollOnce, p.delay);
      return;
    }

    p.failures = 0;
    const job = data.job;
    if (job.status !== p.lastStatus) {
      p.lastStatus = job.status;
      p.delay = POLL_MIN_MS;
    } else {
      p.delay = Math.min(POLL_MAX_MS, Math.round(p.delay * 1.4));
    }

    setActiveJob(job);
    if (job.status in STAGE_FOR_STATUS) {
      setProgressStage((prev) => Math.max(prev, STAGE_FOR_STATUS[job.status]));
    }
    if (job.status === "COMPLETED") {
      if (job.assets && job.assets.length) {
        const smart = job.settings?.caption || "";
        if (Array.isArray(job.settings?.caption_variants) && job.settings.caption_variants.length > 1) {
          setCaptionVariants(job.settings.caption_variants);
        }
        setPublishCaption((cur) => {
          if (smart && (!cur.trim() || cur === lastAutoCaptionRef.current)) {
            // Written from what the finished video says, for this platform.
            lastAutoCaptionRef.current = smart;
            return smart;
          }
          return cur;
        });
      } else {
        setBanner({
          message: `Video #${job.id} finished, but its file is no longer available. It may have expired.`,
          kind: "error",
        });
      }
    } else if (["FAILED", "CANCELLED", "EXPIRED"].includes(job.status)) {
      setBanner({
        message:
          job.error_message ||
          `Video #${job.id} ended with status ${statusLabel(job.status).toLowerCase()}.`,
        kind: "error",
      });
    }

    // The caption is written a few seconds AFTER the video is marked ready, so keep checking briefly
    // (up to about 45 s) until it arrives instead of stopping at "Ready" with an empty caption box.
    const waitingForCaption =
      job.status === "COMPLETED" && !job.settings?.caption && (p.captionTries = (p.captionTries || 0) + 1) <= 15;
    if (TERMINAL_STATUSES.includes(job.status) && !waitingForCaption) {
      p.captionTries = 0;
      stopPolling();
      return;
    }
    if (waitingForCaption) {
      clearTimeout(p.timer);
      if (p.id && !document.hidden) p.timer = setTimeout(pollOnce, 3000);
      return;
    }
    checkQueueWait(job);
    clearTimeout(p.timer);
    if (p.id && !document.hidden) {
      p.timer = setTimeout(pollOnce, p.delay);
    }
  }, [checkQueueWait, stopPolling]);

  const startPolling = useCallback(
    (id) => {
      stopPolling();
      Object.assign(pollRef.current, {
        id,
        delay: POLL_MIN_MS,
        failures: 0,
        lastStatus: null,
        queuedSince: 0,
        queueWarned: false,
      });
      pollOnce();
    },
    [pollOnce, stopPolling]
  );

  useEffect(() => {
    const onVis = () => {
      if (document.hidden || !pollRef.current.id) return;
      clearTimeout(pollRef.current.timer);
      pollRef.current.delay = POLL_MIN_MS;
      pollOnce();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      document.removeEventListener("visibilitychange", onVis);
      stopPolling();
      clearTimeout(estimateTimerRef.current);
    };
  }, [pollOnce, stopPolling]);

  useEffect(() => {
    let cancelled = false;

    async function loadPlatformsStatus() {
      try {
        const { resp, data } = await apiGet("/api/video/social/platforms");
        if (!cancelled && resp.ok && data.ok) {
          setPlatformsCache(data.platforms || []);
        }
      } catch {
        // optional
      }
    }

    async function resumeActiveJob() {
      if (pollRef.current.id) return;
      try {
        const reqJobId = new URLSearchParams(window.location.search).get("job_id");
        if (reqJobId) {
          const { resp: jResp, data: jData } = await apiGet(`/api/video/jobs/${reqJobId}`, { cache: "no-store" });
          if (!cancelled && jResp.ok && jData?.job) {
            const j = jData.job;
            setActiveJob(j);
            if (j.prompt) setPrompt(j.prompt);
            // The caption the worker wrote from the finished video (never the generation prompt).
            const cap = j.settings?.caption || j.caption || "";
            if (cap) setPublishCaption(cap);
            if (Array.isArray(j.settings?.caption_variants) && j.settings.caption_variants.length > 1) {
              setCaptionVariants(j.settings.caption_variants);
            }
            if (!TERMINAL_STATUSES.includes(j.status)) {
              startPolling(j.id);
            }
            return;
          }
        }
        const { resp, data } = await apiGet("/api/video/jobs", { cache: "no-store" });
        if (!cancelled && resp.ok) {
          const active = (data.jobs || []).find(
            (j) =>
              !TERMINAL_STATUSES.includes(j.status) &&
              (j.settings?.target_platform || j.target_platform || "facebook_page") === selectedPlatformRef.current
          );
          if (!active || pollRef.current.id) return;
          setProgressStage(0);
          setPublishResults("");
          if (visibleRef.current) {
            setBanner({
              message: `Picking up where you left off: video #${active.id} is still being made.`,
              kind: "ok",
            });
          }
          startPolling(active.id);
        }
      } catch {
        // nothing to resume
      }
    }

    async function loadReadiness(attempt = 1) {
      let data = null;
      try {
        const { resp, data: json } = await apiGet("/api/video/capabilities");
        if (cancelled) return;
        if (resp.status === 401) {
          setReadinessFailed(true);
          setBanner({
            message: "Your session has expired. Sign in again to create videos.",
            kind: "error",
          });
          return;
        }
        if (resp.ok && json.ok) data = json;
      } catch {
        data = null;
      }
      if (cancelled) return;
      if (!data) {
        if (attempt < 3) {
          setTimeout(() => {
            if (!cancelled) loadReadiness(attempt + 1);
          }, 2000 * attempt);
          return;
        }
        setReadinessFailed(true);
        setBanner({
          message:
            "Couldn't check which video services are set up, so video generation is paused. Refresh the page to try again.",
          kind: "error",
        });
        return;
      }

      onTestModeChange?.(data.test_mode === true);
      const wOnline = data.worker_online !== false;
      setWorkerOnline(wOnline);
      if (!wOnline && isAdminUser) {
        // Clients only hear about the queue if their own video waits (see the per-job notice).
        setBanner({
          message:
            "Admin note: the video worker isn't running, so new videos wait in the queue. Set VIDEO_WORKER_EMBEDDED=true in .env and restart (or run python -m video.worker).",
          kind: "error",
        });
      }

      // A plan without paid AI (Starter / Grow) gets the free version of every style.
      const planPaid = data.plan_allows_paid_ai !== false;
      setPlanAllowsPaid(planPaid);
      const fm = data.free_mode === true || !planPaid;
      const falR = !fm && Boolean(data.modes?.realistic?.fal_configured);
      const oaiR = !fm && Boolean(data.modes?.realistic?.openai_video_configured);
      const realR = fm || falR || oaiR || Boolean(data.modes?.realistic?.configured);
      const presR = fm || falR;

      setFreeMode(fm);
      setFalVideoReady(falR);
      setOpenaiVideoReady(oaiR);
      setRealisticReady(realR);
      setPresenterReady(PRESENTER_ENABLED && presR);
      creditRef.current = data.credits || null;
      setCreditInfo(data.credits || null);

      const voiceReady = Boolean(data.tts_providers?.local_tts?.available);
      setVoReady(voiceReady);
      if (!voiceReady) setVoiceover("none");

      const anim = data.modes?.animated || {};
      if (Array.isArray(anim.animation_styles) && anim.animation_styles.length) {
        setAnimationStylesList(anim.animation_styles);
        setAnimationStyle((prev) =>
          anim.animation_styles.some((s) => s.key === prev) ? prev : anim.animation_styles[0].key
        );
      }
      if (Array.isArray(anim.cartoon_characters) && anim.cartoon_characters.length) {
        setCartoonCharactersList(anim.cartoon_characters);
        setCartoonCharacter((prev) =>
          anim.cartoon_characters.some((c) => c.key === prev)
            ? prev
            : anim.cartoon_characters[0].key
        );
      }
      setMusicTracks(data.music?.tracks || []);

      setSelectedStyle((cur) => {
        if (cur === "talking_avatar" && !presR) return realR ? "realistic" : "animated";
        if (cur === "realistic" && !realR) return "animated";
        return cur;
      });
      setReadinessLoaded(true);
      resumeActiveJob();
    }

    loadReadiness();
    loadPlatformsStatus();
    return () => {
      cancelled = true;
    };
  }, [onTestModeChange, startPolling]);

  function handleSelectStyle(style) {
    let next = style;
    if (next === "talking_avatar" && !presenterReady) {
      next = realisticReady ? "realistic" : "animated";
    } else if (next === "realistic" && !realisticReady) {
      next = "animated";
    }
    setSelectedStyle(next);

    let nextModel = falModel;
    if (next === "talking_avatar") {
      if (!AVATAR_MODEL_IDS.includes(nextModel)) {
        nextModel = AVATAR_MODEL_IDS[0];
        setFalModel(nextModel);
      }
      if (voiceover === "none" && voReady) {
        setVoiceover("en");
      }
    } else if (next === "realistic" && AVATAR_MODEL_IDS.includes(nextModel)) {
      nextModel = DEFAULT_SCENE_MODEL;
      setFalModel(nextModel);
    }
    refreshEstimate({ style: next, modelId: nextModel });
  }

  async function handleDurationChange(val) {
    setDurationSelect(val);
    refreshEstimate({ durSel: val });
    if (val === "auto") {
      setDurationHint("Picking a length for your idea…");
      const res = await fetchPlan(true);
      if (!res.ok) {
        setDurationHint(
          `Couldn't pick a length right now (${res.message}). The AI will choose one when you generate.`
        );
      }
    } else if (val === "custom") {
      setDurationHint(
        isCustomDurationInvalid(val, customDuration)
          ? "Enter a length between 5 and 60 seconds."
          : `${resolvedDurationValue(val, customDuration)} seconds selected.`
      );
    } else {
      setDurationHint(`${resolvedDurationValue(val, customDuration)} seconds selected.`);
    }
  }

  function handleCustomDurationInput(val) {
    setCustomDuration(val);
    setDurationHint(
      isCustomDurationInvalid("custom", val)
        ? "Enter a length between 5 and 60 seconds."
        : `${resolvedDurationValue("custom", val)} seconds selected.`
    );
    refreshEstimate({ delay: 450, durSel: "custom", customVal: val });
  }

  async function suggestPrompt(brief) {
    try {
      const { resp, data } = await apiPost("/api/video/prompt-suggest", {
        brief,
        generation_mode: selectedStyle === "animated" ? "animated" : "realistic",
        aspect_ratio: aspectRatio,
        duration: isCustomDurationInvalid() ? 15 : resolvedDurationValue() || 15,
        use_ai: false,
        platform: selectedPlatformRef.current || selectedPlatform || "",
        language,
      });
      if (!resp.ok || !data.ok) {
        return {
          ok: false,
          prompt: "",
          message: apiError(resp, data, "Couldn't suggest an idea. Try again."),
        };
      }
      return { ok: true, prompt: data.prompt || "" };
    } catch {
      return {
        ok: false,
        prompt: "",
        message: "Can't reach the server. Check your connection and try again.",
      };
    }
  }

  async function handleSuggestPrompt() {
    if (suggesting) return;
    setSuggesting(true);
    try {
      const res = await suggestPrompt(prompt);
      if (!res.ok) {
        setBanner({ message: `Couldn't suggest an idea: ${res.message}`, kind: "error" });
      } else if (res.prompt) {
        setPrompt(res.prompt);
      }
    } finally {
      setSuggesting(false);
    }
  }

  async function handlePreviewPlan() {
    if (planning) return;
    setPlanning(true);
    try {
      const res = await fetchPlan(false);
      if (!res.ok) {
        setBanner({ message: `Couldn't preview the scene plan: ${res.message}`, kind: "error" });
      }
    } finally {
      setPlanning(false);
    }
  }

  async function handleRecommendDuration() {
    if (recommendingDur) return;
    setRecommendingDur(true);
    try {
      const res = await fetchPlan(true);
      if (!res.ok) {
        setBanner({ message: `Couldn't recommend a length: ${res.message}`, kind: "error" });
      }
    } finally {
      setRecommendingDur(false);
    }
  }

  async function handleSubmitVideo(e) {
    e.preventDefault();
    if (videoSubmitting || !readinessLoaded) return;
    setVideoSubmitting(true);
    setBanner(null);

    try {
      if (isCustomDurationInvalid()) {
        setBanner({ message: "Enter a custom length between 5 and 60 seconds.", kind: "error" });
        customDurRef.current?.focus();
        return;
      }
      if (selectedStyle === "talking_avatar" && !falVideoReady && !freeMode) {
        setBanner({
          message:
            "Talking presenter isn't available on this server. Choose Realistic or Animated instead.",
          kind: "error",
        });
        return;
      }

      const costKind = videoCostKind();
      const needsApproval = costKind !== "free";
      if (needsApproval) {
        if (estimateState === "loading") {
          setBanner({
            message: "The cost estimate is still loading. Wait a moment, then approve it.",
            kind: "error",
          });
          return;
        }
        if (estimateState !== "ok") {
          setBanner({
            message:
              "The cost estimate couldn't be checked, so this video can't be approved yet. Change a setting or refresh the page to try again.",
            kind: "error",
          });
          return;
        }
        if (!costApproved) {
          setBanner({ message: "Approve the estimated cost before generating.", kind: "error" });
          costApproveRef.current?.focus();
          return;
        }
      }

      const idempotencyKey =
        window.crypto && crypto.randomUUID
          ? crypto.randomUUID()
          : `${Date.now()}-${Math.random()}`;
      const aiAnim = selectedStyle === "animated" && costKind === "fal";
      const isAnim = selectedStyle === "animated" && !aiAnim;
      const isPromo = selectedStyle === "glass_promo" || selectedStyle === "commercial_3d";
      let promptText = prompt.trim();
      if (!promptText) {
        const sug = await suggestPrompt("");
        if (sug.ok && sug.prompt) {
          promptText = sug.prompt;
          setPrompt(promptText);
        }
      }

      const planRes = await fetchPlan(durationSelect === "auto");
      if (needsApproval && planRes.ok && planRes.durationChanged) {
        setBanner({
          message: `The AI chose ${planRes.nextDurationValue} seconds for this video, so the cost estimate changed. Review the new estimate, approve it, then choose Generate video again.`,
          kind: "error",
        });
        costWrapRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
        return;
      }

      const durMode = durationSelect === "auto" ? "auto" : "manual";
      const rawDur =
        durationSelect === "auto" && planRes.ok
          ? planRes.nextDurationValue
          : resolvedDurationValue();
      const durVal = rawDur === null ? null : Math.max(5, Math.min(60, Math.round(rawDur)));
      const useFal = costKind === "fal";
      const useOpenAI = costKind === "openai";
      const m = defaultRealisticModel();
      const rawRes = falRes || m.default_resolution;
      const chosenRes = (m.supported_resolutions || []).includes(rawRes)
        ? rawRes
        : m.default_resolution;
      const falMode = m.generation_mode || m.mode || "text_to_video";
      const isPresenter = useFal && falMode === "talking_avatar";
      const isMultiScene =
        useFal && !isPresenter && (durVal === null || durVal >= 10) && falMode === "text_to_video";
      const needsExtend =
        useFal &&
        !isPresenter &&
        !isMultiScene &&
        (durVal === null || !(m.durations || []).includes(durVal));

      const payload = {
        ai_model: selectedStyle === "realistic" ? aiModel : "auto",
        provider: freeMode || isAnim || costKind === "free" ? "free_engine" : useFal ? "fal" : useOpenAI ? "openai_video" : "free_engine",
        video_mode: isPromo ? selectedStyle : isAnim ? "animated" : "realistic",
        visual_look: aiLook === "modern3d" && (aiAnim || selectedStyle === "talking_avatar") ? "animated_3d" : "live_action",
        target_platform: selectedPlatform,
        auto_compose: true,
        duration_mode: durMode,
        hybrid_extend: needsExtend,
        multi_scene: isMultiScene,
        model: useFal ? m.id : useOpenAI ? "openai/ai-scene-video-v1" : "free/scene-video-v1",
        generation_mode: isPromo
          ? selectedStyle
          : freeMode
          ? selectedStyle === "talking_avatar"
            ? "talking_avatar"
            : isAnim
              ? "animated"
              : "text_to_video"
          : useFal
            ? falMode
            : isAnim
              ? "animated"
              : "text_to_video",
        prompt: promptText,
        duration: durVal,
        aspect_ratio: aspectRatio,
        resolution: useFal ? chosenRes : "720P",
        cost_approved: needsApproval ? costApproved : true,
        animation_style: isAnim ? animationStyle || "anim_3d" : "",
        cartoon_character: cartoonCharacter || "auto",
        voiceover_language: voReady ? voiceover : "none",
        voiceover_provider: "auto",
        voice_gender: voiceGender || "auto",
        presenter_age: presenterAge || "auto",
        voice_tone: voiceStyle || "auto",
        idempotency_key: idempotencyKey,
        subtitle_language: subtitles,
        footage_source: footageSource,
        subtitle_font_size: Number(subtitleSize || 20),
        subtitle_position: subtitlePos || "bottom",
        background_music: music,
        music_volume: Number(musicVolume || 0.2),
        duck_music: true,
      };

      if (payload.provider === "free_engine") {
        // D-06: write the storyboard first; the video is made only after the client approves it.
        const approved = approvedBoardRef.current;
        if (!approved) {
          const req = {
            prompt: promptText,
            duration: durVal || 20,
            voiceover_language: payload.voiceover_language === "none" ? (language === "en" ? "en" : "ar") : payload.voiceover_language,
            video_mode: payload.video_mode,
            generation_mode: payload.generation_mode,
            animation_style: payload.animation_style,
            footage_source: footageSource,
          };
          const sb = await apiPost("/api/video/storyboard", req);
          if (!sb.ok) {
            setBanner({ message: apiError(sb.resp, sb.data, "The storyboard couldn't be written. Try again."), kind: "error" });
            return;
          }
          setBoardRequest(req);
          setBoard({ ...sb.data, dirty: false });
          setBanner({ message: "Review the storyboard below, change any words, then approve it to make the video.", kind: "ok" });
          setTimeout(() => document.getElementById("storyboardPanel")?.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
          return;
        }
        payload.storyboard = {
          plan_json: approved.plan_json,
          scenes: approved.scenes.map((x) => ({ say: x.say, on_screen: x.on_screen })),
        };
        payload.duration = approved.target_seconds || payload.duration;
        payload.duration_mode = "manual";
      }

      const { resp, data } = await apiPost("/api/video/jobs", payload);
      approvedBoardRef.current = null;
      if (!resp.ok || !data.ok || !data.job) {
        setBanner({
          message: apiError(resp, data, "The video couldn't be started. Try again."),
          kind: "error",
        });
        return;
      }

      setCostApproved(false);
      setBoard(null);
      setBanner({ message: `Video #${data.job.id} is in the queue.`, kind: "ok" });
      setProgressStage(0);
      setPublishResults("");
      setActiveJob(data.job);
      startPolling(data.job.id);
    } catch {
      setBanner({
        message:
          "Can't reach the server, so the video wasn't started. Check your connection and try again.",
        kind: "error",
      });
    } finally {
      setVideoSubmitting(false);
    }
  }

  async function handleCancelJob() {
    if (!activeJob || cancelling) return;
    setCancelling(true);
    try {
      const { resp, data } = await apiPost(`/api/video/jobs/${activeJob.id}/cancel`);
      if (!resp.ok || data.ok === false) {
        setBanner({
          message: apiError(resp, data, "The video couldn't be cancelled. Try again."),
          kind: "error",
        });
      }
    } catch {
      setBanner({
        message: "Can't reach the server, so the video wasn't cancelled. Try again.",
        kind: "error",
      });
    } finally {
      setCancelling(false);
      startPolling(activeJob.id);
    }
  }

  function handleNextCaption() {
    if (!captionOptions.length) return;
    const nextIdx = (captionOptionIdx + 1) % captionOptions.length;
    const nextCap = captionOptions[nextIdx];
    setCaptionOptionIdx(nextIdx);
    setPublishCaption(nextCap);
    lastAutoCaptionRef.current = nextCap;
    setCaptionSourceHint(`Option ${nextIdx + 1} of ${captionOptions.length}`);
  }

  function publishTarget() {
    return linkedinPageName && selectedPlatform === "linkedin" ? linkedinAs : selectedPlatform;
  }

  async function handlePublishVideo() {
    if (!activeJob || publishing) return;
    const target = publishTarget();
    setPublishing(true);
    if (target === "twitter_x") {
      try {
        const modeRes = await apiGet("/api/settings/x-mode");
        const xMode = modeRes?.data?.x_mode || "share";
        if (xMode === "share") {
          const shareRes = await apiPost("/api/social/share-intent", {
            platform: "twitter_x",
            caption: publishCaption || "",
          });
          if (shareRes.ok && shareRes.data?.share_url) {
            window.open(shareRes.data.share_url, "_blank", "noopener,noreferrer");
            setShowManualConfirm(true);
            setPublishResults(
              shareRes.data.manual_tip ||
                "Opened X in your browser. Download the MP4 and attach it to your post, then confirm below."
            );
            setPublishing(false);
            return;
          }
        }
      } catch {
        // Fall through to standard publish if share-intent lookup fails
      }
    }
    setPublishResults(
      target === "tiktok"
        ? "Processing on TikTok..."
        : "Publishing. This can take a minute or two for LinkedIn while it processes the video."
    );
    try {
      const payload = {
        platforms: [target],
        caption: publishCaption,
        confirmed: videoApproved,
        // Stable per video, channel and caption: a retry never posts the same video twice.
        idempotency_key: `pub-${activeJob.id}-${target}-${publishCaption.length}`,
      };
      if (target === "tiktok") {
        payload.tiktok_options = {
          privacy_level: tiktokCreatorInfo?.audited ? tiktokPrivacy : "SELF_ONLY",
          disable_comment: !tiktokAllowComment,
          disable_duet: !tiktokAllowDuet,
          disable_stitch: !tiktokAllowStitch,
        };
      }
      const { resp, data } = await apiPost(`/api/video/jobs/${activeJob.id}/publish`, payload);
      const results = Array.isArray(data.results) ? data.results : [];
      let msg = data.message || "";
      if (!msg && results.length) {
        msg = results
          .map((x) => {
            if (x.platform === "tiktok" && x.status === "PUBLISHED") {
              return "TikTok: Posted. It can take a few minutes to appear on your profile.";
            }
            const label =
              x.status === "PUBLISHED"
                ? "Published"
                : String(x.status || "")
                    .replace(/_/g, " ")
                    .toLowerCase();
            return `${meta.display_name}: ${label}${x.error_message ? `. ${x.error_message}` : ""}`;
          })
          .join("\n");
      }
      if (!msg && !resp.ok) msg = apiError(resp, data, "Publishing failed.");
      setPublishResults(msg || (data.ok ? "Sent for publishing." : "Publishing failed."));
    } catch {
      setPublishResults(
        "Can't reach the server. Check the platform before retrying, in case the post went through."
      );
    } finally {
      setPublishing(false);
    }
  }

  // The classic (free engine) options only apply when the animated video is built on this server.
  const isAnim = selectedStyle === "animated" && videoCostKind() !== "fal";
  // Made by the built-in engine (free): free mode, classic animation, or realistic with real footage.
  const engine = isAnim || freeMode || (selectedStyle === "realistic" && videoCostKind() === "free");
  const showCharacter =
    (isAnim && animationStyle !== "anim_3d_motion") ||
    (freeMode && selectedStyle === "talking_avatar");

  const freeEngineHint = useMemo(() => {
    if (!engine) return "";
    const realistic = selectedStyle === "realistic";
    const is3d = selectedStyle === "talking_avatar" || (isAnim && animationStyle !== "anim_2d");
    if (realistic) {
      return "Free: real moving footage matched to each scene (or your own clips), cut every few seconds, with voiceover, word-by-word captions and your branding. A 40-second video takes about 2 to 3 minutes.";
    }
    if (animationStyle === "anim_3d_motion") {
      return "Free: 3D motion graphics with animated charts, dashboards, floating records, camera moves, captions and your branding.";
    }
    if (is3d) {
      return "Free: a realistic Saudi presenter (3D-rendered, thobe and shemagh or abaya and hijab) presents your script with gestures in animated scenes, with word-by-word captions and your branding. No lip sync.";
    }
    return "Free: an anime-style 2D Saudi character presents your script with gestures in illustrated scenes, with camera moves, word-by-word captions and your branding.";
  }, [engine, selectedStyle, isAnim, animationStyle]);

  const providerStatusHint = useMemo(() => {
    if (!readinessLoaded || freeMode) return "";
    if (!realisticReady) {
      return "Realistic AI video generation is currently unavailable. Please configure the AI video provider. Animated videos still work at no cost.";
    }
    if (!falVideoReady) {
      return "Talking presenter is turned off because the AI presenter service (fal.ai) hasn't been connected on this server. Realistic and animated videos work as normal.";
    }
    return "";
  }, [readinessLoaded, freeMode, realisticReady, falVideoReady]);

  const costKind = videoCostKind();
  const submitText = videoSubmitting
    ? "Starting…"
    : !readinessLoaded
      ? readinessFailed
        ? "Setup check failed"
        : "Checking setup…"
      : board
        ? "Write the storyboard again"
        : costKind === "free"
          ? "Write the storyboard"
          : "Generate video";

  const platformSocial = platformsCache.find((x) => x.content_platform === selectedPlatform);

  useEffect(() => {
    if (selectedPlatform !== "tiktok" || !platformSocial?.connected) {
      setTiktokCreatorInfo(null);
      setTiktokCreatorError("");
      setTiktokPrivacy("");
      return;
    }
    let cancelled = false;
    setTiktokCreatorError("");
    apiGet("/api/social/tiktok/creator-info", { cache: "no-store" })
      .then(({ resp, data, ok }) => {
        if (cancelled) return;
        if (!ok) {
          setTiktokCreatorError(apiError(resp, data, "Could not load TikTok creator info."));
          setTiktokCreatorInfo(null);
          return;
        }
        setTiktokCreatorInfo(data);
        const creator = data.creator || {};
        setTiktokPrivacy(data.audited ? "" : "SELF_ONLY");
        setTiktokAllowComment(!creator.comment_disabled);
        setTiktokAllowDuet(!creator.duet_disabled);
        setTiktokAllowStitch(!creator.stitch_disabled);
      })
      .catch(() => {
        if (!cancelled) setTiktokCreatorError("Could not reach server for TikTok creator info.");
      });
    return () => {
      cancelled = true;
    };
  }, [selectedPlatform, platformSocial?.connected]);

  const jobSettings = activeJob?.settings || {};
  const jobMeta =
    platformsMap[jobSettings.target_platform || activeJob?.target_platform || selectedPlatform] ||
    meta;
  const animNames = {
    anim_3d: "3D Realistic Presenter",
    anim_2d: "2D Anime Character",
    anim_3d_motion: "3D Motion Graphics",
    anim_3d_explainer: "3D Corporate Explainer",
    character_3d: "3D Realistic Presenter",
    cartoon_character: "2D Anime Character",
  };
  const isAnimJob =
    activeJob &&
    (activeJob.generation_mode === "animated" || jobSettings.video_mode === "animated");
  const jobAnimLabel = isAnimJob
    ? animNames[jobSettings.animation_style] || "3D Realistic Presenter"
    : "Not applicable";
  const jobStyleLabel = activeJob
    ? isAnimJob
      ? jobSettings.animation_style === "anim_2d" ||
        jobSettings.animation_style === "cartoon_character"
        ? "2D Animated Video"
        : "3D Animated Video"
      : activeJob.generation_mode === "glass_promo"
        ? "Glass Promo"
        : activeJob.generation_mode === "commercial_3d"
          ? "Commercial 3D"
          : activeJob.generation_mode === "talking_avatar"
          ? "Talking Presenter"
          : activeJob.provider === "free_engine"
            ? "Realistic Video (stock, your post and AI clips)"
            : activeJob.provider === "stock"
              ? "Realistic Video (old single-clip engine)"
              : "Realistic Video (AI scenes)"
    : "";

  const completedAssets =
    activeJob?.status === "COMPLETED" && Array.isArray(activeJob.assets) && activeJob.assets.length
      ? activeJob.assets
      : null;
  const primaryAsset = completedAssets
    ? completedAssets.find((a) => a.asset_type === "composed_video") ||
      completedAssets.find((a) => a.asset_type === "video") ||
      completedAssets[0]
    : null;

  const jobInfoText = useMemo(() => {
    if (!activeJob) return "";
    const dur =
      jobSettings.target_duration || jobSettings.duration || activeJob.duration_seconds || "";
    const vc = activeJob.voice_cast;
    const voice =
      vc && vc.voice
        ? `\nVoice: ${vc.voice} (${vc.gender}, ${vc.age_group}, ${vc.personality}${
            vc.source === "content" ? ", chosen from the content" : ""
          })`
        : "";
    const resStr =
      RESOLUTION_LABELS[String(jobSettings.resolution || "").toUpperCase()] ||
      jobSettings.resolution ||
      "";
    return `Platform: ${jobMeta.display_name}\nStyle: ${jobStyleLabel}\nDuration: ${dur} s\nFormat: ${
      jobSettings.aspect_ratio || ""
    }\nResolution: ${resStr}${voice}\nCredits: ${jobCreditsText(activeJob)}${
      activeJob.made_by_code && !activeJob.made_by_code.current
        ? `\nWARNING: made by an older video worker (${activeJob.made_by_code.worker}). Stop that process and restart the app; see Control Center › System health.`
        : ""
    }`;
  }, [activeJob, jobSettings, jobMeta, jobStyleLabel]);

  const jobDone = activeJob?.status === "COMPLETED";
  const jobRunning = Boolean(activeJob && activeJob.status in STAGE_FOR_STATUS);
  const jobTone = jobDone
    ? "ok"
    : ["FAILED", "CANCELLED", "EXPIRED"].includes(activeJob?.status)
      ? "err"
      : "warn";

  const monitorMissingBoxCls =
    aspectRatio === "16:9"
      ? "aspect-video h-auto w-full"
      : aspectRatio === "1:1"
        ? "aspect-square h-auto w-[min(100%,360px)]"
        : "aspect-9/16 h-[min(420px,62vh)] w-auto max-w-full";

  const styleIconBox = (selected) =>
    `mb-1 p-1.5 w-8.5 h-8.5 rounded-lg box-border ${
      selected ? "text-accent-ink bg-accent-strong" : "text-brand-text bg-brand-soft"
    }`;

  return (
    <section
      id="videoWorkspace"
      className="grid grid-cols-[minmax(0,1fr)_minmax(340px,440px)] max-[1100px]:grid-cols-1 gap-x-8 gap-y-6 items-start"
      aria-label="Video post"
      hidden={!visible}
    >
      <section>
        <div className="mb-4">
          <h2 className="mb-0.5 text-2xl text-brand-text" id="videoPlatformTitle">
            {meta.display_name} video
          </h2>
          <p className={`${HINT_CLS} m-0 text-[0.9375rem]`} id="videoPlatformSub">
            Script, scenes, voiceover, subtitles and music, cut to the platform's format.
          </p>
        </div>
        <FlashBanner flash={banner} />

        <form onSubmit={handleSubmitVideo} className="gap-0">
          <div className={STEP_RAIL_CARD}>
            <p className={STEP_TITLE_CLS}>
              <span className={STEP_NUM_CLS}>1</span>Describe the video
            </p>
            <label>
              What is the video about?{" "}
              <span>
                Optional. Leave blank to build it from your company profile. Supports long detailed
                scripts &amp; scene descriptions (up to 10,000 characters).
              </span>
              <textarea dir="auto"
                ref={promptRef}
                id="promptInput"
                name="prompt"
                rows={8}
                maxLength={10000}
                className="min-h-42.5 resize-y"
                placeholder="Describe the scenario, scenes, product, audience, tone, and the one action viewers should take. You can paste a detailed multi-scene brief here."
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
              />
            </label>
            <div className="flex flex-wrap gap-2 items-center mt-3">
              <button
                type="button"
                className={BTN_GHOST}
                disabled={suggesting}
                onClick={handleSuggestPrompt}
              >
                {suggesting ? "Suggesting…" : "Suggest an idea"}
              </button>
            </div>
            <details className="group mt-2.5">
              <summary className="cursor-pointer list-none inline-flex items-center gap-2 text-[0.8125rem] font-semibold text-muted hover:text-ink [&::-webkit-details-marker]:hidden">
                <span aria-hidden="true" className="w-[0.45rem] h-[0.45rem] border-r-[1.6px] border-b-[1.6px] border-current -rotate-45 transition-transform group-open:rotate-45" />
                More options
              </summary>
              <div className="flex flex-wrap gap-2 items-center mt-2.5">
              <button
                type="button"
                className={BTN_GHOST}
                disabled={planning}
                onClick={handlePreviewPlan}
              >
                {planning ? "Planning…" : "Preview scene plan"}
              </button>
              <button
                type="button"
                className={BTN_GHOST}
                disabled={validatingPlan}
                onClick={async () => {
                  setValidatingPlan(true);
                  try {
                    const resp = await fetch("/api/video/plan", {
                      method: "POST",
                      credentials: "same-origin",
                      headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({
                        prompt,
                        target_platform: selectedPlatformRef.current,
                        video_mode: selectedStyle,
                        animation_style: selectedStyle === "animated" ? animationStyle : "",
                        duration: Number(durationSelect === "custom" ? customDuration : durationSelect) || 40,
                        aspect_ratio: aspectRatio || "9:16",
                        language: language || "en",
                        follow_script_exactly: followScriptExactly,
                        brand_choice: brandChoice,
                        add_highlight_chips: addHighlightChips,
                      }),
                    });
                    const data = await resp.json();
                    if (data && data.ok) setValidatedPlan(data.plan);
                  } catch {
                    setBanner({ message: "Could not validate production plan.", kind: "error" });
                  } finally {
                    setValidatingPlan(false);
                  }
                }}
              >
                {validatingPlan ? "Validating…" : "Validate plan"}
              </button>
            </div>
            <div className="mt-2.5 flex flex-wrap items-center gap-4 text-xs text-ink">
              <label className="inline-flex items-center gap-2 cursor-pointer font-semibold">
                <input
                  type="checkbox"
                  checked={followScriptExactly}
                  onChange={(e) => setFollowScriptExactly(e.target.checked)}
                />
                <span>Follow my script exactly (Strict mode when script detected)</span>
              </label>
              <label className="inline-flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={addHighlightChips}
                  onChange={(e) => setAddHighlightChips(e.target.checked)}
                />
                <span>Add highlight chips</span>
              </label>
            </div>
            </details>
            {validatedPlan && (
              <div
                id="planValidationBox"
                className="mt-3 py-3 px-4 rounded-[10px] bg-surface-2 border border-line text-[0.8125rem] space-y-2"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className={statusPillClass(validatedPlan.mode === "strict" ? "ok" : "")}>
                    Mode: {validatedPlan.mode === "strict" ? "Strict" : "Creative"}
                  </span>
                  <strong>
                    {validatedPlan.validation?.scenes_found ?? validatedPlan.scenes?.length ?? 0} scenes
                  </strong>
                  <span>· {validatedPlan.validation?.duration_seconds ?? validatedPlan.total_seconds ?? 0}s</span>
                  {validatedPlan.validation?.total_voiceover_words > 0 && (
                    <span>
                      · {validatedPlan.validation.total_voiceover_words} words ({validatedPlan.validation.words_per_second} w/s)
                    </span>
                  )}
                </div>
                {validatedPlan.validation?.brand_conflict && (
                  <div className="rounded-lg border border-amber-300 bg-amber-50/90 p-3 text-xs text-amber-950 space-y-2">
                    <div className="font-semibold">{validatedPlan.validation.brand_conflict.message}</div>
                    <div className="flex flex-wrap gap-2">
                      {(validatedPlan.validation.brand_conflict.choices || []).map((ch) => (
                        <button
                          key={ch.id}
                          type="button"
                          onClick={() => {
                            if (ch.id === "cancel") {
                              setValidatedPlan(null);
                              return;
                            }
                            setBrandChoice(ch.id);
                          }}
                          className={`rounded-md border px-2.5 py-1 font-semibold ${
                            brandChoice === ch.id
                              ? "border-amber-700 bg-amber-700 text-white"
                              : "border-amber-300 bg-white text-amber-950"
                          }`}
                        >
                          {ch.label}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {(validatedPlan.validation?.missing_fields?.length > 0 ||
                  validatedPlan.validation?.warnings?.length > 0 ||
                  validatedPlan.warnings?.length > 0) && (
                  <ul className="list-disc pl-5 text-amber-700">
                    {(validatedPlan.validation?.missing_fields || []).map((m, i) => (
                      <li key={`mf-${i}`}>{m}</li>
                    ))}
                    {(validatedPlan.validation?.warnings || validatedPlan.warnings || []).map((w, i) => (
                      <li key={`w-${i}`}>{w}</li>
                    ))}
                  </ul>
                )}
                {validatedPlan.scenes?.length > 0 && (
                  <div className="grid gap-1 pt-1">
                    {validatedPlan.scenes.map((sc, i) => (
                      <div key={i} className="text-xs text-muted flex flex-wrap gap-2">
                        <strong className="text-ink">Scene {sc.index || i + 1}</strong>
                        <span>({sc.start ?? 0}s–{sc.end ?? 5}s)</span>
                        {sc.placement && (
                          <span className="rounded bg-surface px-1.5 py-0.5 border border-line">
                            Subtitles: {sc.placement.subtitle} · Title: {sc.placement.title}
                          </span>
                        )}
                      </div>
                    ))}
                  </div>
                )}
                {validatedPlan.validation_checks?.length > 0 && (
                  <div className="flex flex-wrap gap-1.5" id="planChecksList">
                    {validatedPlan.validation_checks.map((c, i) => (
                      <span
                        key={i}
                        className={`px-2 py-0.5 rounded-full text-xs border ${
                          c.status === "PASS"
                            ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                            : c.status === "FAIL"
                              ? "bg-rose-50 border-rose-200 text-rose-800"
                              : "bg-amber-50 border-amber-200 text-amber-800"
                        }`}
                        title={c.message}
                      >
                        {c.check}: {c.status}
                      </span>
                    ))}
                  </div>
                )}
                {validatedPlan.scenes?.length > 0 && (
                  <ol className="space-y-1 pl-4 list-decimal text-[0.78rem]" id="planScenesList">
                    {validatedPlan.scenes.map((sc) => (
                      <li key={sc.scene_id}>
                        <strong>
                          {sc.scene_id} ({sc.start_time}s–{sc.end_time}s, {sc.duration}s)
                        </strong>
                        : {sc.visual_description}
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            )}
            {planBox && (
              <div
                id="aiPlanBox"
                className="mt-4 py-3.5 px-4 rounded-[10px] bg-brand-soft border border-brand-line"
              >
                <strong className="text-[0.8125rem] text-brand-text">Scene plan</strong>
                {planBox.trendNote && (
                  <p className={`${HINT_CLS} mt-1 mb-2`}>{planBox.trendNote}</p>
                )}
                <div className={`${HINT_CLS} grid gap-1.5`}>
                  {planBox.scenes.map((s) => (
                    <div key={s.index} className="py-1.5 pl-3 border-l-2 border-l-accent">
                      <strong>
                        Scene {s.index} ({s.duration_seconds} s):
                      </strong>{" "}
                      {s.on_screen_text}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          <div className={STEP_RAIL_CARD}>
            <p className={STEP_TITLE_CLS}>
              <span className={STEP_NUM_CLS}>2</span>Choose a style
            </p>
            {freeMode && planAllowsPaid && (
              <p className="m-0 mb-3 py-2.5 px-3 rounded-lg bg-accent-soft text-accent-text text-[0.8125rem]">
                Free mode is on, so every style below is made by the built-in engine at no cost: stock footage,
                a 3D presenter and 3D characters. AI models (real people, a lip-synced human presenter and modern 3D
                animation, which use credits) appear here when your administrator turns free mode off
                (VIDEO_FREE_MODE=0 with a fal.ai key).
              </p>
            )}
            <div className="grid grid-cols-2 max-[720px]:grid-cols-1 gap-2.5" id="styleCards">
              <button
                type="button"
                className={styleCardClass(selectedStyle === "realistic", !realisticReady)}
                disabled={!realisticReady}
                aria-disabled={!realisticReady}
                aria-pressed={selectedStyle === "realistic"}
                title={realisticReady ? "" : "Realistic AI video isn't set up on this server yet."}
                onClick={() => handleSelectStyle("realistic")}
              >
                <UiIcon
                  name="realistic"
                  size={22}
                  className={styleIconBox(selectedStyle === "realistic")}
                />
                <span
                  aria-hidden="true"
                  className={`absolute top-3.5 right-3.5 w-4 h-4 rounded-full bg-surface ${
                    selectedStyle === "realistic"
                      ? "border-[5px] border-accent-strong"
                      : "border-[1.5px] border-line-strong"
                  }`}
                />
                <strong
                  className={`pr-5 text-[0.9375rem] ${
                    selectedStyle === "realistic" ? "text-brand-text" : ""
                  }`}
                >
                  Realistic Video
                </strong>
                <CostPill paid={videoCostKind("realistic") !== "free"} />
                <span className={HINT_CLS}>
                  {videoCostKind("realistic") === "free"
                    ? "Real moving footage (yours or stock) cut every few seconds, with voiceover, captions and your logo."
                    : "Every scene generated by AI video, with headline overlays, your logo and voiceover."}
                </span>
              </button>

              {PRESENTER_ENABLED && (
              <button
                type="button"
                className={styleCardClass(selectedStyle === "talking_avatar", !presenterReady)}
                disabled={!presenterReady}
                aria-disabled={!presenterReady}
                aria-pressed={selectedStyle === "talking_avatar"}
                title={
                  presenterReady
                    ? ""
                    : "Needs the AI presenter service (fal.ai), which isn't set up on this server yet."
                }
                onClick={() => handleSelectStyle("talking_avatar")}
              >
                <UiIcon
                  name="presenter"
                  size={22}
                  className={styleIconBox(selectedStyle === "talking_avatar")}
                />
                <span
                  aria-hidden="true"
                  className={`absolute top-3.5 right-3.5 w-4 h-4 rounded-full bg-surface ${
                    selectedStyle === "talking_avatar"
                      ? "border-[5px] border-accent-strong"
                      : "border-[1.5px] border-line-strong"
                  }`}
                />
                <strong
                  className={`pr-5 text-[0.9375rem] ${
                    selectedStyle === "talking_avatar" ? "text-brand-text" : ""
                  }`}
                >
                  Talking presenter
                </strong>
                <CostPill paid={!freeMode && presenterReady} />
                <span className={HINT_CLS}>
                  {freeMode
                    ? "A 3D character presents your script with lip sync and gestures. Free."
                    : "A presenter speaks to camera with lip sync and natural gestures. Takes 3 to 5 minutes."}
                </span>
                {!presenterReady && (
                  <span className="text-[0.8125rem] leading-normal text-warn font-medium">
                    Not available on this server yet.
                  </span>
                )}
              </button>
              )}

              <button
                type="button"
                className={styleCardClass(selectedStyle === "animated", false)}
                aria-pressed={selectedStyle === "animated"}
                onClick={() => handleSelectStyle("animated")}
              >
                <UiIcon
                  name="animated"
                  size={22}
                  className={styleIconBox(selectedStyle === "animated")}
                />
                <span
                  aria-hidden="true"
                  className={`absolute top-3.5 right-3.5 w-4 h-4 rounded-full bg-surface ${
                    selectedStyle === "animated"
                      ? "border-[5px] border-accent-strong"
                      : "border-[1.5px] border-line-strong"
                  }`}
                />
                <strong
                  className={`pr-5 text-[0.9375rem] ${
                    selectedStyle === "animated" ? "text-brand-text" : ""
                  }`}
                >
                  Animated Video
                </strong>
                <CostPill paid={videoCostKind("animated") !== "free"} />
                <span className={HINT_CLS}>
                  {videoCostKind("animated") !== "free"
                    ? "Modern 3D animated characters with real body language, a moving camera and scene transitions."
                    : "A talking 2D or 3D character in moving scenes, built on this server."}
                </span>
              </button>

            </div>
            {!freeMode && (falVideoReady || openaiVideoReady) && planAllowsPaid && selectedStyle === "realistic" && (
              <div className="mt-3 rounded-xl border border-line bg-surface p-3.5">
                <p className="m-0 mb-2 text-[0.875rem] font-semibold">Footage type</p>
                <div className="grid gap-2 sm:grid-cols-2" role="radiogroup">
                  {[
                    { id: "free", title: "Stock and your clips", hint: "Licensed stock video matched to your business, your post picture or your own clips. Free. Every clip's source is listed with the video.", paid: false },
                    { id: "ai", title: "AI generated scenes", hint: "Every scene created by an AI video model. Uses credits.", paid: true },
                  ].map((o) => (
                    <button
                      key={o.id}
                      type="button"
                      role="radio"
                      aria-checked={realisticEngine === o.id}
                      onClick={() => {
                        setRealisticEngine(o.id);
                        refreshEstimate({ engine: o.id });
                      }}
                      className={`text-left flex flex-col gap-1 rounded-lg border p-3 transition-colors ${
                        realisticEngine === o.id
                          ? "border-accent-strong bg-accent-soft shadow-[inset_0_0_0_1px_var(--accent-strong)]"
                          : "border-line bg-surface hover:border-line-strong"
                      }`}
                    >
                      <span className="flex items-center justify-between gap-2">
                        <strong className="text-[0.875rem]">{o.title}</strong>
                        <CostPill paid={o.paid} />
                      </span>
                      <span className={HINT_CLS}>{o.hint}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}
            {!freeMode && falVideoReady && (selectedStyle === "animated" || selectedStyle === "talking_avatar") && (
              <div className="mt-3 rounded-xl border border-line bg-surface p-3.5">
                <p className="m-0 mb-2 text-[0.875rem] font-semibold">
                  {selectedStyle === "animated" ? "Character look" : "Presenter look"}
                </p>
                <div className="grid gap-2 sm:grid-cols-2" role="radiogroup">
                  {(selectedStyle === "animated"
                    ? [
                        { id: "modern3d", title: "Modern 3D animation", hint: "AI animated film look: expressive characters, body language, moving camera.", paid: true },
                        { id: "classic", title: "Classic character", hint: "Simple 2D or 3D character made on this server.", paid: false },
                      ]
                    : [
                        { id: "classic", title: "Real person", hint: "A photoreal presenter with lip sync.", paid: true },
                        { id: "modern3d", title: "3D animated presenter", hint: "A stylised 3D character with lip sync and gestures.", paid: true },
                      ]
                  ).map((o) => (
                    <button
                      key={o.id}
                      type="button"
                      role="radio"
                      aria-checked={aiLook === o.id}
                      onClick={() => {
                        setAiLook(o.id);
                        refreshEstimate({ look: o.id });
                      }}
                      className={`text-left flex flex-col gap-1 rounded-lg border p-3 transition-colors ${
                        aiLook === o.id
                          ? "border-accent-strong bg-accent-soft shadow-[inset_0_0_0_1px_var(--accent-strong)]"
                          : "border-line bg-surface hover:border-line-strong"
                      }`}
                    >
                      <span className="flex items-center justify-between gap-2">
                        <strong className="text-[0.875rem]">{o.title}</strong>
                        <CostPill paid={o.paid} />
                      </span>
                      <span className={HINT_CLS}>{o.hint}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {costKind === "fal" && QUALITY_OPTIONS[selectedStyle] && (
              <div className="mt-3 rounded-xl border border-line bg-surface p-3.5">
                <div className="flex flex-wrap items-baseline justify-between gap-2 mb-2">
                  <p className="m-0 text-[0.875rem] font-semibold">Quality and credits</p>
                  {creditInfo && creditInfo.enabled && !creditInfo.exempt && (
                    <span className="text-[0.8125rem] text-muted tabular-nums">You have {creditInfo.available} credits</span>
                  )}
                </div>
                <div className="grid gap-2 grid-cols-2 lg:grid-cols-4" role="radiogroup" aria-label="Quality">
                  {QUALITY_OPTIONS[selectedStyle]
                    .filter((o) => !creditInfo || !creditInfo.usd_per_second || creditInfo.usd_per_second[o.id] !== undefined)
                    .map((o) => {
                      const secs = Number(resolvedDurationValue(durationSelect, customDuration) || 15);
                      const rate = Number(creditInfo?.usd_per_second?.[o.id] || 0);
                      const active = falModel === o.id;
                      const cr = active && estimateCredits ? estimateCredits : creditsForUsd(rate * secs, creditInfo);
                      const tooMuch =
                        creditInfo && creditInfo.enabled && !creditInfo.exempt && cr > Number(creditInfo.available || 0);
                      return (
                        <button
                          key={o.id}
                          type="button"
                          role="radio"
                          aria-checked={active}
                          onClick={() => {
                            setFalModel(o.id);
                            if (o.id === VEO_DIALOGUE_MODEL && voiceover === "none" && voReady) setVoiceover("en");
                            refreshEstimate({ modelId: o.id });
                          }}
                          className={`text-left flex flex-col gap-1 rounded-lg border p-3 transition-colors ${
                            active
                              ? "border-accent-strong bg-accent-soft shadow-[inset_0_0_0_1px_var(--accent-strong)]"
                              : "border-line bg-surface hover:border-line-strong"
                          }`}
                        >
                          <strong className="text-[0.875rem]">{o.title}</strong>
                          <span className={`text-[0.8125rem] font-semibold tabular-nums ${tooMuch ? "text-danger" : "text-ink-2"}`}>
                            {cr ? (active && estimateCredits ? `≈ ${cr} credits` : `from ≈ ${cr} credits`) : "Credits shown below"}
                          </span>
                          <span className={HINT_CLS}>{o.hint}</span>
                        </button>
                      );
                    })}
                </div>
                {selectedStyle === "realistic" && (
                  <label className="mt-3 grid gap-1">
                    <span className="text-[0.8125rem] font-semibold text-ink-2">AI model</span>
                    <select value={aiModel} onChange={(e) => setAiModel(e.target.value)}>
                      {AI_MODEL_OPTIONS.map((o) => (
                        <option key={o.id} value={o.id}>{o.label}</option>
                      ))}
                    </select>
                    <span className={HINT_CLS}>
                      Made from Higgsfield plan credits first; if that model is not available the scene falls back to fal.ai.
                    </span>
                  </label>
                )}
              </div>
            )}

            {PROMO_STYLES_ENABLED && (
            <details className="group mt-3" open={selectedStyle === "glass_promo" || selectedStyle === "commercial_3d"}>
              <summary className="cursor-pointer list-none inline-flex items-center gap-2 text-[0.8125rem] font-semibold text-muted hover:text-ink [&::-webkit-details-marker]:hidden">
                <span aria-hidden="true" className="w-[0.45rem] h-[0.45rem] border-r-[1.6px] border-b-[1.6px] border-current -rotate-45 transition-transform group-open:rotate-45" />
                More styles (Glass promo, Commercial 3D)
              </summary>
              <div className="grid grid-cols-2 max-[720px]:grid-cols-1 gap-3 mt-3">
              <button
                type="button"
                id="styleCardGlassPromo"
                className={styleCardClass(selectedStyle === "glass_promo", false)}
                aria-pressed={selectedStyle === "glass_promo"}
                onClick={() => handleSelectStyle("glass_promo")}
              >
                <UiIcon
                  name="realistic"
                  size={22}
                  className={styleIconBox(selectedStyle === "glass_promo")}
                />
                <span
                  aria-hidden="true"
                  className={`absolute top-3.5 right-3.5 w-4 h-4 rounded-full bg-surface ${
                    selectedStyle === "glass_promo"
                      ? "border-[5px] border-accent-strong"
                      : "border-[1.5px] border-line-strong"
                  }`}
                />
                <strong
                  className={`pr-5 text-[0.9375rem] ${
                    selectedStyle === "glass_promo" ? "text-brand-text" : ""
                  }`}
                >
                  Glass Promo
                </strong>
                <CostPill paid={false} />
                <span className={HINT_CLS}>
                  Dark-teal frosted glassmorphism cards with 01–02–03 stepper, logo end card, voiceover and subtitles.
                </span>
              </button>

              <button
                type="button"
                id="styleCardCommercial3D"
                className={styleCardClass(selectedStyle === "commercial_3d", false)}
                aria-pressed={selectedStyle === "commercial_3d"}
                onClick={() => handleSelectStyle("commercial_3d")}
              >
                <UiIcon
                  name="animated"
                  size={22}
                  className={styleIconBox(selectedStyle === "commercial_3d")}
                />
                <span
                  aria-hidden="true"
                  className={`absolute top-3.5 right-3.5 w-4 h-4 rounded-full bg-surface ${
                    selectedStyle === "commercial_3d"
                      ? "border-[5px] border-accent-strong"
                      : "border-[1.5px] border-line-strong"
                  }`}
                />
                <strong
                  className={`pr-5 text-[0.9375rem] ${
                    selectedStyle === "commercial_3d" ? "text-brand-text" : ""
                  }`}
                >
                  Commercial 3D
                </strong>
                <CostPill paid={false} />
                <span className={HINT_CLS}>
                  4-beat storyboard with 3D scenes, glassmorphism KPI cards, brand end card, voiceover and subtitles.
                </span>
              </button>
              </div>
            </details>
            )}

            {PRESENTER_ENABLED && !freeMode && falVideoReady && (selectedStyle === "talking_avatar" || (selectedStyle === "realistic" && realisticEngine === "ai")) && (
              <fieldset className="mt-4 grid gap-2 border-0 p-0 m-0">
                <legend className="text-[0.8125rem] font-semibold text-ink-2 mb-1.5">Who speaks in the video?</legend>
                <div className={`grid ${PRESENTER_ENABLED ? "grid-cols-3" : "grid-cols-1"} max-[860px]:grid-cols-1 gap-2.5`}>
                  {[
                    {
                      key: "presenter",
                      title: "A presenter (lip-sync)",
                      hint: "One person talks to camera with real lip sync and natural gestures, in a setting that fits your topic, cut with B-roll.",
                      tag: "Recommended",
                      active: selectedStyle === "talking_avatar",
                      pick: () => handleSelectStyle("talking_avatar"),
                      disabled: !presenterReady,
                    },
                    {
                      key: "dialogue",
                      title: "People in scenes (lip-sync)",
                      hint: "Your cast speak the script on camera in every scene, with real voices.",
                      tag: "Premium",
                      active: selectedStyle === "realistic" && falModel === VEO_DIALOGUE_MODEL,
                      pick: () => {
                        if (selectedStyle !== "realistic") handleSelectStyle("realistic");
                        setFalModel(VEO_DIALOGUE_MODEL);
                        if (voiceover === "none" && voReady) setVoiceover("en");
                        refreshEstimate({ style: "realistic", modelId: VEO_DIALOGUE_MODEL });
                      },
                      disabled: !realisticReady,
                    },
                    {
                      key: "narrator",
                      title: "Cinematic scenes + narrator",
                      hint: "Realistic people in motion with a voiceover, no lip sync.",
                      tag: "Budget",
                      active: selectedStyle === "realistic" && falModel !== VEO_DIALOGUE_MODEL,
                      pick: () => {
                        if (selectedStyle !== "realistic") handleSelectStyle("realistic");
                        setFalModel(DEFAULT_SCENE_MODEL);
                        refreshEstimate({ style: "realistic", modelId: DEFAULT_SCENE_MODEL });
                      },
                      disabled: !realisticReady,
                    },
                  ].filter((o) => PRESENTER_ENABLED || (o.key !== "presenter" && o.key !== "dialogue")).map((o) => (
                    <button
                      key={o.key}
                      type="button"
                      disabled={o.disabled}
                      aria-pressed={o.active}
                      onClick={o.pick}
                      className={`text-left rounded-[12px] border p-3 grid gap-1 transition-colors disabled:opacity-50 ${
                        o.active
                          ? "border-accent-strong bg-brand-soft shadow-[0_0_0_3px_var(--focus-ring)]"
                          : "border-line bg-surface hover:border-line-strong"
                      }`}
                    >
                      <span className="flex items-center justify-between gap-2">
                        <strong className="text-[0.875rem]">{o.title}</strong>
                        <span className="text-[0.6875rem] font-semibold uppercase tracking-wide text-brand-text">{o.tag}</span>
                      </span>
                      <span className={HINT_CLS}>{o.hint}</span>
                    </button>
                  ))}
                </div>
                {selectedStyle === "realistic" && falModel === VEO_DIALOGUE_MODEL && voiceover === "none" && (
                  <p className={`${HINT_CLS} m-0 text-warn`}>Choose a voiceover language below: the cast speak in that language.</p>
                )}
              </fieldset>
            )}

            <div
              className="grid grid-cols-2 max-[720px]:grid-cols-1 gap-x-4 gap-y-3.5 mt-3.5"
              id="animatedOptions"
              hidden={!(isAnim || showCharacter)}
            >
              <label hidden={!isAnim}>
                Animation style
                <select
                  value={animationStyle}
                  onChange={(e) => {
                    setAnimationStyle(e.target.value);
                    refreshEstimate();
                  }}
                >
                  {animationStylesList.map((s) => (
                    <option key={s.key} value={s.key}>
                      {s.label}
                    </option>
                  ))}
                </select>
              </label>
              <label hidden={!showCharacter}>
                <span>Character</span>
                <select
                  value={cartoonCharacter}
                  onChange={(e) => setCartoonCharacter(e.target.value)}
                >
                  {cartoonCharactersList.map((c) => (
                    <option key={c.key} value={c.key}>
                      {c.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            {selectedStyle === "realistic" && videoCostKind("realistic") === "free" && (
              <FootagePanel value={footageSource} onChange={setFootageSource} />
            )}
            {engine && <p className={`${HINT_CLS} mt-2 mb-0`}>{freeEngineHint}</p>}
            {providerStatusHint && <p className={`${HINT_CLS} mt-3 mb-0`}>{providerStatusHint}</p>}
            {!planAllowsPaid && (
              <p className="mt-3 mb-0 flex gap-2 items-start py-2.5 px-3 rounded-lg bg-accent-soft text-accent-text text-[0.8125rem]">
                <UiIcon name="check" size={16} />
                <span>
                  Your plan makes every style with the free video engine, so no AI credits are used. Real
                  people, the AI talking presenter and modern 3D animation come with the Enterprise plan.
                </span>
              </p>
            )}
          </div>

          <div className={STEP_RAIL_CARD}>
            <p className={STEP_TITLE_CLS}>
              <span className={STEP_NUM_CLS}>3</span>Length and format
            </p>
            <div className="grid grid-cols-2 max-[720px]:grid-cols-1 gap-x-4 gap-y-3.5">
              <label>
                Duration
                <select
                  value={durationSelect}
                  onChange={(e) => handleDurationChange(e.target.value)}
                >
                  <option value="auto">Let AI decide</option>
                  <option value="5">5 seconds</option>
                  <option value="10">10 seconds</option>
                  <option value="15">15 seconds</option>
                  <option value="20">20 seconds</option>
                  <option value="30">30 seconds</option>
                  <option value="40">40 seconds</option>
                  <option value="45">45 seconds</option>
                  <option value="60">60 seconds</option>
                  <option value="custom">Custom (5 to 60 seconds)</option>
                </select>
              </label>
              <label hidden={durationSelect !== "custom"}>
                Custom length in seconds
                <input
                  ref={customDurRef}
                  type="number"
                  min={5}
                  max={60}
                  value={customDuration}
                  onChange={(e) => handleCustomDurationInput(e.target.value)}
                />
              </label>
              <label>
                Format
                <select value={aspectRatio} onChange={(e) => setAspectRatio(e.target.value)}>
                  <option value="9:16">Portrait (9:16)</option>
                  <option value="16:9">Landscape (16:9)</option>
                  <option value="1:1">Square (1:1)</option>
                </select>
              </label>
            </div>
            <p className={`${HINT_CLS} mt-2.5 mb-0`}>{durationHint}</p>
            <p className={`${HINT_CLS} mt-1 mb-0`}>{meta.aspect_hint}</p>
            <button
              type="button"
              className={`${BTN_GHOST} mt-3`}
              disabled={recommendingDur}
              onClick={handleRecommendDuration}
            >
              {recommendingDur ? "Thinking…" : "Recommend a length"}
            </button>
          </div>

          <div className={STEP_RAIL_CARD}>
            <p className={STEP_TITLE_CLS}>
              <span className={STEP_NUM_CLS}>4</span>Language
            </p>
            <div className="grid grid-cols-2 max-[720px]:grid-cols-1 gap-x-4 gap-y-3.5">
              <label>
                Language
                <select value={language} onChange={(e) => setLanguage(e.target.value)}>
                  <option value="en">English</option>
                  <option value="ar">Arabic</option>
                  <option value="both">English and Arabic</option>
                </select>
              </label>
            </div>
            {/* F-30: a new user only picks the language here. Voice, subtitles and music are set automatically
                from it and stay one click away. */}
            <details className="group mt-3">
              <summary className="cursor-pointer list-none inline-flex items-center gap-2 text-[0.8125rem] font-semibold text-muted hover:text-ink [&::-webkit-details-marker]:hidden">
                <span aria-hidden="true" className="w-[0.45rem] h-[0.45rem] border-r-[1.6px] border-b-[1.6px] border-current -rotate-45 transition-transform group-open:rotate-45" />
                Voice, subtitles and music (optional: chosen for you from the language)
              </summary>
            <div className="grid grid-cols-2 max-[720px]:grid-cols-1 gap-x-4 gap-y-3.5 mt-3">
              <label>
                Voiceover
                <select value={voReady ? voiceover : "none"} onChange={(e) => setVoiceover(e.target.value)}>
                  <option value="none">No voiceover</option>
                  <option value="en" disabled={!voReady}>
                    English voiceover
                  </option>
                  <option value="ar" disabled={!voReady}>
                    Arabic voiceover
                  </option>
                </select>
              </label>
              <label>
                Subtitles on the video
                <select value={subtitles} onChange={(e) => setSubtitles(e.target.value)}>
                  <option value="none">Off (no subtitles)</option>
                  <option value="en">English</option>
                  <option value="ar">Arabic</option>
                  <option value="both">English and Arabic</option>
                </select>
              </label>
              <label>
                Background music
                <select value={music} onChange={(e) => setMusic(e.target.value)}>
                  <option value="auto">Auto (fits the content)</option>
                  <option value="none">None</option>
                  {musicTracks.map((t) => (
                    <option key={t.filename} value={t.filename}>
                      {t.label}
                    </option>
                  ))}
                </select>
              </label>
              <details className="group col-span-full">
                <summary className="cursor-pointer list-none inline-flex items-center gap-2 text-[0.8125rem] font-semibold text-muted hover:text-ink [&::-webkit-details-marker]:hidden">
                  <span aria-hidden="true" className="w-[0.45rem] h-[0.45rem] border-r-[1.6px] border-b-[1.6px] border-current -rotate-45 transition-transform group-open:rotate-45" />
                  Voice details (optional: gender, age, personality)
                </summary>
                <div className="grid grid-cols-3 max-[720px]:grid-cols-1 gap-3 mt-3">
              <label>
                Voice gender
                <select value={voiceGender} onChange={(e) => setVoiceGender(e.target.value)}>
                  <option value="auto">Auto (match presenter or content)</option>
                  <option value="male">Male</option>
                  <option value="female">Female</option>
                </select>
              </label>
              <label>
                Voice age
                <select value={presenterAge} onChange={(e) => setPresenterAge(e.target.value)}>
                  <option value="auto">Auto (match presenter or content)</option>
                  <option value="young">Young professional (25 to 35)</option>
                  <option value="middle">Experienced executive (40 to 50)</option>
                  <option value="senior">Senior leader (55 to 65)</option>
                </select>
              </label>
              <label>
                Voice personality
                <select value={voiceStyle} onChange={(e) => setVoiceStyle(e.target.value)}>
                  <option value="auto">Auto (fit the content)</option>
                  <option value="authoritative">Authoritative</option>
                  <option value="professional">Professional</option>
                  <option value="warm">Warm</option>
                  <option value="friendly">Friendly</option>
                  <option value="energetic">Energetic</option>
                  <option value="calm">Calm</option>
                  <option value="premium">Premium</option>
                  <option value="inspiring">Inspiring</option>
                </select>
              </label>
                </div>
              </details>
            </div>
            </details>
            <p className={`${HINT_CLS} mt-3 mb-0`}>
              On Auto, the voice follows the presenter's gender, age and personality. Without a
              presenter, it is picked to suit the content, industry and platform.
            </p>
            {!voReady && (
              <p className={`${HINT_CLS} mt-1 mb-0`}>
                Voiceover is unavailable right now. Videos will still have subtitles and music.
              </p>
            )}

            <details className="group mt-4 border-t border-line pt-3">
              <summary className="cursor-pointer font-semibold text-[0.8125rem] text-ink-2 list-none inline-flex items-center gap-2 py-1 group-open:mb-3 [&::-webkit-details-marker]:hidden">
                <span
                  aria-hidden="true"
                  className="w-[0.45rem] h-[0.45rem] border-r-[1.6px] border-b-[1.6px] border-current -rotate-45 transition-transform duration-150 group-open:rotate-45"
                />
                Advanced Settings
              </summary>
              <div className="grid grid-cols-2 max-[720px]:grid-cols-1 gap-x-4 gap-y-3.5">
                <label className="col-span-full" hidden={!falVideoReady}>
                  AI video model
                  <select
                    value={falModel}
                    onChange={(e) => {
                      const val = e.target.value;
                      setFalModel(val);
                      const isAvatar = AVATAR_MODEL_IDS.includes(val);
                      if (isAvatar && selectedStyle !== "talking_avatar" && presenterReady) {
                        handleSelectStyle("talking_avatar");
                      } else if (!isAvatar && selectedStyle === "talking_avatar") {
                        handleSelectStyle("realistic");
                      } else {
                        refreshEstimate({ modelId: val });
                      }
                    }}
                  >
                    <option value="fal-ai/kling-video/v2.5-turbo/pro/text-to-video">
                      Realistic people with a narrator (Kling 2.5, about $0.35 per 5 s scene)
                    </option>
                    {PRESENTER_ENABLED && (
                    <option value="fal-ai/veo3.1/fast">
                      People speak in scenes with lip sync (Veo 3.1 Fast, about $0.90 per 6 s scene)
                    </option>)}
                    <option value="minimax/h3-max-turbo/text-to-video">
                      Dynamic scenes, budget (about $0.13 to $0.20 per 5 s)
                    </option>
                    {PRESENTER_ENABLED && (
                    <option value="minimax/h3-max/lip-sync/image-to-video">
                      Talking presenter, fast (ready in about 1 minute, about $0.40 per 5 s)
                    </option>)}
                    {PRESENTER_ENABLED && (
                    <option value="fal-ai/bytedance/omnihuman/v1.5">
                      Talking presenter, natural body language and moving background (OmniHuman 2.0, about $0.53 per 5 s) - recommended
                    </option>)}
                    {PRESENTER_ENABLED && (
                    <option value="fal-ai/kling-video/ai-avatar/v2/standard">
                      Talking presenter, budget (Kling Avatar, lip sync and small gestures, about $0.28 per 5 s)
                    </option>)}
                    {PRESENTER_ENABLED && (
                    <option value="fal-ai/kling-video/ai-avatar/v2/pro">
                      Talking presenter, most realistic (about $0.58 per 5 s)
                    </option>)}
                    <option value="fal-ai/ltx-video">Low-cost test draft</option>
                  </select>
                </label>
                <label hidden={!falVideoReady}>
                  Quality
                  <select
                    value={falRes}
                    onChange={(e) => {
                      setFalRes(e.target.value);
                      refreshEstimate({ resVal: e.target.value });
                    }}
                  >
                    <option value="480P">480p (lowest cost)</option>
                    <option value="768P">720p (balanced)</option>
                    {(falModel.startsWith("fal-ai/kling-video/v2.5") || falModel === "fal-ai/veo3.1/fast") && (
                      <option value="1080P">1080p (sharpest)</option>
                    )}
                  </select>
                </label>
                <label>
                  Subtitle size
                  <input
                    type="number"
                    min={14}
                    max={36}
                    value={subtitleSize}
                    onChange={(e) => setSubtitleSize(e.target.value)}
                  />
                </label>
                <label>
                  Subtitle position
                  <select value={subtitlePos} onChange={(e) => setSubtitlePos(e.target.value)}>
                    <option value="bottom">Bottom</option>
                    <option value="top">Top</option>
                    <option value="center">Center</option>
                  </select>
                </label>
                <label>
                  Music volume
                  <input
                    type="number"
                    min={0.05}
                    max={0.8}
                    step={0.05}
                    value={musicVolume}
                    onChange={(e) => setMusicVolume(e.target.value)}
                  />
                </label>
              </div>
            </details>
          </div>

          <div
            className={`${STEP_RAIL_CARD} border-accent-line border-t-4 border-t-accent shadow-pop`}
          >
            <p className={STEP_TITLE_CLS}>
              <span className={STEP_NUM_CLS}>5</span>Review cost and generate
            </p>
            <div
              ref={costWrapRef}
              id="costApproveWrap"
              className="m-0 mb-4 py-4 px-4.5 rounded-[10px] bg-brand-soft border border-brand-line border-l-4 border-l-brand"
              hidden={!readinessLoaded || costKind === "free"}
            >
              <p
                className={`m-0 mb-3.5 text-[0.9375rem] leading-normal tabular-nums ${
                  estimateState === "error" ? "text-danger" : "text-ink"
                }`}
                aria-live="polite"
              >
                {estimateMeta}
              </p>
              <label
                className={`${CHECKLINE_CLS} py-3 px-3.5 rounded-lg border transition-colors ${
                  estimateState !== "ok"
                    ? "cursor-not-allowed bg-surface border-brand-line [&_span]:text-muted"
                    : costApproved
                      ? "cursor-pointer border-accent-strong bg-accent-soft shadow-[inset_0_0_0_1px_var(--accent-strong)]"
                      : "cursor-pointer bg-surface border-brand-line"
                }`}
              >
                <input
                  ref={costApproveRef}
                  type="checkbox"
                  checked={costApproved}
                  disabled={estimateState !== "ok"}
                  onChange={(e) => setCostApproved(e.target.checked)}
                />
                <span>I approve the credits for this video.</span>
              </label>
              {needMoreCredits > 0 && (
                <div className="mt-3 grid gap-2">
                  {!creditAsk.open ? (
                    <button
                      type="button"
                      className={`${BTN_GHOST} w-fit`}
                      onClick={() =>
                        setCreditAsk((c) => ({ ...c, open: true, amount: String(Math.max(needMoreCredits, 20)), msg: null }))
                      }
                    >
                      Ask my admin for more credits
                    </button>
                  ) : (
                    <div className="grid gap-2 sm:grid-cols-[8rem_1fr_auto] items-end">
                      <label className="text-[0.8125rem]">
                        Credits
                        <input
                          type="number"
                          min={1}
                          value={creditAsk.amount}
                          onChange={(e) => setCreditAsk((c) => ({ ...c, amount: e.target.value }))}
                        />
                      </label>
                      <label className="text-[0.8125rem]">
                        Note (optional)
                        <input
                          type="text"
                          value={creditAsk.note}
                          placeholder="e.g. Eid campaign videos"
                          onChange={(e) => setCreditAsk((c) => ({ ...c, note: e.target.value }))}
                        />
                      </label>
                      <button
                        type="button"
                        className={BTN_PRIMARY}
                        disabled={creditAsk.busy}
                        onClick={async () => {
                          setCreditAsk((c) => ({ ...c, busy: true, msg: null }));
                          const { resp, data: d, ok } = await apiPost("/api/me/credit-request", {
                            amount: Number(creditAsk.amount || 0),
                            note: creditAsk.note,
                          });
                          setCreditAsk((c) => ({
                            ...c,
                            busy: false,
                            open: !ok,
                            msg: ok
                              ? { ok: true, text: "Request sent. You'll get a notification when your admin adds the credits." }
                              : { ok: false, text: apiError(resp, d, "The request couldn't be sent.") },
                          }));
                        }}
                      >
                        Send request
                      </button>
                    </div>
                  )}
                  {creditAsk.msg && (
                    <p className={`m-0 text-[0.8125rem] ${creditAsk.msg.ok ? "text-accent-text" : "text-danger"}`}>
                      {creditAsk.msg.text}
                    </p>
                  )}
                </div>
              )}
            </div>
            <p
              className="m-0 mb-4 flex gap-2 items-center py-2.5 px-3 rounded-lg bg-accent-soft text-accent-text font-semibold text-[0.8125rem]"
              hidden={!readinessLoaded || costKind !== "free"}
            >
              <UiIcon name="check" size={16} />
              This video doesn't use paid AI credits, so no approval is needed.
            </p>
            <StoryboardPanel
              board={board}
              setBoard={setBoard}
              request={boardRequest}
              busy={videoSubmitting}
              onApprove={(approved) => {
                approvedBoardRef.current = approved;
                document.getElementById("submitVideoBtn")?.closest("form")?.requestSubmit();
              }}
              onRewrite={() => {
                setBoard(null);
                approvedBoardRef.current = null;
                setTimeout(() => document.getElementById("submitVideoBtn")?.closest("form")?.requestSubmit(), 0);
              }}
            />
            <button
              type="submit"
              id="submitVideoBtn"
              className={`${BTN_PRIMARY} w-full min-h-12 text-[1.0625rem]`}
              disabled={videoSubmitting || !readinessLoaded}
            >
              {submitText}
            </button>
          </div>
        </form>
      </section>

      <section
        className="sticky top-6 max-[1100px]:static min-[1101px]:max-h-[calc(100vh-3rem)] min-[1101px]:overflow-y-auto min-[1101px]:overscroll-contain min-[1101px]:rounded-[14px] scrollbar-thin"
        aria-label="Video preview"
      >
        <article className={CARD_CLS}>
          <header className="py-4 px-4.5 flex gap-3 items-center border-b border-brand-line bg-linear-to-b from-brand-soft to-surface">
            <span
              className="w-10 h-10 rounded-full grid place-items-center shrink-0 bg-brand text-brand-ink font-display font-semibold shadow-[0_0_0_2px_var(--surface),0_0_0_4px_var(--accent)]"
              aria-hidden="true"
            >
              {(company?.company_name || "P").slice(0, 1)}
            </span>
            <div className="min-w-0">
              <strong className="block text-[0.9375rem]">
                {activeJob ? `Video #${activeJob.id}` : company?.company_name}
              </strong>
              <span className="block text-muted text-[0.8125rem]">
                {activeJob
                  ? `${jobMeta.display_name} · ${isAnimJob ? jobAnimLabel : jobStyleLabel}`
                  : `${meta.display_name} video`}
              </span>
            </div>
          </header>

          <div
            id="previewStage"
            className="p-4 grid place-items-center bg-[radial-gradient(80%_60%_at_50%_0%,var(--accent-glow),transparent_70%),linear-gradient(180deg,var(--brand-deep),var(--brand-deep-3))]"
            data-aspect={aspectRatio}
          >
            {primaryAsset ? (
              <video
                key={primaryAsset.media_url}
                className="w-full max-h-[min(560px,70vh)] object-contain rounded-md bg-monitor block"
                controls
                playsInline
                src={primaryAsset.media_url}
              />
            ) : (
              <div
                className={`${monitorMissingBoxCls} grid place-items-center content-center gap-3 text-side-muted border border-dashed border-side-line rounded-lg p-6 text-center text-[0.8125rem] bg-white/4`}
              >
                {activeJob
                  ? "Your video is being made. The preview appears here when it is ready."
                  : "Your video preview appears here."}
              </div>
            )}
          </div>

          {activeJob && (
            <div id="progressPanel" className="py-4 px-4.5">
              <div className="flex items-center justify-between gap-3">
                <strong>Progress</strong>
                <p id="activeJobStatus" className={statusPillClass(jobTone)} role="status">
                  {statusLabel(activeJob.status)}
                </p>
              </div>
              <ol className="list-none grid gap-0 mt-3.5 mb-2 p-0" id="progressSteps">
                {PROGRESS_STEPS.map((label, idx) => {
                  const isDone = jobDone || idx < progressStage;
                  const isActive = jobRunning && idx === progressStage;
                  return (
                    <li
                      key={idx}
                      className={`relative flex items-center gap-3 min-h-8.5 py-1 text-[0.8125rem] ${
                        isActive
                          ? "text-brand-text font-semibold"
                          : isDone
                            ? "text-ink-2"
                            : "text-muted"
                      }`}
                    >
                      {idx > 0 && (
                        <span
                          aria-hidden="true"
                          className={`absolute left-2 bottom-[calc(50%+0.5625rem)] h-[calc(100%-1.125rem)] w-0.5 ${
                            isDone || isActive ? "bg-accent-strong" : "bg-line"
                          }`}
                        />
                      )}
                      <span
                        aria-hidden="true"
                        className={`relative z-1 w-4.5 h-4.5 rounded-full shrink-0 border-2 grid place-items-center ${
                          isDone
                            ? "border-accent-strong bg-accent-strong text-accent-ink"
                            : isActive
                              ? "border-accent-strong bg-surface progress-active shadow-[inset_0_0_0_3px_var(--surface),inset_0_0_0_9px_var(--accent-strong),0_0_0_4px_var(--accent-soft)]"
                              : "border-line-strong bg-surface"
                        }`}
                      >
                        {isDone && <UiIcon name="check" size={11} />}
                      </span>
                      <span>{label}</span>
                    </li>
                  );
                })}
              </ol>
              {!TERMINAL_STATUSES.includes(activeJob.status) && (
                <button
                  type="button"
                  className={BTN_GHOST}
                  disabled={cancelling || activeJob.status === "CANCEL_REQUESTED"}
                  onClick={handleCancelJob}
                >
                  {cancelling || activeJob.status === "CANCEL_REQUESTED"
                    ? "Cancelling…"
                    : "Cancel"}
                </button>
              )}
            </div>
          )}

          {primaryAsset && (
            <div id="resultMetaPanel" className="py-4 px-4.5">
              <p className="m-0 mb-3.5 text-[0.8125rem] text-muted whitespace-pre-line">
                {jobInfoText}
              </p>
              {(activeJob?.settings?.footage_sources || []).length > 0 && (
                <details className="mb-3.5 text-[0.8125rem]">
                  <summary className="cursor-pointer font-semibold">Where each clip comes from</summary>
                  <ul className="m-0 mt-1.5 pl-4 grid gap-1">
                    {activeJob.settings.footage_sources.map((f, i) => (
                      <li key={`${f.scene}-${i}`}>
                        <strong>{f.scene}</strong>: {f.source}
                        {f.credit ? ` (${f.credit})` : ""}. <span className="text-muted">{f.licence}</span>
                      </li>
                    ))}
                  </ul>
                </details>
              )}
              <div className="flex flex-wrap gap-2 items-center">
                <a href={`${primaryAsset.media_url}?download=1`} className={BTN_PRIMARY}>
                  Download MP4
                </a>
                <button
                  type="button"
                  className={BTN_GHOST}
                  onClick={() => {
                    promptRef.current?.focus();
                    promptRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
                  }}
                >
                  Change and regenerate
                </button>
              </div>

              <div className="mt-4 border-t border-line pt-4 grid gap-2">
                <label className="mt-1">
                  Caption and hashtags
                  <textarea dir="auto"
                    rows={4}
                    maxLength={3000}
                    placeholder={activeJob && activeJob.status !== "COMPLETED" ? "Your caption is being written from the finished video..." : "Caption for this platform"}
                    value={publishCaption}
                    onChange={(e) => {
                      lastAutoCaptionRef.current = "";
                      setPublishCaption(e.target.value);
                    }}
                  />
                </label>
                <div className="flex flex-wrap gap-2 items-center mt-1.5">
                  <button
                    type="button"
                    className={BTN_GHOST}
                    disabled={loadingCaptions}
                    onClick={async () => {
                      setLoadingCaptions(true);
                      try {
                        const { ok, data } = await apiPost("/api/video/captions", {
                          prompt,
                          job_id: activeJob?.status === "COMPLETED" ? activeJob.id : null,
                          platform: selectedPlatformRef.current || "facebook_page",
                          language,
                          script_plan: lastPlanRef.current?.script_plan || null,
                        });
                        if (ok && data?.variants?.length) {
                          setCaptionVariants(data.variants);
                          setPublishCaption(data.variants[0].caption);
                        }
                      } finally {
                        setLoadingCaptions(false);
                      }
                    }}
                  >
                    {loadingCaptions ? "Writing captions…" : "Generate 3 caption variants"}
                  </button>
                  {activeJob?.id && (
                    <button
                      type="button"
                      className={BTN_GHOST}
                      disabled={loadingQa}
                      onClick={async () => {
                        setLoadingQa(true);
                        try {
                          const { ok, data } = await apiPost(`/api/video/jobs/${activeJob.id}/qa`, {});
                          if (ok && data?.qa) setQaReport(data.qa);
                        } finally {
                          setLoadingQa(false);
                        }
                      }}
                    >
                      {loadingQa ? "Checking QA…" : "Run quality check"}
                    </button>
                  )}
                  {captionOptions.length >= 2 && (
                    <button type="button" className={BTN_GHOST} onClick={handleNextCaption}>
                      Try another caption
                    </button>
                  )}
                  {captionSourceHint && <span className={HINT_CLS}>{captionSourceHint}</span>}
                </div>

                {captionVariants.length > 0 && (
                  <div className="flex flex-wrap gap-2 mt-2">
                    {captionVariants.map((v, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => setPublishCaption(v.caption)}
                        className={`rounded-lg border px-2.5 py-1 text-xs font-semibold ${
                          publishCaption === v.caption
                            ? "border-brand bg-brand text-brand-ink"
                            : "border-line bg-surface text-ink hover:bg-surface-2"
                        }`}
                      >
                        {v.label}
                      </button>
                    ))}
                  </div>
                )}

                {qaReport && (
                  <div className="mt-3 rounded-xl border border-line bg-surface-2 p-3 text-xs space-y-2">
                    <div className="font-bold text-ink">
                      Quality Check: {qaReport.passed ? "Passed" : "Action Needed"}
                    </div>
                    <ul className="m-0 pl-4 space-y-1">
                      {(qaReport.checks || []).map((c) => (
                        <li key={c.id} className={c.passed ? "text-emerald-700" : "text-amber-700"}>
                          <strong>{c.label}:</strong> {c.detail}
                          {!c.passed && c.scene_index && activeJob?.id && (
                            <button
                              type="button"
                              className="ml-2 underline font-semibold"
                              onClick={async () => {
                                await apiPost(`/api/video/jobs/${activeJob.id}/regenerate-scene`, {
                                  scene_index: c.scene_index,
                                });
                                setBanner({
                                  message: `Scene ${c.scene_index} queued for regeneration.`,
                                  kind: "ok",
                                });
                              }}
                            >
                              Regenerate scene {c.scene_index}
                            </button>
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                <div className={HINT_CLS}>
                  {!platformSocial
                    ? platformsCache.length
                      ? `Direct publishing to ${meta.display_name} isn't available yet. Download the MP4 instead.`
                      : ""
                    : platformSocial.connected
                      ? `Posting as ${
                          platformSocial.account_name ||
                          platformSocial.account_id ||
                          meta.display_name
                        }.`
                      : `${meta.display_name} isn't connected. Connect it to publish, or download the MP4.`}
                  {platformSocial?.connected &&
                    accountMismatch(platformSocial.account_name, company?.company_name) && (
                      <span className="block mt-1 text-warn">
                        This account does not look like {company?.company_name}. Check it is the right account
                        before you publish.
                      </span>
                    )}
                </div>

                {linkedinPageName && selectedPlatform === "linkedin" && (
                  <label className="mt-1">
                    Post on LinkedIn as
                    <select value={linkedinAs} onChange={(e) => setLinkedinAs(e.target.value)}>
                      <option value="linkedin_personal">Your profile</option>
                      <option value="linkedin_organization">
                        Company Page: {linkedinPageName}
                      </option>
                    </select>
                  </label>
                )}

                {selectedPlatform === "tiktok" && platformSocial?.connected && (
                  <div className="mt-1 p-3 rounded-[10px] border border-line bg-surface-2 grid gap-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        {tiktokCreatorInfo?.creator?.creator_avatar_url && (
                          <img
                            src={tiktokCreatorInfo.creator.creator_avatar_url}
                            alt=""
                            className="w-7 h-7 rounded-full object-cover border border-line"
                          />
                        )}
                        <div className="font-semibold text-ink truncate">
                          Posting to{" "}
                          {tiktokCreatorInfo?.creator?.creator_username
                            ? `@${tiktokCreatorInfo.creator.creator_username}`
                            : tiktokCreatorInfo?.creator?.creator_nickname ||
                              platformSocial.account_name ||
                              "TikTok"}
                        </div>
                      </div>
                      <span className="text-[11px] text-muted">
                        {(publishCaption || "").length} / 2,200 chars
                      </span>
                    </div>

                    {!tiktokCreatorInfo?.audited && (
                      <div className="p-2 rounded-[8px] border border-amber-500/30 bg-amber-500/10 text-ink">
                        Test mode: TikTok posts are visible only to you (Only me), and the TikTok account must be set to Private.
                      </div>
                    )}

                    {tiktokCreatorError && (
                      <div className="p-2 rounded-[8px] border border-red-500/30 bg-red-500/10 text-red-700 dark:text-red-300">
                        {tiktokCreatorError}
                      </div>
                    )}

                    <label className="grid gap-1">
                      <span className="font-semibold text-ink">Who can watch this video</span>
                      {!tiktokCreatorInfo?.audited ? (
                        <select value="SELF_ONLY" disabled className="opacity-80">
                          <option value="SELF_ONLY">Only me (SELF_ONLY)</option>
                        </select>
                      ) : (
                        <select
                          value={tiktokPrivacy}
                          onChange={(e) => setTiktokPrivacy(e.target.value)}
                        >
                          <option value="">Select privacy…</option>
                          {(tiktokCreatorInfo?.creator?.privacy_level_options || []).map((opt) => (
                            <option key={opt} value={opt}>
                              {opt.replace(/_/g, " ")}
                            </option>
                          ))}
                        </select>
                      )}
                    </label>

                    <div className="flex flex-wrap gap-4">
                      <label className={CHECKLINE_CLS}>
                        <input
                          type="checkbox"
                          disabled={Boolean(tiktokCreatorInfo?.creator?.comment_disabled)}
                          checked={!tiktokCreatorInfo?.creator?.comment_disabled && tiktokAllowComment}
                          onChange={(e) => setTiktokAllowComment(e.target.checked)}
                        />
                        <span>Allow comments</span>
                      </label>
                      <label className={CHECKLINE_CLS}>
                        <input
                          type="checkbox"
                          disabled={Boolean(tiktokCreatorInfo?.creator?.duet_disabled)}
                          checked={!tiktokCreatorInfo?.creator?.duet_disabled && tiktokAllowDuet}
                          onChange={(e) => setTiktokAllowDuet(e.target.checked)}
                        />
                        <span>Allow Duet</span>
                      </label>
                      <label className={CHECKLINE_CLS}>
                        <input
                          type="checkbox"
                          disabled={Boolean(tiktokCreatorInfo?.creator?.stitch_disabled)}
                          checked={!tiktokCreatorInfo?.creator?.stitch_disabled && tiktokAllowStitch}
                          onChange={(e) => setTiktokAllowStitch(e.target.checked)}
                        />
                        <span>Allow Stitch</span>
                      </label>
                    </div>

                    <p className="m-0 text-[11px] text-muted">
                      By posting, you agree to TikTok&apos;s{" "}
                      <a
                        href="https://www.tiktok.com/legal/page/global/music-usage-confirmation/en"
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        Music Usage Confirmation
                      </a>
                      .
                    </p>
                  </div>
                )}

                {selectedPlatform === "twitter_x" && (
                  <div className="mt-1 p-2.5 rounded-[10px] border border-line bg-surface-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-ink">Engine</span>
                      <div className="inline-flex rounded-[8px] p-0.5 bg-surface border border-line">
                        {[
                          // X forbids scripting its website, so only the official API is offered.
                          { key: "api", label: "Official X API" },
                        ].map((opt) => (
                          <button
                            key={opt.key}
                            type="button"
                            onClick={async () => {
                              setXEngine(opt.key);
                              await apiPost("/api/settings/x-mode", { x_mode: opt.key });
                            }}
                            className={`rounded-[6px] px-2.5 py-1 text-xs transition-colors cursor-pointer border-0 ${
                              xEngine === opt.key
                                ? "bg-brand text-brand-ink font-semibold shadow-sm"
                                : "bg-transparent text-muted hover:text-ink"
                            }`}
                          >
                            {opt.label}
                          </button>
                        ))}
                      </div>
                    </div>
                    {false ? (
                      <button
                        type="button"
                        className={`${BTN_GHOST} py-1 px-2.5 text-xs`}
                        disabled={xBusy}
                        onClick={async () => {
                          setXBusy(true);
                          try {
                            const { resp, data } = await apiPost("/api/social/x-selenium/auth", {});
                            setXAuthStatus(data);
                            setPublishResults(apiError(resp, data, data?.message || "Checked X browser session."));
                          } finally {
                            setXBusy(false);
                          }
                        }}
                      >
                        {xBusy ? "Checking..." : xAuthStatus?.authenticated ? `Ready: ${xAuthStatus.account_handle}` : "Check X Browser"}
                      </button>
                    ) : (
                      <span className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${platformSocial?.connected ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" : "bg-amber-500/15 text-amber-700 dark:text-amber-300"}`}>
                        {platformSocial?.connected ? "API Connected" : "API Not Connected"}
                      </span>
                    )}
                  </div>
                )}

                <div className="flex flex-wrap gap-2 items-center">
                  {impersonating && (
                    <button
                      type="button"
                      className={BTN_PRIMARY}
                      disabled={sendingApproval || !activeJob}
                      onClick={async () => {
                        setSendingApproval(true);
                        try {
                          const { resp, data, ok } = await apiPost("/api/approvals/request", {
                            item_type: "video_job",
                            item_id: activeJob.id,
                            platforms: [publishTarget()],
                            caption: publishCaption || "",
                          });
                          setPublishResults(ok ? data.message : apiError(resp, data, "Could not send for approval."));
                        } finally {
                          setSendingApproval(false);
                        }
                      }}
                    >
                      <UiIcon name="check" size={15} />
                      {sendingApproval ? "Sending…" : "Send to client for approval"}
                    </button>
                  )}
                  {impersonating ? null : selectedPlatform === "twitter_x" && xEngine === "selenium" ? (
                    <button
                      type="button"
                      className={BTN_PRIMARY}
                      disabled={xBusy || publishing}
                      onClick={async () => {
                        setXBusy(true);
                        setPublishResults("Preparing post in X composer...");
                        try {
                          const { resp, data } = await apiPost("/api/social/x-selenium/prepare", {
                            caption: publishCaption || "",
                            job_id: activeJob?.id,
                          });
                          if (resp.ok && data?.status === "ready_for_review") {
                            setXReview(data);
                            setPublishResults("Prepared in X composer. Confirm below to publish.");
                          } else {
                            setPublishResults(apiError(resp, data, "Could not prepare X post."));
                          }
                        } finally {
                          setXBusy(false);
                        }
                      }}
                    >
                      {xBusy ? "Preparing..." : "Publish to X (Selenium)"}
                    </button>
                  ) : (
                    <>
                    <button
                      type="button"
                      className={videoApproved ? BTN_GHOST : BTN_PRIMARY}
                      onClick={async () => {
                        // Approval is saved on the server for this exact video and caption.
                        const { resp, data, ok } = await apiPost(`/api/video/jobs/${activeJob.id}/approve`, {
                          caption: publishCaption,
                        });
                        if (ok) setVideoApproved(true);
                        setPublishResults(ok ? data.message : apiError(resp, data, "Could not approve the video."));
                      }}
                      disabled={videoApproved || !publishCaption.trim()}
                    >
                      {videoApproved ? "Approved" : "Approve video and caption"}
                    </button>
                    <button
                      type="button"
                      className={BTN_PRIMARY}
                      title={videoApproved ? "" : "Approve the video and caption first"}
                      disabled={
                        !videoApproved ||
                        publishing ||
                        !platformSocial?.connected ||
                        (selectedPlatform === "tiktok" &&
                          ((!tiktokCreatorInfo?.audited ? false : !tiktokPrivacy) ||
                            (publishCaption || "").length > 2200 ||
                            Boolean(tiktokCreatorError)))
                      }
                      onClick={handlePublishVideo}
                    >
                      {publishing ? "Publishing…" : `Publish to ${meta.display_name}`}
                    </button>
                    {videoApproved && platformSocial?.connected && !impersonating && (
                      <ScheduleBox
                        kind="video"
                        jobId={activeJob.id}
                        caption={publishCaption}
                        platforms={[publishTarget()]}
                        disabled={publishing}
                        onDone={(msg) => setPublishResults(msg)}
                      />
                    )}
                    </>
                  )}
                  {platformSocial &&
                    !platformSocial.connected &&
                    (selectedPlatform === "linkedin" ? (
                      <a href="/auth/linkedin" className={BTN_GHOST}>
                        Connect account
                      </a>
                    ) : (
                      <Link to="/accounts" className={BTN_GHOST}>
                        Connect account
                      </Link>
                    ))}
                  {!platformSocial?.connected &&
                    (selectedPlatform === "facebook_page" || selectedPlatform === "linkedin") && (
                      <button
                        type="button"
                        className={BTN_GHOST}
                        onClick={async () => {
                          const { data } = await apiPost("/api/social/share-intent", {
                            platform: selectedPlatform,
                            caption: publishCaption || "",
                          });
                          if (data?.share_url) {
                            window.open(data.share_url, "_blank", "noopener,noreferrer");
                            setShowManualConfirm(true);
                          }
                        }}
                      >
                        Share manually
                      </button>
                    )}
                </div>
                {xReview && (
                  <div className="mt-2 p-3 rounded-[10px] border border-brand-line bg-surface-2 grid gap-2 text-xs">
                    <div className="font-semibold text-ink">
                      Review X Post ({xReview.account_handle || "Authenticated X Account"})
                    </div>
                    <div className="p-2 rounded bg-surface border border-line whitespace-pre-wrap text-ink" data-no-translate>
                      {xReview.caption}
                    </div>
                    <div className="text-muted">
                      MP4 attached: {xReview.media_attached ? "Yes" : "No"} | Upload complete: {xReview.upload_complete ? "Yes" : "Pending"}
                    </div>
                    <div className="flex gap-2">
                      <button
                        type="button"
                        className={BTN_PRIMARY}
                        disabled={xBusy}
                        onClick={async () => {
                          setXBusy(true);
                          setPublishResults("Submitting and verifying on X...");
                          try {
                            const { resp, data } = await apiPost("/api/social/x-selenium/confirm", {
                              session_id: xReview.session_id,
                              confirmed: true,
                            });
                            if (resp.ok && data?.ok) {
                              setXReview(null);
                              setPublishResults(
                                data.platform_post_url
                                  ? `Published via Selenium: ${data.platform_post_url}`
                                  : "Published to X and verified."
                              );
                            } else {
                              setPublishResults(apiError(resp, data, "X Selenium publish failed."));
                            }
                          } finally {
                            setXBusy(false);
                          }
                        }}
                      >
                        {xBusy ? "Publishing..." : "Confirm & Publish"}
                      </button>
                      <button type="button" className={BTN_GHOST} onClick={() => setXReview(null)}>
                        Cancel
                      </button>
                    </div>
                  </div>
                )}
                {showManualConfirm && (
                  <div className="mt-2 p-2.5 rounded-[10px] border border-line bg-surface-2 grid gap-2 text-xs">
                    <div className="font-semibold text-ink">
                      Did you post it? Tip: download your media first, then attach it in the post composer.
                    </div>
                    <div className="flex flex-wrap gap-2 items-center">
                      <input
                        type="url"
                        value={manualPostUrl}
                        onChange={(e) => setManualPostUrl(e.target.value)}
                        placeholder="Optional: paste post URL"
                        className="flex-1 min-w-[200px] rounded-[8px] border border-line bg-surface px-2.5 py-1 text-xs text-ink"
                      />
                      <button
                        type="button"
                        className={BTN_PRIMARY}
                        onClick={async () => {
                          const res = await apiPost("/api/social/mark-published-manually", {
                            platform: selectedPlatform,
                            caption: publishCaption || "",
                            external_url: manualPostUrl.trim(),
                            kind: "video",
                          });
                          if (res.ok) {
                            setShowManualConfirm(false);
                            setManualPostUrl("");
                            setPublishResults("Marked as published manually.");
                          }
                        }}
                      >
                        Yes, mark published
                      </button>
                      <button
                        type="button"
                        className={BTN_GHOST}
                        onClick={() => setShowManualConfirm(false)}
                      >
                        Not yet
                      </button>
                    </div>
                  </div>
                )}
                {publishResults && (
                  <div className={`${HINT_CLS} whitespace-pre-line`} role="status">
                    {publishResults}
                  </div>
                )}
              </div>
            </div>
          )}
        </article>
      </section>
    </section>
  );
}

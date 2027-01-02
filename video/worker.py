"""Dedicated persistent background worker for video generation jobs."""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import signal
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from dotenv import load_dotenv

import db
import temp_storage
from video import jobs, storage
from video.animated.planner import CARTOON_CHARACTER_STYLE, CHARACTER_3D_STYLE, plan_animated_scenes
from video.animated.renderer import AnimatedCancelledError, render_animated_video
from video.composer import ComposerMissingDependencyError
from video.providers.base import (
    ImageToVideoRequest,
    TalkingAvatarRequest,
    TextToVideoRequest,
    VideoProvider,
    VideoProviderError,
)

logger = logging.getLogger("postroom.video.worker")
_LLM_CLIENTS: dict[str, Any] = {}  # sha256(api key) -> OpenAI client, reused across jobs


def worker_concurrency() -> int:
    raw = os.getenv("VIDEO_WORKER_CONCURRENCY", "1").strip()
    try:
        return max(1, min(4, int(raw)))
    except ValueError:
        return 1


def _business_context_safe(company: dict[str, Any] | None) -> str:
    """What this business looks like (places, people, tools, customer problems) for the presenter's set, script
    and B-roll; empty when it cannot be worked out."""
    try:
        from video_engine.business_profile import business_context

        return business_context(company)
    except Exception:  # noqa: BLE001 - a video never fails over this
        return ""


_LINKED_POSTS: dict[int, Any] = {}


def _portrait_lipsync_ready(img_bytes: bytes) -> tuple[bool, str]:
    """Is this portrait good for an animated talking head? Exactly one face, large enough that the mouth is
    clearly visible, and roughly centred. Without the face model every portrait passes."""
    try:
        import io

        import numpy as np
        from PIL import Image

        from video_engine.detectors import YUNET, faces

        if not YUNET.is_file():
            return True, "face check unavailable"
        with Image.open(io.BytesIO(img_bytes)) as im:
            rgb = np.asarray(im.convert("RGB"))
        found = faces(rgb[:, :, ::-1].copy(), score=0.6)
        if len(found) != 1:
            return False, f"{len(found)} faces"
        x0, y0, x1, y1 = found[0]
        if (x1 - x0) < 0.12:
            return False, f"face too small ({x1 - x0:.2f} of the width)"
        if not 0.2 < (x0 + x1) / 2 < 0.8 or (y0 + y1) / 2 > 0.6:
            return False, "face off-centre"
        return True, f"one face, {x1 - x0:.2f} of the width"
    except Exception as exc:  # noqa: BLE001
        return True, f"face check skipped ({exc})"


def _approved_script(settings: dict[str, Any]) -> str:
    """The spoken words of an approved storyboard (used by styles that take a locked voiceover)."""
    raw = str(settings.get("storyboard_plan") or "")
    if not raw:
        return ""
    try:
        import json as _json

        return " ".join(str(b.get("say") or "").strip() for b in _json.loads(raw).get("beats") or []).strip()
    except (ValueError, TypeError):
        return ""


def _linked_post_for(job: dict[str, Any]) -> Any:
    """The company's image post on this video's message (cached per job), or None."""
    key = int(job.get("id") or 0)
    if key not in _LINKED_POSTS:
        from video_engine.post_link import find_linked_post

        settings = job.get("settings") or {}
        draft = settings.get("source_draft_id")
        if len(_LINKED_POSTS) > 200:
            _LINKED_POSTS.clear()
        _LINKED_POSTS[key] = find_linked_post(int(job["company_id"]), str(job.get("prompt") or ""),
                                              draft_id=int(draft) if draft else None)
    return _LINKED_POSTS[key]


def _brief_with_linked_post(job: dict[str, Any]) -> str:
    """The brief plus the linked image post's scene, so the presenter's set and B-roll match that picture."""
    from video_engine.post_link import brief_with_post

    try:
        return brief_with_post(str(job.get("prompt") or "").strip(), _linked_post_for(job))
    except Exception:  # noqa: BLE001
        return str(job.get("prompt") or "").strip()


def worker_poll_interval() -> float:
    raw = os.getenv("VIDEO_WORKER_POLL_SECONDS", "3.0").strip()
    try:
        return max(0.5, float(raw))
    except ValueError:
        return 3.0


def worker_job_timeout_seconds() -> float:
    raw = os.getenv("VIDEO_JOB_TIMEOUT_SECONDS", "900").strip()
    try:
        return max(30.0, float(raw))
    except ValueError:
        return 900.0



def _written_voiceover(text: str) -> str:
    """The client's own spoken words: a "Voiceover:" section, on its own line or inside a paragraph."""
    try:
        from video_engine.caption_extractor import extract_content_package as _ecp

        pkg = _ecp(main_description=text or "")
        if pkg.voiceover_written and pkg.voiceover_script:
            return " ".join(str(pkg.voiceover_script).split())
    except Exception:  # noqa: BLE001
        pass
    import re as _re

    m = _re.search(r"(?:voice\s*-?\s*over|narration|script)\s*:\s*(.+)$", text or "", flags=_re.I | _re.S)
    if not m:
        return ""
    words = m.group(1)
    # Stop at the next labelled section ("Caption:", "Scene 4:", "Hashtags:").
    words = _re.split(r"\n\s*[A-Z][A-Za-z ]{2,20}:\s", words)[0]
    return " ".join(words.split())[:1200]

class VideoWorker:
    """Dedicated worker that claims queued jobs, runs provider lifecycle, and cleans up media."""

    def __init__(
        self,
        *,
        provider: VideoProvider | None = None,
        video_storage: storage.LocalTempVideoStorage | None = None,
        worker_id: str | None = None,
        poll_interval_seconds: float | None = None,
        job_timeout_seconds: float | None = None,
        sleep_fn: Any = time.sleep,
    ) -> None:
        if provider is None:
            from video.providers.test_mode_provider import make_fal_provider

            provider = make_fal_provider()  # free local stand-in when VIDEO_TEST_MODE=true
        self.provider = provider
        self.storage = video_storage or storage.get_video_storage()
        from video.version import CODE_VERSION

        # The code fingerprint is part of the id, so every job shows which code rendered it.
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-v{CODE_VERSION}"
        self.poll_interval = (
            poll_interval_seconds if poll_interval_seconds is not None else worker_poll_interval()
        )
        self.job_timeout = (
            job_timeout_seconds if job_timeout_seconds is not None else worker_job_timeout_seconds()
        )
        self._sleep = sleep_fn

    def _load_source_image_bytes(self, job: dict[str, Any]) -> tuple[bytes, str]:
        settings = job.get("settings") or {}
        draft_id = settings.get("source_draft_id")
        if not draft_id:
            raise ValueError("Image-to-video job is missing source_draft_id.")
        draft = db.get_draft(int(draft_id), int(job["company_id"]))
        if draft is None:
            raise ValueError("Source draft was not found for this company.")
        key = (draft.get("image_key") or "").strip()
        if key:
            data = temp_storage.get_storage().get_bytes(key)
            if data:
                return data, "image/png"
        path_str = (draft.get("image_path") or "").strip()
        if path_str:
            from pathlib import Path

            p = Path(path_str)
            if p.is_file():
                return p.read_bytes(), "image/png"
        raise ValueError("Source draft image is missing or expired.")

    @staticmethod
    def _script_llm_client() -> tuple[Any, str] | None:
        """Return (client, model) for the fastest configured chat LLM, or None.

        OpenAI is preferred (lowest latency for short JSON/script calls), then Gemini.
        Each client has a short timeout and a single retry so a slow provider can't stall a live demo.
        """
        from openai import OpenAI

        oai_key = os.getenv("OPENAI_API_KEY", "").strip()
        if oai_key.startswith("test-") or oai_key.startswith("sk-test"):
            return None  # test configuration: never make real network calls
        from video.voiceover import free_mode

        if free_mode() or os.getenv("GEMINI_API_KEY", "").strip():
            # $0 path: Gemini free tier (also when free mode is off: free mode is about AI video, not scripts).
            # OpenAI is used only when no Gemini key is configured.
            try:
                import generate

                return generate.chat_client("gemini"), generate.default_model("gemini")
            except Exception:  # noqa: BLE001
                return None
        if oai_key:
            model = os.getenv("VIDEO_SCRIPT_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
            # Reuse one client (and its warm HTTPS connection) across jobs: a new TLS handshake per call adds ~0.5 s.
            cache_key = hashlib.sha256(oai_key.encode()).hexdigest()
            client = _LLM_CLIENTS.get(cache_key)
            if client is None:
                client = _LLM_CLIENTS[cache_key] = OpenAI(api_key=oai_key, timeout=20.0, max_retries=1)
            return client, model
        try:
            import generate

            return generate.chat_client("gemini"), generate.default_model("gemini")
        except Exception:  # noqa: BLE001 - no Gemini key either: fall back to template scripts
            return None

    @staticmethod
    def _words_per_second(settings: dict[str, Any]) -> float:
        # Natural commercial pacing: seniors speak a little slower, young presenters a little faster.
        from video.persona import normalize_age_group

        age = normalize_age_group(str(settings.get("presenter_age") or "middle"))
        base = {"young": 2.5, "middle": 2.3, "senior": 2.05}[age]
        speed = max(0.75, min(1.35, float(settings.get("voiceover_speed") or 1.0)))
        return base * speed

    def _clean_spoken_script(
        self,
        raw_text: str,
        dur_s: float,
        company: dict[str, Any] | None = None,
        *,
        lang: str = "en",
        job_id: int | None = None,
        words_per_second: float = 2.3,
    ) -> str:
        import re as _re

        # Reuse cached script for the same job so voiceover & subtitles always match word-for-word.
        cache_file = None
        if job_id is not None:
            try:
                cache_file = self.storage.job_dir(job_id) / f"spoken_script_{lang}.txt"
                if cache_file.is_file():
                    cached = cache_file.read_text(encoding="utf-8").strip()
                    if cached:
                        return cached
            except Exception:  # noqa: BLE001
                cache_file = None

        # Strict structured script: use the parsed Voiceover lines verbatim without LLM rewriting.
        try:
            from video.script_parser import apply_brand_choice, detect_structured_script, parse_script

            if detect_structured_script(raw_text):
                parsed = parse_script(raw_text, default_language=lang)
                cname = str((company or {}).get("company_name") or "").strip()
                if cname:
                    parsed = apply_brand_choice(parsed, cname, "use_company")
                verbatim = " ".join(s.voiceover.strip() for s in parsed.scenes if s.voiceover.strip())
                if verbatim:
                    if cache_file is not None:
                        cache_file.write_text(verbatim, encoding="utf-8")
                    return verbatim
        except Exception:  # noqa: BLE001
            pass

        # Leave ~0.8s of breathing room so the narration ends before the picture does.
        target_words = max(10, min(170, int(round(max(4.0, dur_s - 0.8) * words_per_second))))
        # The client's own "Voiceover:" words are read as written when they fit (a little faster is fine).
        written = _written_voiceover(raw_text or "")
        if written and len(written.split()) <= target_words + 3:
            if cache_file is not None:
                try:
                    cache_file.parent.mkdir(parents=True, exist_ok=True)
                    cache_file.write_text(written, encoding="utf-8")
                except OSError:
                    pass
            return written
        llm = self._script_llm_client()
        if llm is not None:
            try:
                client, model = llm
                cname = str((company or {}).get("company_name") or "").strip()
                offer = str((company or {}).get("offer") or (company or {}).get("what_they_do") or "").strip()
                lang_name = "Modern Standard Arabic" if lang == "ar" else "English"
                resp = client.chat.completions.create(
                    model=model,
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                f"You are an award-winning commercial scriptwriter. Write ONLY the exact words a presenter "
                                f"will say, in {lang_name}, at most {target_words} words, for a {int(round(dur_s))}-second ad. "
                                "Sound like a real person talking to camera: short natural sentences, contractions, a hook "
                                "in the first sentence, one concrete benefit, and a clear call to action at the end. "
                                "The brief may contain production notes, timings, tables, captions or developer instructions: "
                                "NEVER read those aloud. No stage directions, no labels, no hashtags, no URLs, no emojis, "
                                "no quotation marks. If the brief has a 'Voiceover:' line, keep its words and only "
                                "shorten filler. ALWAYS keep every price, number, date, offer and the exact call to "
                                "action (for example 'Book a demo on WhatsApp'); drop adjectives before dropping a fact."
                            ),
                        },
                        {
                            "role": "user",
                            "content": f"Company: {cname}\nServices: {offer}\nBrief:\n{(raw_text or '')[:8000]}",
                        },
                    ],
                    temperature=0.5,
                    max_tokens=max(400, target_words * 3),
                )
                ai_script = (resp.choices[0].message.content or "").strip().strip('"').strip("“”")
                ai_script = _re.sub(r"\s+", " ", ai_script)
                words = ai_script.split()
                if len(words) > target_words + 8:
                    ai_script = " ".join(words[:target_words]).rstrip(",;:") + "."
                if ai_script and len(ai_script.split()) >= 5 and not self._looks_like_brief(ai_script, strict=True):
                    if cache_file is not None:
                        try:
                            cache_file.parent.mkdir(parents=True, exist_ok=True)
                            cache_file.write_text(ai_script, encoding="utf-8")
                        except OSError:
                            pass
                    return ai_script
            except Exception as exc:  # noqa: BLE001
                logger.warning("AI spoken script rewrite failed, using clean fallback: %s", exc)

        if self._looks_like_brief(raw_text):
            # Never read a pasted production brief aloud — build a clean line from the company profile.
            raw_text = ""

        instruction_prefixes = (
            "developer brief",
            "timing",
            "production note",
            "linkedin caption",
            "avoid:",
            "create a",
            "generate a",
            "show a",
            "start with",
            "use smooth",
            "maintain a",
            "end with",
            "adapt the pacing",
            "#",
        )
        spoken_lines = []
        for ln in (raw_text or "").splitlines():
            s = ln.strip()
            low = s.lower()
            if not s or "\t" in s:
                continue
            if low.startswith("communicate how "):
                s = _re.sub(r"^communicate how\s+", "", s, flags=_re.IGNORECASE).strip()
                if s:
                    s = s[0].upper() + s[1:]
                spoken_lines.append(s)
                continue
            if any(low.startswith(p) for p in instruction_prefixes):
                continue
            spoken_lines.append(s)

        text = " ".join(spoken_lines).strip()
        if not text:
            cname = str((company or {}).get("company_name") or "").strip() or "our team"
            offer = str(
                (company or {}).get("offer") or (company or {}).get("what_they_do") or "professional business solutions"
            ).strip().rstrip(".")
            if lang == "ar":
                text = f"مع {cname}، تحصل على {offer} بثقة واحترافية. تواصل معنا اليوم لنبدأ معاً."
            else:
                text = (
                    f"Looking for a partner you can trust? {cname} delivers {offer} that helps your business "
                    "grow with confidence. Get in touch with us today."
                )
        text = _re.sub(r"\s+", " ", text)
        words = text.split()
        if len(words) > target_words:
            text = " ".join(words[:target_words]).rstrip(".,;:") + "."
        if cache_file is not None and text:
            try:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(text, encoding="utf-8")
            except OSError:
                pass
        return text

    _STRONG_BRIEF_MARKERS: tuple[str, ...] = (
        "developer brief",
        "on-screen copy",
        "production note",
        "linkedin caption",
        "voiceover:",
        "visual:",
        "no embedded text",
        "color palette mood",
        "camera:",
        "scene 1:",
    )
    _WEAK_BRIEF_MARKERS: tuple[str, ...] = (
        "scene 1",
        "b-roll",
        "aspect ratio",
        "create a professional",
        "create a video",
        "generate a",
        "commercial 5s video scene",
        "commercial 10s video scene",
        "commercial 15s video scene",
        "cinematic footage",
        "camera movement",
    )

    @classmethod
    def _looks_like_brief(cls, text: str, *, strict: bool = False) -> bool:
        """Detect pasted production briefs / developer notes that must never be spoken or shown.

        strict=True is used on LLM *output* (only unmistakable brief markers count) so a legitimate script
        sentence such as "we generate a clear report" is not rejected.
        """
        low = (text or "").lower()
        if not low.strip():
            return False
        if any(m in low for m in cls._STRONG_BRIEF_MARKERS):
            return True
        if strict:
            return False
        return "\t" in text or any(m in low for m in cls._WEAK_BRIEF_MARKERS)

    _CAST_LOCK = threading.Lock()

    def _voice_cast(self, job: dict[str, Any], *, lang: str | None = None) -> Any:
        """One casting decision per job, shared by the presenter portrait, the avatar motion and the voice.

        * Talking presenter: the voice follows the presenter (gender, age, personality). Fields left on
          "auto" are inferred from the brief/company, and the portrait is generated to match.
        * No presenter: the narrator is cast from the content (industry, platform, topic, brand voice),
          refined by the AI scene planner's narrator suggestion when available.
        Cached in the job folder so every step (and retries) use the same voice.
        """
        import json as _json
        from dataclasses import asdict

        from video.voice_casting import VoiceCast, cast_voice

        job_id = int(job["id"])
        settings = job.get("settings") or {}
        cache = self.storage.job_dir(job_id) / "voice_cast.json"
        with self._CAST_LOCK:
            if cache.is_file():
                try:
                    data = _json.loads(cache.read_text(encoding="utf-8"))
                    data["reasons"] = tuple(data.get("reasons") or ())
                    return VoiceCast(**data)
                except (OSError, ValueError, TypeError):
                    pass
            hint: dict[str, Any] = {}
            hint_file = self.storage.job_dir(job_id) / "narrator_hint.json"
            if hint_file.is_file():
                try:
                    hint = _json.loads(hint_file.read_text(encoding="utf-8")) or {}
                except (OSError, ValueError):
                    hint = {}
            vo_lang = lang or str(settings.get("voiceover_language") or "en").strip().lower()
            cast = cast_voice(
                gender=str(settings.get("voice_gender") or "auto"),
                age_group=str(settings.get("presenter_age") or "auto"),
                personality=str(settings.get("voice_personality") or settings.get("voice_tone") or "auto"),
                has_presenter=job.get("generation_mode") == "talking_avatar",
                prompt=str(job.get("prompt") or ""),
                company=db.get_company(int(job["company_id"])) or {},
                platform=str(settings.get("target_platform") or ""),
                language=vo_lang if vo_lang in ("en", "ar") else "en",
                seed=f"company-{job['company_id']}",
                planner_hint=hint,
            )
            try:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(_json.dumps(asdict(cast)), encoding="utf-8")
            except OSError:
                pass
            logger.info(
                "Job %s voice cast: %s (%s, %s, %s) via %s — %s",
                job_id, cast.voice, cast.gender, cast.age_group, cast.personality, cast.source, "; ".join(cast.reasons),
            )
            return cast

    def _synthesize_voiceover(
        self,
        job: dict[str, Any],
        script: str,
        *,
        lang: str,
        default_gender: str = "male",
    ) -> tuple[Any, float]:
        """Synthesize (or reuse) the job voiceover WAV with a dynamically cast voice. Returns (path, seconds)."""
        import hashlib
        from dataclasses import replace as _replace

        from video.voiceover import get_voiceover_provider, resolve_voice

        job_id = int(job["id"])
        company_id = int(job["company_id"])
        settings = job.get("settings") or {}
        vo_key, vo_dest = self.storage.asset_path(job_id, "voiceover.wav")
        if not (vo_dest.is_file() and vo_dest.stat().st_size > 44):
            cast = self._voice_cast(job, lang=lang)
            voice = _replace(
                resolve_voice(
                    language=lang,
                    gender=cast.gender or default_gender,
                    tone=cast.personality,
                    age_group=cast.age_group,
                ),
                cast=cast,
            )
            tts = get_voiceover_provider(str(settings.get("voiceover_provider") or "auto"))
            user_speed = float(settings.get("voiceover_speed") or 1.0)
            tts.synthesize(
                script,
                voice,
                vo_dest,
                # The cast's natural pace (seniors slower, energetic faster) x the user's speed setting.
                speed=max(0.75, min(1.35, user_speed * float(cast.speed))),
                cancel_check=lambda: bool(
                    (cur := jobs.get_job(job_id))
                    and cur["status"] in (jobs.STATUS_CANCEL_REQUESTED, jobs.STATUS_CANCELLED)
                ),
            )
            vo_bytes = vo_dest.read_bytes()
            jobs.create_video_asset(
                job_id=job_id,
                company_id=company_id,
                asset_type="voiceover",
                storage_key=vo_key,
                content_type="audio/wav",
                size_bytes=len(vo_bytes),
                sha256=hashlib.sha256(vo_bytes).hexdigest(),
            )
        # ffprobe, not the wave header: transcoded WAVs can carry a placeholder length (~24 h).
        from video.reel import media_duration

        try:
            seconds = media_duration(vo_dest)
        except Exception:  # noqa: BLE001
            seconds = 0.0
        return vo_dest, seconds

    @staticmethod
    def _saudi_context(job: dict[str, Any], company: dict[str, Any] | None) -> bool:
        from guidelines.brand_guidelines import resolve_brand_guidelines

        raw_prompt = str(job.get("prompt") or "").lower()
        return bool(getattr(resolve_brand_guidelines(company), "require_saudi_context", False)) or any(
            w in raw_prompt for w in ("saudi", "riyadh", "jeddah", "ksa", "السعودية", "الرياض"))

    def _presenter_motion_prompt(self, job: dict[str, Any], base: str) -> str:
        """Lip-sync motion prompt plus the scene from the brief, so body language and background movement
        match what the video is about (e.g. a law office with colleagues passing behind)."""
        company = db.get_company(int(job["company_id"])) or {}
        try:
            setting = self._presenter_setting(job, company, saudi=self._saudi_context(job, company))
        except Exception:  # noqa: BLE001
            setting = ""
        topic = " ".join(str(job.get("prompt") or "").split())[:220]
        extra = f" The scene is {setting}, with subtle natural movement in the background that fits this place." if setting else ""
        if topic:
            extra += f" They are explaining: {topic}. Gestures and expressions follow what they say."
        return (base + extra)[:1400]

    def _presenter_setting(self, job: dict[str, Any], company: dict[str, Any] | None, *, saudi: bool) -> str:
        """One-line on-camera location that fits this video's topic (cached per job; never blocks a render)."""
        import json as _json

        cache = self.storage.job_dir(int(job["id"])) / "presenter_setting.json"
        if cache.is_file():
            try:
                return str(_json.loads(cache.read_text(encoding="utf-8")).get("setting") or "")
            except (OSError, ValueError):
                pass
        setting = ""
        try:
            parsed = self._reel_llm_json(
                "Choose where a presenter should stand or sit on camera for this short business video. Return ONLY "
                "JSON {\"setting\": \"...\"}: one concrete, photographable location of at most 22 words that fits "
                "the company and THIS topic (for example 'a law firm meeting room with walnut shelves of legal books' "
                "or 'a site office overlooking a construction project at golden hour'). If the brief says where the "
                "presenter is (for example 'presenter standing in our warehouse'), use exactly that place. "
                + ("It is in Saudi Arabia (Riyadh or Jeddah). " if saudi else "")
                + "No people, text, logos or brand names in the description.",
                self._reel_brief(job, company),
                max_tokens=80,
                temperature=0.8,
            )
            setting = " ".join(str(parsed.get("setting") or "").split())[:200]
        except Exception as exc:  # noqa: BLE001
            logger.info("Presenter setting planner unavailable for job %s: %s", job.get("id"), exc)
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(_json.dumps({"setting": setting}, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return setting

    def _presenter_portrait(self, job: dict[str, Any]) -> tuple[bytes, str]:
        """Return a presenter image matching the job persona (gender + age) and output aspect ratio."""
        import base64
        from pathlib import Path

        from openai import OpenAI

        from video.persona import portrait_prompt, resolve_persona

        job_id = int(job["id"])
        company_id = int(job["company_id"])
        settings = job.get("settings") or {}
        if settings.get("source_draft_id"):
            # The chosen post picture becomes the presenter only if a single clear face can be animated;
            # otherwise a proper portrait is made and the picture still opens the cutaways.
            src_bytes, src_type = self._load_source_image_bytes(job)
            ok, why = _portrait_lipsync_ready(src_bytes)
            if ok:
                return src_bytes, src_type
            logger.warning("Job %s post picture is not a usable presenter (%s); making a portrait", job_id, why)

        # Portrait follows the same casting decision as the voice, so face, age and voice always match.
        cast = self._voice_cast(job)
        persona = resolve_persona(cast.gender, cast.age_group)
        is_anim = str(settings.get("video_mode") or "realistic") == "animated" or str(
            settings.get("visual_look") or "") == "animated_3d"
        aspect = str(settings.get("aspect_ratio") or "9:16")
        size = {"9:16": "1024x1536", "16:9": "1536x1024"}.get(aspect, "1024x1024")
        aspect_slug = aspect.replace(":", "x")
        company = db.get_company(company_id) or {}
        company_name = str(company.get("company_name") or "Business")
        import hashlib as _hl

        saudi = self._saudi_context(job, company)
        # A setting that fits THIS video (law office, site office, clinic...): each topic gets its own scene.
        setting = self._presenter_setting(job, company, saudi=saudi)
        scene_tag = _hl.sha1(f"{setting}|{saudi}".encode()).hexdigest()[:8]
        cache_dir = Path(__file__).resolve().parent.parent / "assets" / "presenters"
        cache_file = cache_dir / (
            f"presenter_{company_id}_{'anim' if is_anim else 'real'}_{persona.key}_{aspect_slug}_{scene_tag}.png"
        )
        if cache_file.is_file() and cache_file.stat().st_size > 10_000:
            return cache_file.read_bytes(), "image/png"

        prompt = portrait_prompt(persona, company_name=company_name, animated=is_anim, setting=setting, saudi=saudi)
        img_bytes: bytes | None = None

        def _cloudflare() -> bytes | None:
            if not (os.getenv("CLOUDFLARE_API_TOKEN", "").strip() and os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()):
                return None
            import io as _io

            from PIL import Image as _Image

            from video_engine import ai_clients

            fp = ai_clients.cloudflare_image(prompt, aspect)
            if fp is None or not Path(fp.path).is_file():
                return None
            with _Image.open(fp.path) as im:
                if min(im.size) < 700:  # too small for a 720p avatar
                    return None
                buf = _io.BytesIO()
                im.convert("RGB").save(buf, "PNG")
                return buf.getvalue()

        def _openai() -> bytes | None:
            oai_key = os.getenv("OPENAI_API_KEY", "").strip()
            if not oai_key:
                return None
            import generate

            oclient = OpenAI(api_key=oai_key, timeout=120.0, max_retries=1)
            oresp = oclient.images.generate(
                model=generate.image_model("openai"),
                prompt=prompt,
                size=size,
                # "medium" is indistinguishable once the avatar model re-renders it at 720p; cached per persona.
                quality=os.getenv("PRESENTER_IMAGE_QUALITY", "medium").strip() or "medium",
                n=1,
            )
            b64 = getattr(oresp.data[0], "b64_json", None)
            return base64.b64decode(b64) if b64 else None

        def _gemini() -> bytes | None:
            gem_key = os.getenv("GEMINI_API_KEY", "").strip()
            if not gem_key:
                return None
            gem_base = os.getenv("GEMINI_BASE_URL", "").strip() or "https://generativelanguage.googleapis.com/v1beta/openai/"
            gem_model = os.getenv("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image").strip() or "gemini-2.5-flash-image"
            gclient = OpenAI(api_key=gem_key, base_url=gem_base.rstrip("/") + "/", timeout=60.0, max_retries=0)
            gresp = gclient.images.generate(model=gem_model, prompt=prompt, size=size, response_format="b64_json", n=1)
            b64 = getattr(gresp.data[0], "b64_json", None)
            return base64.b64decode(b64) if b64 else None

        # The presenter is the paid part of the video and the avatar model animates exactly this face: a clean,
        # front-facing, well-lit portrait gives accurate lip sync, a distorted free one does not. So OpenAI comes
        # first (made once per company/persona/setting, then cached); free models are the fallback.
        # PRESENTER_PORTRAIT_SOURCE=free_first puts Cloudflare first again.
        order = [("cloudflare", _cloudflare), ("openai", _openai), ("gemini", _gemini)]
        if os.getenv("PRESENTER_PORTRAIT_SOURCE", "openai_first").strip().lower() != "free_first":
            order = [order[1], order[0], order[2]]
        fallback: bytes | None = None
        for name, fn in order:
            try:
                got = fn()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Presenter portrait from %s failed for job %s: %s", name, job_id, exc)
                continue
            if not got or len(got) < 10_000:
                continue
            ok, why = _portrait_lipsync_ready(got)
            if ok:
                img_bytes = got
                logger.info("Job %s presenter portrait from %s (%s)", job_id, name, why)
                break
            logger.warning("Job %s portrait from %s rejected for lip sync: %s", job_id, name, why)
            fallback = fallback or got
        img_bytes = img_bytes or fallback

        if not img_bytes or len(img_bytes) < 10_000:
            raise VideoProviderError(
                "Could not generate a presenter portrait image (OpenAI/Gemini unavailable or timed out).",
                code="presenter_image_error",
                retryable=True,
            )
        # Gemini may return JPEG/WebP: report the real type so fal.ai receives a correctly-typed upload.
        mime = "image/png"
        if img_bytes[:3] == b"\xff\xd8\xff":
            mime = "image/jpeg"
        elif img_bytes[:4] == b"RIFF" and img_bytes[8:12] == b"WEBP":
            mime = "image/webp"
        if mime == "image/png":
            try:
                # Atomic write: two jobs for the same persona must never read a half-written cache file.
                cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = cache_file.with_name(f"{cache_file.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
                tmp.write_bytes(img_bytes)
                os.replace(tmp, cache_file)
            except OSError:
                pass
        return img_bytes, mime

    def _prepare_talking_avatar_inputs(self, job: dict[str, Any]) -> tuple[bytes, str, bytes, str]:
        """Prepare persona-matched presenter image + voiceover concurrently (they are independent)."""
        job_id = int(job["id"])
        company_id = int(job["company_id"])
        settings = job.get("settings") or {}
        # Avatar output length == audio length and is billed per second, so the script must fit the
        # approved (billable) duration — not the longer hybrid target.
        dur_s = float(settings.get("duration") or 10.0)
        vo_lang = str(settings.get("voiceover_language") or "en").strip().lower()
        if vo_lang not in ("en", "ar"):
            vo_lang = "en"
        company_obj = db.get_company(company_id) or {}

        # Script length follows the CAST voice's real pace (a slower senior voice gets fewer words), so the
        # audio — and therefore the per-second avatar bill — stays within the approved duration.
        cast = self._voice_cast(job, lang=vo_lang)
        base_wps = {"young": 2.5, "middle": 2.3, "senior": 2.05}.get(cast.age_group, 2.3)
        user_speed = max(0.75, min(1.35, float(settings.get("voiceover_speed") or 1.0)))
        # Conservative: slower delivery means fewer words; faster delivery never adds words (billing-safe).
        cast_wps = base_wps * min(1.0, user_speed * float(cast.speed))

        def _voice() -> tuple[Any, float]:
            script = self._clean_spoken_script(
                str(job.get("prompt") or ""),
                dur_s,
                company=company_obj,
                lang=vo_lang,
                job_id=job_id,
                words_per_second=cast_wps,
            )
            return self._synthesize_voiceover(job, script, lang=vo_lang, default_gender="male")

        with ThreadPoolExecutor(max_workers=2, thread_name_prefix=f"avatar-prep-{job_id}") as pool:
            img_future = pool.submit(self._presenter_portrait, job)
            vo_future = pool.submit(_voice)
            img_bytes, img_ctype = img_future.result()
            vo_path, _ = vo_future.result()

        from video.providers.fal_provider import AUDIO_LENGTH_AVATAR_MODELS, H3_LIPSYNC_MIN_AUDIO_SECONDS

        if str(job.get("model")) in AUDIO_LENGTH_AVATAR_MODELS:
            # H3 Lip Sync rejects audio under 5 s: pad with silence (as the reel path does) and send a small MP3.
            from video.composer import ffmpeg_bin

            padded = self.storage.job_dir(job_id) / "avatar_audio.mp3"
            proc = subprocess.run(
                [ffmpeg_bin(), "-y", "-v", "error", "-i", str(vo_path),
                 "-af", f"apad=whole_dur={H3_LIPSYNC_MIN_AUDIO_SECONDS + 0.05:.2f}",
                 "-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "128k", str(padded)],
                capture_output=True,
                timeout=60,
                check=False,
            )
            if proc.returncode == 0 and padded.is_file():
                return img_bytes, img_ctype, padded.read_bytes(), "audio/mpeg"
            raise VideoProviderError("Could not prepare the presenter audio.", code="audio_error", retryable=True)
        return img_bytes, img_ctype, vo_path.read_bytes(), "audio/wav"

    def _submit_job(self, job: dict[str, Any]) -> tuple[str, list[str]]:
        settings = job.get("settings") or {}
        mode = job["generation_mode"]
        model = job["model"]
        approved = bool(job.get("cost_approved"))
        duration = settings.get("duration")
        resolution = settings.get("resolution")
        prompt_enhance = bool(settings.get("prompt_enhance", False))
        seed = settings.get("seed")

        if mode == "text_to_video":
            sub = self.provider.submit_text_to_video(
                TextToVideoRequest(
                    model=model,
                    prompt=job["prompt"],
                    duration=int(duration) if duration is not None else None,
                    resolution=str(resolution) if resolution else None,
                    aspect_ratio=str(settings.get("aspect_ratio") or "16:9"),
                    seed=int(seed) if seed is not None else None,
                    prompt_enhance=prompt_enhance,
                    approved=approved,
                    max_spend_usd=float(job["estimated_cost_usd"]),
                )
            )
        elif mode == "image_to_video":
            img_bytes, ctype = self._load_source_image_bytes(job)
            sub = self.provider.submit_image_to_video(
                ImageToVideoRequest(
                    model=model,
                    prompt=job["prompt"],
                    image_bytes=img_bytes,
                    image_content_type=ctype,
                    end_image_url=settings.get("end_image_url"),
                    duration=int(duration) if duration is not None else None,
                    resolution=str(resolution) if resolution else None,
                    seed=int(seed) if seed is not None else None,
                    prompt_enhance=prompt_enhance,
                    approved=approved,
                    max_spend_usd=float(job["estimated_cost_usd"]),
                )
            )
        elif mode == "talking_avatar":
            from video.persona import avatar_motion_prompt, resolve_persona

            # Cast first (single decision), then portrait + voice in parallel both read the cached cast.
            cast = self._voice_cast(job)
            img_bytes, img_ctype, vo_bytes, vo_ctype = self._prepare_talking_avatar_inputs(job)
            avatar_prompt = self._presenter_motion_prompt(job, avatar_motion_prompt(
                resolve_persona(cast.gender, cast.age_group), personality=cast.personality
            ))
            sub = self.provider.submit_talking_avatar(
                TalkingAvatarRequest(
                    model=model,
                    prompt=avatar_prompt,
                    image_bytes=img_bytes,
                    image_content_type=img_ctype,
                    audio_bytes=vo_bytes,
                    audio_content_type=vo_ctype,
                    duration=int(duration) if duration is not None else None,
                    resolution=str(resolution) if resolution else None,
                    approved=approved,
                    max_spend_usd=float(job["estimated_cost_usd"]),
                )
            )
        else:
            raise ValueError(f"Unsupported generation_mode: {mode}")

        return sub.request_id, list(sub.uploaded_input_urls)

    @staticmethod
    def _bottom_captions_planned(settings: dict[str, Any]) -> bool:
        """True when auto-compose will burn bottom captions, so animated art must leave that band clear."""
        if not settings.get("auto_compose"):
            return False
        sub_lang = str(settings.get("subtitle_language") or "none").strip().lower()
        position = str(settings.get("subtitle_position") or "bottom").strip().lower()
        return sub_lang in ("en", "ar", "both") and position == "bottom"

    def _process_animated_job(self, job: dict[str, Any]) -> str:
        job_id = int(job["id"])
        company_id = int(job["company_id"])
        settings = job.get("settings") or {}
        if not jobs.mark_submitting(job_id):
            return jobs.finalize_lost_claim(job_id)
        try:
            company = db.get_company(company_id)
            plan = plan_animated_scenes(
                company,
                prompt=job["prompt"],
                animation_style=str(settings.get("animation_style") or "brand_intro"),
                visual_theme=str(settings.get("visual_theme") or "executive_navy"),
                duration=int(settings.get("duration") or 5),
                aspect_ratio=str(settings.get("aspect_ratio") or "16:9"),
            )
            jobs.mark_downloading(job_id)
            storage_key, dest_path = self.storage.asset_path(job_id, "output.mp4")
            work_dir = self.storage.job_dir(job_id) / "anim_frames"

            def _is_cancelled() -> bool:
                cur = jobs.get_job(job_id)
                return bool(cur and cur["status"] in (jobs.STATUS_CANCEL_REQUESTED, jobs.STATUS_CANCELLED))

            is_3d = plan.animation_style == CHARACTER_3D_STYLE
            if is_3d:
                render_res = self._render_character3d_job(job, company, plan, dest_path, _is_cancelled)
            elif plan.animation_style == CARTOON_CHARACTER_STYLE:
                render_res = self._render_cartoon_job(job, company, plan, dest_path, work_dir, _is_cancelled)
            else:
                render_res = render_animated_video(
                    company=company,
                    plan=plan,
                    output_path=dest_path,
                    work_dir=work_dir,
                    cancel_check=_is_cancelled,
                    caption_safe=self._bottom_captions_planned(settings),
                )
            size_bytes, sha256 = storage.validate_video_file(render_res.output_path)
            jobs.create_video_asset(
                job_id=job_id,
                company_id=company_id,
                asset_type="video",
                storage_key=storage_key,
                content_type="video/mp4",
                size_bytes=size_bytes,
                sha256=sha256,
            )
            self._auto_postprocess(job, render_res.output_path)
            # 3D presenter spend (images, script, voice) is recorded as it happens via jobs.record_spend.
            return jobs.mark_completed(job_id, actual_cost_usd=None if is_3d else 0.0)
        except AnimatedCancelledError:
            jobs.mark_cancelled(job_id, "Animated rendering cancelled by user.")
            return jobs.STATUS_CANCELLED
        except ComposerMissingDependencyError as exc:
            return jobs.mark_failed_or_retry(
                job_id,
                error_code="missing_ffmpeg",
                error_message=str(exc),
                retryable=False,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Animated video job %s failed: %s", job_id, exc)
            return jobs.mark_failed_or_retry(
                job_id,
                error_code="animated_render_error",
                error_message=f"Animated rendering failed: {exc}",
                retryable=False,
            )

    def _render_cartoon_job(self, job: dict[str, Any], company: dict[str, Any] | None, plan: Any, dest_path: Any,
                            work_dir: Any, is_cancelled: Any) -> Any:
        """Cartoon presenter: synthesize the voiceover FIRST (lip sync needs the real audio), stretch the
        scenes if the narration runs long, then render. ``_auto_postprocess`` later reuses the same
        voiceover.wav and cached spoken script for the mix and the captions."""
        from video.animated.cartoon import fit_plan_to_voiceover, render_cartoon_video, resolve_character_kind
        from video.voiceover import VoiceoverError

        job_id = int(job["id"])
        settings = job.get("settings") or {}
        choice = str(settings.get("cartoon_character") or "auto").strip().lower()
        vo_lang = str(settings.get("voiceover_language") or "none").strip().lower()
        voice_gender = str(settings.get("voice_gender") or "auto").strip().lower()
        vo_path = None
        if settings.get("auto_compose") and vo_lang in ("en", "ar"):
            vjob = job
            if choice in ("male", "female") and voice_gender == "auto":
                # The narrator must sound like the presenter on screen.
                vjob = {**job, "settings": {**settings, "voice_gender": choice}}
            total = sum(float(s.duration_seconds) for s in plan.scenes)
            try:
                script = self._clean_spoken_script(
                    str(job["prompt"]), total, company=company, lang=vo_lang, job_id=job_id,
                    words_per_second=self._words_per_second(settings),
                )
                vo_path, vo_secs = self._synthesize_voiceover(vjob, script, lang=vo_lang,
                                                              default_gender=choice if choice in ("male", "female") else "male")
                plan = fit_plan_to_voiceover(plan, float(vo_secs or 0.0))
                voice_gender = str(getattr(self._voice_cast(vjob, lang=vo_lang), "gender", "") or voice_gender)
            except (VoiceoverError, Exception) as exc:  # noqa: BLE001 - the picture still renders without a voice
                logger.warning("Cartoon voiceover skipped for job %s: %s", job_id, exc)
                vo_path = None
        character = resolve_character_kind(choice, voice_gender=voice_gender)
        return render_cartoon_video(
            company=company,
            plan=plan,
            output_path=dest_path,
            work_dir=work_dir,
            character=character,
            voiceover_path=vo_path,
            cancel_check=is_cancelled,
            caption_safe=self._bottom_captions_planned(settings),
        )

    def _render_character3d_job(self, job: dict[str, Any], company: dict[str, Any] | None, plan: Any, dest_path: Any,
                                is_cancelled: Any) -> Any:
        """Realistic 3D presenter: character pack + brand sets (generated once, cached), an AI-planned script
        whose on-screen callouts are words the presenter says, a voice cast to the character's gender and
        age, word timings from the real audio, then a local render with lip sync and gestures.

        ``_auto_postprocess`` reuses the same voiceover.wav for the mix and skips subtitle burning (the
        captions are already drawn word-by-word in the picture)."""
        import json as _json

        from video.animated.backdrops import ensure_backdrops
        from video.animated.character_pack import ensure_pack
        from video.animated.studio3d import StudioPlan, plan_beats, render_character3d_video
        from video.animated.visemes import word_timings
        from video.pricing import default_max_spend_usd

        job_id = int(job["id"])
        settings = job.get("settings") or {}
        gender = str(settings.get("character_gender") or "male")
        age = str(settings.get("presenter_age") or "middle")
        lang = str(settings.get("voiceover_language") or "en")
        lang = lang if lang in ("en", "ar") else "en"
        aspect = str(settings.get("aspect_ratio") or "9:16")
        duration = float(settings.get("duration") or 20)
        from video.voiceover import free_mode

        free = free_mode()
        # Free mode: $0 budget, so only character packs / sets already on disk are used (never generated).
        budget = 0.0 if free else default_max_spend_usd()
        spent = {"usd": float(job.get("actual_cost_usd") or 0.0)}

        def _charge(label: str, usd: float) -> None:
            spent["usd"] += usd
            jobs.record_spend(job_id, usd)
            logger.info("Job %s 3D presenter spend: %s $%.4f", job_id, label, usd)

        pack, _ = ensure_pack(gender, age, max_spend_usd=max(0.0, budget - spent["usd"]), on_cost=_charge)
        if is_cancelled():
            raise AnimatedCancelledError("3D character rendering cancelled.")
        backdrops, _ = ensure_backdrops(company, aspect, max_spend_usd=max(0.0, budget - spent["usd"]), on_cost=_charge)

        # Script + beats (cached in the job folder so retries and the mix step use the very same words).
        job_dir = self.storage.job_dir(job_id)
        plan_file = job_dir / "studio3d_plan.json"
        splan: StudioPlan | None = None
        if plan_file.is_file():
            try:
                splan = StudioPlan.from_json(plan_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                splan = None
        if splan is None:
            llm = self._script_llm_client()
            chat = None
            if llm is not None:
                client, model = llm

                def _llm_chat(system: str, user: str) -> str:
                    resp = client.chat.completions.create(
                        model=model,
                        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                        temperature=0.6,
                        max_tokens=1400,
                        response_format={"type": "json_object"},
                    )
                    return resp.choices[0].message.content or ""

                chat = _llm_chat

            fallback_script = ""
            if llm is None:
                fallback_script = self._clean_spoken_script(
                    str(job["prompt"]), duration, company=company, lang=lang, job_id=None,
                    words_per_second=self._words_per_second(settings),
                )
            splan = plan_beats(
                chat=chat,
                company=company,
                prompt=str(job["prompt"]),
                seconds=duration,
                language=lang,
                words_per_second=self._words_per_second(settings),
                fallback_script=fallback_script,
                fallback_headlines=[s.headline for s in plan.scenes],
                fallback_callouts=[list(s.bullets) for s in plan.scenes],
            )
            job_dir.mkdir(parents=True, exist_ok=True)
            plan_file.write_text(splan.to_json(), encoding="utf-8")
            (job_dir / f"spoken_script_{lang}.txt").write_text(splan.script, encoding="utf-8")

        # The narrator IS the presenter: cast the voice from the character's gender and age.
        vjob = {
            **job,
            "generation_mode": "talking_avatar",
            "settings": {**settings, "voice_gender": gender, "presenter_age": age},
        }
        vo_path, vo_secs = self._synthesize_voiceover(vjob, splan.script, lang=lang, default_gender=gender)
        charged_marker = job_dir / "studio3d_voice_charged"
        if not charged_marker.exists():
            # Script LLM call (~$0.002) + TTS (gpt-4o-mini-tts ~$0.015/min, ElevenLabs on fal similar): once per job.
            # Free mode uses the Gemini free tier for both: $0.
            _charge("script+voice", 0.0 if free else round(0.002 + float(vo_secs or 0.0) / 60.0 * 0.015, 4))
            try:
                charged_marker.write_text("1", encoding="utf-8")
            except OSError:
                pass
        if is_cancelled():
            raise AnimatedCancelledError("3D character rendering cancelled.")
        words, loudness, method = word_timings(vo_path, splan.script, language=lang)
        logger.info("Job %s 3D presenter: %d words timed via %s, %.1fs narration, %d beats",
                    job_id, len(words), method, vo_secs, len(splan.beats))
        try:
            (job_dir / "studio3d_words.json").write_text(
                _json.dumps([[w.text, w.start, w.end] for w in words], ensure_ascii=False), encoding="utf-8"
            )
        except OSError:
            pass
        return render_character3d_video(
            company=company,
            plan=splan,
            words=words,
            loudness=loudness,
            audio_seconds=float(vo_secs or 0.0),
            pack=pack,
            backdrops=backdrops,
            aspect_ratio=aspect,
            output_path=dest_path,
            cancel_check=is_cancelled,
            voice_path=vo_path,
            mouth=str(settings.get("presenter_mouth") or "") or None,  # default: PRESENTER_MOUTH env, else still
            show_captions=str(settings.get("subtitle_language") or lang or "en").strip().lower() in ("en", "ar"),
        )

    @staticmethod
    def _cancel_checker(job_id: int, min_interval: float = 1.0) -> Any:
        """Callable reporting whether the user cancelled; hits the DB at most once per `min_interval` s
        (providers call it per download chunk)."""
        state = {"at": 0.0, "value": False}

        def _check() -> bool:
            now = time.monotonic()
            if not state["value"] and now - state["at"] >= min_interval:
                state["at"] = now
                latest = jobs.get_job(job_id)
                state["value"] = bool(
                    latest and latest["status"] in (jobs.STATUS_CANCEL_REQUESTED, jobs.STATUS_CANCELLED)
                )
            return bool(state["value"])

        return _check

    def _process_openai_video_job(self, job: dict[str, Any]) -> str:
        from pathlib import Path
        from video.providers.openai_video_provider import OpenAIVideoProvider

        job_id = int(job["id"])
        company_id = int(job["company_id"])
        settings = job.get("settings") or {}
        if not jobs.mark_submitting(job_id):
            return jobs.finalize_lost_claim(job_id)

        company = db.get_company(company_id)
        duration = int(settings.get("duration") or 15)
        aspect_ratio = str(settings.get("aspect_ratio") or "9:16")
        video_mode = str(settings.get("video_mode") or "realistic")
        platform = str(settings.get("target_platform") or "facebook_page")
        prompt = str(job.get("prompt") or "")

        _is_cancelled = self._cancel_checker(job_id)

        dest_key, dest_path = self.storage.asset_path(job_id, "output.mp4")
        work_dir = self.storage.job_dir(job_id) / "openai_work"
        try:
            sub_rec = jobs.begin_scene_submission(job_id, 0, "openai_video")
            if sub_rec["status"] == "completed" and sub_rec.get("local_asset_path") and Path(str(sub_rec["local_asset_path"])).exists():
                dest_path = Path(str(sub_rec["local_asset_path"]))
            else:
                jobs.mark_downloading(job_id)
                OpenAIVideoProvider().render_video(
                    prompt=prompt,
                    company=company,
                    video_mode=video_mode,
                    platform=platform,
                    duration=duration,
                    aspect_ratio=aspect_ratio,
                    output_path=dest_path,
                    work_dir=work_dir,
                    cancel_check=_is_cancelled,
                )
                jobs.mark_scene_completed(job_id, 0, str(dest_path))
            size_bytes, sha256 = storage.validate_video_file(dest_path)
            jobs.create_video_asset(
                job_id=job_id,
                company_id=company_id,
                asset_type="video",
                storage_key=dest_key,
                content_type="video/mp4",
                size_bytes=size_bytes,
                sha256=sha256,
            )
            self._auto_postprocess(job, dest_path)
            return jobs.mark_completed(job_id)
        except VideoProviderError as exc:
            return jobs.mark_failed_or_retry(
                job_id,
                error_code=exc.code,
                error_message=str(exc),
                retryable=exc.retryable,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("OpenAI video job %s failed: %s", job_id, exc)
            return jobs.mark_failed_or_retry(
                job_id,
                error_code="openai_video_error",
                error_message=f"OpenAI custom video failed: {exc}",
                retryable=False,
            )

    @staticmethod
    def _record_footage_sources(job_id: int, work: Any) -> None:
        """B-18 / F-35: save where every clip came from and under which licence, so the video can prove it."""
        import json
        licences = {
            "pexels": ("Stock video (Pexels)", "Pexels License: free for commercial use, no attribution required"),
            "pixabay": ("Stock video (Pixabay)", "Pixabay Content License: free for commercial use"),
            "post": ("Your image post", "Made for you by Taslim; yours to use"),
            "mine": ("Your own footage", "Uploaded by you; you confirmed you hold the rights"),
            "client": ("Your own footage", "Uploaded by you; you confirmed you hold the rights"),
            "library": ("Taslim picture library", "Licensed to Taslim for client videos"),
            "ai": ("AI generated for this video", "Generated for you; no third-party rights"),
            "fal": ("AI generated for this video", "Generated for you; no third-party rights"),
            "motion": ("AI motion from your post picture", "Generated for you from your own picture"),
            "cloudflare": ("AI picture made for this video (Cloudflare Workers AI)", "Generated for you; no third-party rights"),
            "higgsfield": ("AI video made for this video (Higgsfield)", "Generated for you; no third-party rights"),
        }
        rows: list[dict[str, Any]] = []
        try:
            for vis in sorted(work.rglob("visuals.json")):
                data = json.loads(vis.read_text(encoding="utf-8"))
                for key, item in sorted(data.items()):
                    if not isinstance(item, dict):
                        continue
                    src = str(item.get("source") or "").lower()
                    base = next((k for k in licences if k in src), "")
                    label, lic = licences.get(base, (src.title() or "Unknown", "Check before publishing"))
                    if "motion" in str(item.get("path") or ""):
                        label, lic = licences["motion"]
                    rows.append({"scene": key, "source": label, "licence": lic,
                                 "credit": str(item.get("credit") or ""), "kind": str(item.get("kind") or "")})
        except Exception:  # noqa: BLE001
            logger.debug("Footage sources not recorded for job %s", job_id, exc_info=True)
        if not rows:
            return
        try:
            with db.session() as conn:
                row = conn.execute("SELECT settings_json FROM video_jobs WHERE id = ?", (job_id,)).fetchone()
                settings = json.loads((row[0] if row else None) or "{}")
                settings["footage_sources"] = rows[:40]
                conn.execute("UPDATE video_jobs SET settings_json = ? WHERE id = ?",
                             (json.dumps(settings, ensure_ascii=False), job_id))
        except Exception:  # noqa: BLE001
            logger.debug("Footage sources not saved for job %s", job_id, exc_info=True)

    def _process_free_engine_job(self, job: dict[str, Any]) -> str:
        """$0 video from the free engine (``video_engine``): realistic footage, or a talking 2D / 3D character.

        The engine writes the finished MP4 itself (voice, word-by-word captions, music), so the composer's
        post-processing is skipped. A retry resumes from the plan and voice saved in the job folder."""
        import json
        from pathlib import Path

        from video_engine.caption_extractor import extract_content_package, extract_explicit_caption
        from video_engine.creative_planner import build_production_plan, resolve_effective_engine_style
        from video_engine.errors import FreeVideoError
        from video_engine.pipeline import render_scene_video

        job_id = int(job["id"])
        company_id = int(job["company_id"])
        settings = job.get("settings") or {}
        if not jobs.mark_submitting(job_id):
            return jobs.finalize_lost_claim(job_id)
        from video_engine.motion import CURRENT_JOB_ID

        CURRENT_JOB_ID.set(job_id)  # motion clips paid by the platform are recorded on this job
        _is_cancelled = self._cancel_checker(job_id, min_interval=0.0)
        company = db.get_company(company_id)
        raw_prompt = str(job.get("prompt") or "")
        extracted_caption = extract_explicit_caption(main_description=raw_prompt)
        content_pkg = extract_content_package(main_description=raw_prompt)
        visual_prompt = (
            extracted_caption.stripped_description.strip()
            or content_pkg.voiceover_script
            or content_pkg.video_title
            or raw_prompt
        )

        raw_vo_lang = str(settings.get("voiceover_language") or "en").strip().lower()
        voiceover_enabled = raw_vo_lang != "none"
        lang = raw_vo_lang if raw_vo_lang in ("en", "ar") else "en"
        raw_sub_lang = str(
            settings.get("subtitle_language")
            or settings.get("subtitles")
            or (lang if voiceover_enabled else "none")
        ).strip().lower()
        sub_lang = raw_sub_lang if raw_sub_lang in ("en", "ar", "none") else "none"
        character = str(settings.get("character") or "male")
        raw_engine_style = str(settings.get("engine_style") or "").strip().lower()
        raw_video_mode = str(settings.get("video_mode") or "").strip().lower()
        raw_anim_style = str(settings.get("animation_style") or "").strip().lower()
        # The concrete style the client picked ("2d" / "3d" / ...) wins over the generic "animated" mode, otherwise a
        # 2D Character Animation job without an animation_style setting was rendered in 3D.
        ui_mode = (raw_engine_style if raw_engine_style in ("2d", "3d", "glass_promo", "commercial_3d")
                   else (raw_video_mode or raw_engine_style or "animated"))
        style = resolve_effective_engine_style(ui_mode, raw_anim_style)

        # Build the unified ProductionPlan once and persist it for full auditability.
        plan = build_production_plan(
            company_id=company_id,
            description=visual_prompt,
            project_id=settings.get("project_id"),
            platform=str(settings.get("platform") or "linkedin"),
            ui_video_mode=ui_mode,
            ui_animation_style=raw_anim_style,
            ui_duration=int(round(float(settings.get("duration") or 20))),
            ui_aspect_ratio=str(settings.get("aspect_ratio") or "9:16"),
            ui_language=lang,
            ui_subtitles=sub_lang != "none",
            ui_music=str(settings.get("background_music") or "none").lower() != "none",
            character_ids=settings.get("character_ids"),
        )
        # Keep the worker's style strictly aligned with the resolved engine style (no silent 2D downgrade).
        style = resolve_effective_engine_style(
            plan.requirements.video_mode if plan.requirements.video_mode != "talking_avatar" else "3d",
            plan.requirements.animation_style,
        )

        music: Path | None = None
        music_name = Path(str(settings.get("background_music") or "none")).name  # a bare file name only
        if music_name and music_name.lower() != "none":
            music_root = Path(__file__).resolve().parent.parent / "assets" / "music"
            candidates = [music_root / music_name]
            if not Path(music_name).suffix:
                candidates.extend(music_root / f"{music_name}{ext}" for ext in (".wav", ".mp3", ".m4a"))
            music = next((c for c in candidates if c.is_file()), None)
        dest_key, dest_path = self.storage.asset_path(job_id, "output.mp4")
        job_dir = self.storage.job_dir(job_id)
        try:
            job_dir.mkdir(parents=True, exist_ok=True)
            (job_dir / "production_plan.json").write_text(
                json.dumps(plan.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            if extracted_caption.is_explicit:
                (job_dir / "extracted_caption.json").write_text(
                    json.dumps(extracted_caption.to_dict(), ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
        except OSError:
            pass
        try:
            from video.composer import check_ffmpeg_available

            check_ffmpeg_available()  # a clear "install FFmpeg" error instead of a failed render
            approved_board = str(settings.get("storyboard_plan") or "")
            if approved_board:  # D-06: the render follows the storyboard the client approved
                from video import storyboard as _sb

                _sb.write_for_render(job_dir / "free_work", approved_board)
            jobs.mark_downloading(job_id)
            if _is_cancelled():
                jobs.mark_cancelled(job_id, "Cancelled by user.")
                return jobs.STATUS_CANCELLED
            res = render_scene_video(
                company=company,
                brief=visual_prompt,
                output_path=Path(dest_path),
                aspect_ratio=plan.requirements.aspect_ratio,
                seconds=float(plan.requirements.duration),
                language=plan.language,
                voice_gender=character,
                voice_personality=str(settings.get("voice_personality") or settings.get("voice_tone") or "auto"),
                style=style,
                character=character,
                work_dir=job_dir / "free_work",
                music=music,
                strict_style=True,
                locked_voiceover=(
                    _approved_script(settings) or
                    (plan.requirements.voiceover if (voiceover_enabled and plan.requirements.locked_voiceover) else "")),
                locked_tagline=plan.requirements.tagline if plan.requirements.locked_tagline else "",
                production_plan=plan,
                voiceover_enabled=voiceover_enabled,
                subtitle_language=sub_lang,
                footage_source=str(settings.get("footage_source") or "stock"),
                linked_post=self._linked_post(job),
            )
            if _is_cancelled():
                jobs.mark_cancelled(job_id, "Cancelled by user.")
                return jobs.STATUS_CANCELLED
            try:
                (job_dir / f"spoken_script_{plan.language}.txt").write_text(res.script, encoding="utf-8")
            except OSError:
                pass
            if res.style != style:
                raise FreeVideoError(
                    f"Requested style '{style}' was not honored (renderer returned '{res.style}'). Refusing silent fallback."
                )
            try:
                (job_dir / "render_report.json").write_text(
                    json.dumps(
                        {
                            "job_id": job_id,
                            "requested_style": style,
                            "rendered_style": res.style,
                            "plan_validation_status": plan.validation_status,
                            "production_plan_used": bool(getattr(res, "production_plan_used", False)),
                            "scene_count": len(plan.scenes),
                            "environments": [s.environment for s in plan.scenes],
                            "qc_overall_status": (res.qc_report or {}).get("overall_status"),
                            "voiceover_enabled": voiceover_enabled,
                            "voiceover_language": "none" if not voiceover_enabled else plan.language,
                            "subtitle_language": sub_lang,
                            "caption_source": extracted_caption.source,
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    encoding="utf-8",
                )
            except OSError:
                pass
            size_bytes, sha256 = storage.validate_video_file(res.path)
            jobs.create_video_asset(
                job_id=job_id,
                company_id=company_id,
                asset_type="video",
                storage_key=dest_key,
                content_type="video/mp4",
                size_bytes=size_bytes,
                sha256=sha256,
            )
            # Closed-caption file for platform uploads (captions are also drawn in the picture, so the
            # .ass styling file is not registered: re-editing with it would burn the captions twice).
            srt_file = Path(res.path).with_suffix(".srt")
            if srt_file.is_file():
                srt = srt_file.read_bytes()
                srt_key, _ = self.storage.asset_path(job_id, "subtitles.srt")
                self.storage.put_bytes(srt_key, srt)
                jobs.create_video_asset(
                    job_id=job_id, company_id=company_id, asset_type="subtitles_srt", storage_key=srt_key,
                    content_type="text/plain; charset=utf-8", size_bytes=len(srt),
                    sha256=hashlib.sha256(srt).hexdigest(),
                )
            self._record_footage_sources(job_id, job_dir / "free_work")
            # Free engine: keep any motion-clip spend already recorded on the job; otherwise it cost nothing.
            with db.session() as conn:
                conn.execute("UPDATE video_jobs SET actual_cost_usd = 0 WHERE id = ? AND actual_cost_usd IS NULL",
                             (job_id,))
            return jobs.mark_completed(job_id)
        except ComposerMissingDependencyError as exc:
            return jobs.mark_failed_or_retry(job_id, error_code="missing_ffmpeg", error_message=str(exc), retryable=False)
        except FreeVideoError as exc:
            return jobs.mark_failed_or_retry(
                job_id, error_code="free_engine_error", error_message=str(exc), retryable=True,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Free engine job %s failed: %s", job_id, exc)
            return jobs.mark_failed_or_retry(
                job_id,
                error_code="free_engine_error",
                error_message=f"The free video couldn't be made: {exc}",
                retryable=False,
            )

    def _process_stock_job(self, job: dict[str, Any]) -> str:
        from video.providers.stock_provider import StockVideoProvider

        job_id = int(job["id"])
        company_id = int(job["company_id"])
        settings = job.get("settings") or {}
        if not jobs.mark_submitting(job_id):
            return jobs.finalize_lost_claim(job_id)

        company = db.get_company(company_id)
        duration = int(settings.get("duration") or 15)
        aspect_ratio = str(settings.get("aspect_ratio") or "16:9")
        prompt = str(job.get("prompt") or "")

        _is_cancelled = self._cancel_checker(job_id)

        dest_key, dest_path = self.storage.asset_path(job_id, "output.mp4")
        work_dir = self.storage.job_dir(job_id) / "stock_work"
        try:
            jobs.mark_downloading(job_id)
            StockVideoProvider().render_realistic_video(
                prompt=prompt,
                company=company,
                duration=duration,
                aspect_ratio=aspect_ratio,
                output_path=dest_path,
                work_dir=work_dir,
                cancel_check=_is_cancelled,
            )
            size_bytes, sha256 = storage.validate_video_file(dest_path)
            jobs.create_video_asset(
                job_id=job_id,
                company_id=company_id,
                asset_type="video",
                storage_key=dest_key,
                content_type="video/mp4",
                size_bytes=size_bytes,
                sha256=sha256,
            )
            self._auto_postprocess(job, dest_path)
            return jobs.mark_completed(job_id)
        except VideoProviderError as exc:
            return jobs.mark_failed_or_retry(
                job_id,
                error_code=exc.code,
                error_message=str(exc),
                retryable=exc.retryable,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Stock video job %s failed: %s", job_id, exc)
            return jobs.mark_failed_or_retry(
                job_id,
                error_code="stock_render_error",
                error_message=f"Stock realistic video failed: {exc}",
                retryable=False,
            )

    def _plan_dynamic_commercial_beats(
        self,
        job: dict[str, Any],
        company: dict[str, Any] | None,
        scene_count: int,
        spoken_seconds: float | None = None,
        clip_seconds: int = 5,
    ) -> dict[str, Any]:
        """Plan distinct moving visual prompts + crisp mobile headline banners + spoken voiceover."""
        import json as _json

        job_id = int(job["id"])
        settings = job.get("settings") or {}
        target_dur = float(settings.get("target_duration") or settings.get("duration") or 15.0)
        vo_lang = str(settings.get("voiceover_language") or "en").strip().lower()
        sub_lang = str(settings.get("subtitle_language") or "en").strip().lower()
        lang = vo_lang if vo_lang in ("en", "ar") else ("ar" if sub_lang == "ar" else "en")
        cname = str((company or {}).get("company_name") or "Our Firm").strip()
        offer = str((company or {}).get("offer") or (company or {}).get("what_they_do") or "Professional Services").strip()
        raw_prompt = str(job.get("prompt") or "").strip()
        # The narration must fit the footage we will actually render (scenes + optional end card).
        spoken_seconds = float(spoken_seconds or target_dur)
        target_words = max(12, min(170, int(round(max(4.0, spoken_seconds - 0.8) * self._words_per_second(settings)))))

        # A retry must reuse the same plan: the cached voiceover and the burned-in captions come from it.
        plan_cache = self.storage.job_dir(job_id) / "beats_plan.json"
        if plan_cache.is_file():
            try:
                cached = _json.loads(plan_cache.read_text(encoding="utf-8"))
                if cached.get("voiceover_script") and len(cached.get("scenes") or []) >= scene_count:
                    return cached
            except (OSError, ValueError):
                pass

        def _remember(plan: dict[str, Any]) -> dict[str, Any]:
            try:
                plan_cache.parent.mkdir(parents=True, exist_ok=True)
                plan_cache.write_text(_json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
            return plan

        from guidelines.brand_guidelines import resolve_brand_guidelines

        dialogue_on = bool(settings.get("native_dialogue")) and vo_lang in ("en", "ar")
        low_prompt = raw_prompt.lower()
        saudi = bool(getattr(resolve_brand_guidelines(company), "require_saudi_context", False)) or (
            "saudi" in low_prompt or "riyadh" in low_prompt or "ksa" in low_prompt
        )
        setting_rule = (
            "Set in Saudi Arabia, in THIS business's own real places (see 'Where the work happens'; never a generic "
            "office unless the business works in offices) with authentic attire (white thobe and shemagh for men; "
            "abaya and modest hijab for women). "
            if saudi
            else "Set in THIS business's own real places, with its real people, tools and activities (never a "
                 "generic office unless the business works in offices). "
        )
        from video_engine.caption_extractor import extract_content_package as _ecp

        _pkg = _ecp(main_description=raw_prompt)
        locked_vo = _written_voiceover(raw_prompt)

        llm = self._script_llm_client()
        if llm is not None:
            try:
                client, model = llm
                lang_name = "Modern Standard Arabic" if lang == "ar" else "English"
                sys_msg = (
                    "You are an award-winning commercial director writing a short, premium social video ad. "
                    "Output ONLY valid JSON with keys 'voiceover_script', 'narrator', 'cast' and 'scenes'.\n"
                    "- cast: 1 to 3 recurring on-screen people, each one line with a FIXED look reused in every "
                    "scene: gender, age, ethnicity, face (beard, glasses), exact clothing and colours (e.g. 'Khalid: "
                    "Saudi man, about 45, short grey beard, white thobe, red-and-white shemagh with black agal'). "
                    + ("Stylised 3D animated characters (modern animated film), consistent designs.\n"
                       if str(settings.get("visual_look") or "") == "animated_3d" else "Real people, never cartoons.\n") +
                    f"- voiceover_script: at most {target_words} words in {lang_name}; the exact words a human narrator "
                    "says. Natural, conversational, confident; hook first, one concrete benefit, clear call to action. "
                    "Never read production notes, timings, captions or developer instructions from the brief.\n"
                    "- narrator: object with 'gender' (male|female), 'age_group' (young|middle|senior) and "
                    "'personality' (authoritative|professional|warm|friendly|energetic|calm|premium|inspiring): "
                    "the voice that best fits THIS content, audience and platform (there is no on-screen presenter).\n"
                    f"- scenes: exactly {scene_count} items, in story order (problem -> solution -> outcome/CTA), "
                    "each a visibly different shot (new location, action or camera angle). "
                    "Each item has 'headline' (max 5 words), 'subtext' (max 8 words) and 'visual_prompt'. "
                    "Headlines and subtexts are viewer-facing marketing copy shown on screen: if the brief lists "
                    "exact on-screen copy, use it in order; never mention the video itself, its length, format, "
                    "aspect ratio, platform, scenes, the brief or any production term (e.g. no 'Square Video', "
                    "'20-second', 'LinkedIn video', 'Developer brief').\n"
                    "- FOLLOW THE BRIEF: its messages, facts, names and order come first. If it describes scenes or "
                    "what is seen, make one scene per described part in that order and show exactly that. Otherwise "
                    "show this business's own work: its places, people, tools and activities, and for the problem "
                    "scene the customer's real everyday problem in their own workplace.\n"
                    + (f"- THE SPOKEN WORDS ARE FIXED: voiceover_script must be exactly: {locked_vo}\n" if locked_vo else "")
                    + "- visual_prompt: one vivid paragraph for a photoreal text-to-video model describing CONTINUOUS "
                    f"MOTION for {int(clip_seconds)} seconds: who is in frame (age, attire), what they physically do (walking, gesturing, "
                    "shaking hands, typing, pointing at a screen, laughing), and a specific camera move (slow dolly-in, "
                    "tracking shot, orbit, handheld follow, crane down). " + setting_rule + "Natural light, shallow "
                    "depth of field, 35mm film look. Keep the same lead characters across scenes for continuity. "
                    "Absolutely no on-screen text, letters, logos, screens with readable words, or watermarks."
                )
                if dialogue_on:
                    line_words = max(5, int(clip_seconds * 2.2) - 1)
                    sys_msg += (
                        "\n- SPEAKING SCENES: the cast speak to camera; there is no narrator. Every scene also has "
                        f"'speaker' (a cast name) and 'line': the exact words that person says on camera in {lang_name}, "
                        f"at most {line_words} words, one natural sentence that fits {int(clip_seconds)} seconds. The lines "
                        "together tell the story in order and the last line is the call to action with the company name. "
                        "In visual_prompt the speaker faces the camera (or a colleague) with the face and mouth clearly "
                        "visible, medium shot. voiceover_script = all lines joined in order."
                    )
                resp = client.chat.completions.create(
                    model=model,
                    response_format={"type": "json_object"},
                    messages=[
                        {"role": "system", "content": sys_msg},
                        {"role": "user", "content": (
                            f"Company: {cname}\nOffer: {offer}\n{_business_context_safe(company)}\n"
                            f"Brief:\n{_brief_with_linked_post(job)[:8400]}")},
                    ],
                    temperature=0.6,
                    max_tokens=min(4000, 600 + 170 * scene_count + 2 * target_words),
                )
                parsed = _json.loads(resp.choices[0].message.content or "{}")
                narrator = parsed.get("narrator")
                if isinstance(narrator, dict):
                    # Content-aware narrator suggestion; the caster uses it for any field left on "auto".
                    try:
                        hf = self.storage.job_dir(job_id) / "narrator_hint.json"
                        hf.parent.mkdir(parents=True, exist_ok=True)
                        hf.write_text(
                            _json.dumps({k: str(narrator.get(k) or "") for k in ("gender", "age_group", "personality")}),
                            encoding="utf-8",
                        )
                    except OSError:
                        pass
                scenes = [s for s in (parsed.get("scenes") or []) if isinstance(s, dict) and s.get("visual_prompt")]
                cast_raw = parsed.get("cast") or []
                if isinstance(cast_raw, str):
                    cast_raw = [cast_raw]
                cast = [" ".join(str(c if not isinstance(c, dict) else
                                     ": ".join(str(v) for v in c.values())).split())[:220]
                        for c in cast_raw if c][:3]
                wrap = self._scene_prompt(settings)
                scenes = [{**sc, "visual_prompt": wrap(str(sc.get("visual_prompt") or ""), cast,
                                                       saudi=saudi, aspect=str(settings.get("aspect_ratio") or "16:9"))}
                          for sc in scenes]
                if dialogue_on and scenes and all(str(sc.get("line") or "").strip() for sc in scenes):
                    spoken_lang = "Arabic" if lang == "ar" else "English"
                    for sc in scenes:
                        line = " ".join(str(sc.get("line") or "").replace('"', "'").split())
                        who = " ".join(str(sc.get("speaker") or "The lead character").split())[:60]
                        sc["line"] = line
                        sc["visual_prompt"] = (
                            f"{sc['visual_prompt']} {who} speaks in {spoken_lang}, clearly and naturally, saying: "
                            f"\"{line}\" Accurate lip-sync, realistic mouth movement, clean studio-quality voice, "
                            "quiet room tone, no background music, no other voices, no subtitles."
                        )[:2400]
                    parsed["voiceover_script"] = " ".join(sc["line"] for sc in scenes)
                    parsed["dialogue"] = True
                vo_script = " ".join(str(parsed.get("voiceover_script") or "").split())
                if locked_vo and not parsed.get("dialogue"):
                    vo_script = locked_vo  # the client's own words, exactly
                vo_script = locked_vo if (locked_vo and not parsed.get("dialogue")) else \
                    self._trim_script_to_sentences(vo_script, target_words + 4)
                # Long videos ask for many scenes; a planner that returns most of them is still usable
                # (the rest are filled from the story-beat library below).
                if (
                    len(scenes) >= max(1, math.ceil(scene_count * 0.6))
                    and vo_script
                    and not self._looks_like_brief(vo_script, strict=True)
                ):
                    try:
                        cf = self.storage.job_dir(job_id) / f"spoken_script_{lang}.txt"
                        cf.parent.mkdir(parents=True, exist_ok=True)
                        cf.write_text(vo_script, encoding="utf-8")
                    except OSError:
                        pass
                    fill = self._fallback_commercial_scenes(scene_count, cname=cname, offer=offer, saudi=saudi)
                    merged = self._clean_scene_copy(scenes[:scene_count], fill)
                    merged += fill[len(merged):]
                    return _remember({
                        "voiceover_script": vo_script, "scenes": merged,
                        "dialogue": bool(parsed.get("dialogue")) and len(scenes) >= scene_count,
                    })
            except Exception as exc:  # noqa: BLE001
                logger.warning("Dynamic commercial JSON planner fallback for job %s: %s", job_id, exc)

        fallback_script = self._clean_spoken_script(
            raw_prompt,
            spoken_seconds,
            company=company,
            lang=lang,
            job_id=job_id,
            words_per_second=self._words_per_second(settings),
        )
        fallback_scenes = self._fallback_commercial_scenes(scene_count, cname=cname, offer=offer, saudi=saudi)
        fallback_scenes = [{**sc, "visual_prompt": self._scene_prompt(settings)(
            sc["visual_prompt"], [], saudi=saudi, aspect=str(settings.get("aspect_ratio") or "16:9"))}
            for sc in fallback_scenes]
        return _remember({"voiceover_script": fallback_script, "scenes": fallback_scenes})

    @staticmethod
    def _realism_prompt(visual: str, cast: list[str], *, saudi: bool, aspect: str) -> str:
        """Wrap a scene prompt for photoreal text-to-video models: live-action look, the same people in every
        scene (identical faces and clothes), authentic setting, and no text in the picture."""
        frame = {"9:16": "vertical 9:16 smartphone framing", "1:1": "square framing"}.get(aspect, "widescreen framing")
        look = (
            "Photorealistic live-action footage, real people with natural skin texture and natural expressions, "
            f"shot on a stabilised cinema camera, {frame}, soft natural window light, realistic colours, "
            "smooth dynamic camera movement (slow dolly-in, tracking shot or gentle orbit), a lively background "
            "with natural motion (colleagues walking past, city traffic, moving reflections, swaying plants), "
            "shallow depth of field."
        )
        place = (" Authentic Saudi / Gulf business setting: modern Riyadh offices with plain walls, glass and plants, "
                 "men in white thobes and shemagh or ghutra, women in abaya and hijab." if saudi else "")
        people = (" Same characters in every scene, identical faces and clothing: " + "; ".join(cast) + ".") if cast else ""
        clean = " ".join(str(visual or "").split())
        return (f"{clean} {look}{place}{people} No on-screen text, captions, logos or watermarks, and no writing, "
                "calligraphy, signs or posters on walls or screens.")[:1900]

    @staticmethod
    def _animated_prompt(visual: str, cast: list[str], *, saudi: bool, aspect: str) -> str:
        """Same scene as a modern 3D animated film shot: expressive characters with real body language,
        a moving camera and a living set (the reference look: premium studio animation, not clip art)."""
        frame = {"9:16": "vertical 9:16 framing", "1:1": "square framing"}.get(aspect, "widescreen framing")
        look = (
            "High-end 3D animated film style, Pixar-quality stylised characters with expressive faces, "
            "fluid full-body animation and natural body language (walking, gesturing while talking, turning, "
            f"nodding, laughing), {frame}, dynamic cinematic camera (tracking, dolly-in, gentle orbit), "
            "soft global illumination, rich colours, a living animated background with small moving details."
        )
        place = (" Modern Saudi / Gulf setting: stylised Riyadh offices and skyline, men in white thobes and "
                 "shemagh, women in abaya and hijab." if saudi else "")
        people = (" Same animated characters in every scene, identical design and clothing: " + "; ".join(cast) + ".") if cast else ""
        clean = " ".join(str(visual or "").split())
        return (f"{clean} {look}{place}{people} No on-screen text, captions, logos or watermarks, and no writing, "
                "calligraphy, signs or posters on walls or screens.")[:1900]

    def _scene_prompt(self, settings: dict[str, Any]):
        """The scene wrapper for this job's look: live action (default) or 3D animated characters."""
        return self._animated_prompt if str(settings.get("visual_look") or "") == "animated_3d" else self._realism_prompt

    # On-screen banner copy must be marketing copy, never the brief's production/format language.
    _BANNER_LEAK_RE = re.compile(
        r"(\b(square|portrait|landscape|vertical|horizontal|short|social|promo(tional)?)\s+(video|format|reel|clip|ad)\b"
        r"|\b\d+\s*[-\s]?\s*(seconds?|secs?|s)\b"
        r"|\b(1:1|9:16|16:9|4:5)\b"
        r"|\b(developer|creative|production)\s+brief\b|\bthe brief\b"
        r"|\b(linkedin|instagram|tiktok|facebook|youtube|snapchat)\s+(video|reel|post|ad|story)\b"
        r"|\b(on-screen (copy|text)|voice-?over|subtitles?|captions?|b-roll|end card|scene\s*\d+|production note"
        r"|visual direction|aspect ratio|call to action|cta)\b)",
        re.IGNORECASE,
    )

    @classmethod
    def _banner_text_ok(cls, text: str) -> bool:
        clean = " ".join(str(text or "").split())
        return bool(clean) and not cls._BANNER_LEAK_RE.search(clean) and not cls._looks_like_brief(clean, strict=True)

    @classmethod
    def _clean_scene_copy(cls, scenes: list[dict[str, Any]], fallback: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Keep the planner's visuals, but replace any headline/subtext that leaks brief or format words."""
        out: list[dict[str, Any]] = []
        for idx, sc in enumerate(scenes):
            fb = fallback[idx % len(fallback)] if fallback else {"headline": "", "subtext": ""}
            item = dict(sc)
            for key, max_words in (("headline", 6), ("subtext", 10)):
                val = " ".join(str(item.get(key) or "").strip().strip("\"'“”").split()[:max_words])
                item[key] = val if cls._banner_text_ok(val) else fb[key]
            out.append(item)
        return out

    @staticmethod
    def _fallback_commercial_scenes(
        scene_count: int, *, cname: str, offer: str, saudi: bool
    ) -> list[dict[str, str]]:
        """Story-beat library for when the planner is unavailable: distinct shots, hook -> ... -> CTA."""
        if saudi:
            lead = "a Saudi businessman in his forties in a white thobe and shemagh"
            team = "Saudi consultants in thobes and abayas"
            pair = "two Saudi executives in thobes"
            city = "Riyadh"
        else:
            lead = "a business owner in a tailored suit"
            team = "a diverse team of consultants in business attire"
            pair = "two professionals in business attire"
            city = "the city"
        tail = ", shallow depth of field, natural light, 35mm film look, no on-screen text"
        short_offer = (offer or "Professional services")[:45]
        beats = [
            ("Decisions can't wait", "Get it right the first time",
             f"Slow dolly-in on {lead} walking briskly through a glass-walled {city} office lobby at golden "
             f"hour, colleagues passing{tail}"),
            ("Deadlines are closing in", "Stay ahead, not behind",
             f"Handheld close-up of {lead} reviewing printed reports at a desk, turning pages and frowning, "
             f"the camera slowly pushes in{tail}"),
            (f"Meet {cname}"[:40], short_offer,
             f"Tracking shot around a bright modern boardroom as {team} discuss plans, one gestures toward a "
             f"window overlooking the {city} skyline, others nod and take notes{tail}"),
            ("Experts on your side", "Clear advice, every step",
             f"Over-the-shoulder shot of a consultant explaining a chart on a tablet to {lead}, who nods and "
             f"points at the screen, gentle orbit{tail}"),
            ("Built around your business", "Advice that fits how you work",
             f"Wide gimbal shot gliding through an open-plan office as {team} collaborate at standing desks "
             f"and walk past glass walls{tail}"),
            ("Precision you can see", "Every number checked",
             f"Macro tracking shot of hands typing on a laptop and a pen ticking items on a checklist, the "
             f"camera slides sideways{tail}"),
            ("Growth with confidence", "Plan your next move",
             f"Aerial drone shot moving forward over the {city} business district at golden hour, traffic "
             f"flowing on the avenues below{tail}"),
            ("Results you can trust", "Talk to our team today",
             f"Medium close-up of {pair} shaking hands and smiling warmly after a meeting, the camera slowly "
             f"orbits, confident celebratory mood{tail}"),
        ]
        n = max(1, int(scene_count))
        if n == 1:
            picked = [beats[0]]
        else:
            body = beats[:-1]
            picked = [body[i % len(body)] for i in range(n - 1)] + [beats[-1]]
        return [{"headline": h, "subtext": s, "visual_prompt": vp} for h, s, vp in picked]

    def _build_dialogue_track(self, job: dict[str, Any], clips: list[Any], scene_seconds: float,
                              scenes: list[dict[str, Any]]) -> float:
        """Join the speech each Veo scene rendered (trimmed/padded to the scene length) into voiceover.wav.
        The editor then mixes music under it and times subtitles to it, exactly as with a narrator."""
        from pathlib import Path

        from video.composer import ffmpeg_bin

        job_id = int(job["id"])
        work = self.storage.job_dir(job_id)
        parts: list[Path] = []
        for i, clip in enumerate(clips):
            part = work / f"dialogue_{i + 1}.wav"
            proc = subprocess.run(
                [ffmpeg_bin(), "-y", "-v", "error", "-i", str(clip), "-f", "lavfi", "-t", f"{scene_seconds:.3f}",
                 "-i", "anullsrc=r=44100:cl=mono",
                 "-filter_complex",
                 f"[0:a]aresample=44100,aformat=channel_layouts=mono,atrim=0:{scene_seconds:.3f},"
                 f"apad=whole_dur={scene_seconds:.3f}[a]",
                 "-map", "[a]", "-t", f"{scene_seconds:.3f}", "-c:a", "pcm_s16le", str(part)],
                capture_output=True, timeout=60, check=False,
            )
            if proc.returncode != 0:
                # A clip came back without sound: keep the timing with silence.
                subprocess.run(
                    [ffmpeg_bin(), "-y", "-v", "error", "-f", "lavfi", "-t", f"{scene_seconds:.3f}",
                     "-i", "anullsrc=r=44100:cl=mono", "-c:a", "pcm_s16le", str(part)],
                    capture_output=True, timeout=30, check=True,
                )
            parts.append(part)
        lst = work / "dialogue_parts.txt"
        lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
        _, dest = self.storage.asset_path(job_id, "voiceover.wav")
        subprocess.run(
            [ffmpeg_bin(), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
             "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-ar", "44100", "-c:a", "pcm_s16le", str(dest)],
            capture_output=True, timeout=120, check=True,
        )
        try:
            (work / "dialogue_script.txt").write_text(
                " ".join(str(sc.get("line") or "") for sc in scenes).strip(), encoding="utf-8")
        except OSError:
            pass
        return scene_seconds * len(clips)

    def _process_multi_scene_fal_job(self, job: dict[str, Any]) -> str:
        """Render the requested length as N footage scenes (parallel, bounded pool) with headline banners,
        plus a branded end card, voiceover, captions and music. N and the per-scene clip length come from
        the job settings written by video.pricing.multi_scene_layout (the layout the user approved)."""
        from pathlib import Path
        from video.composer import (
            ASPECT_DIMENSIONS,
            apply_banner_to_clip,
            concat_many_clips,
            render_scene_banner_png,
        )
        from video.pricing import estimate_cost as _estimate_cost
        from video.pricing import scene_concurrency

        job_id = int(job["id"])
        company_id = int(job["company_id"])
        model = str(job["model"])
        settings = job.get("settings") or {}
        aspect = str(settings.get("aspect_ratio") or "16:9")
        if aspect not in ASPECT_DIMENSIONS:
            aspect = "16:9"
        resolution = str(settings.get("resolution") or "768P")
        if settings.get("scene_clip_seconds"):
            scene_count = max(1, int(settings.get("scene_count") or 1))
            clip_seconds = int(settings["scene_clip_seconds"])
            scene_seconds = float(settings.get("scene_seconds") or clip_seconds)
            planned_cta = int(settings.get("end_card_seconds") or 0)
        else:
            # Job approved before the length-aware layout: order exactly what was approved then (N x 5 s).
            scene_count = max(2, min(4, int(settings.get("scene_count") or 3)))
            target_dur = int(settings.get("target_duration") or settings.get("duration") or (scene_count * 5))
            clip_seconds = 5
            scene_seconds = max(3.5, target_dur / float(scene_count)) if target_dur < scene_count * 5 else 5.0
            planned_cta = 5 if (target_dur - scene_count * 5) >= 3 else 0
        approved = bool(job.get("cost_approved"))
        try:
            per_scene_max = _estimate_cost(model, resolution=resolution, duration_seconds=float(clip_seconds)).estimated_total_usd
        except Exception:  # noqa: BLE001 - provider validation reports bad settings with a clear error
            per_scene_max = float(job["estimated_cost_usd"]) / float(scene_count)

        if not jobs.mark_submitting(job_id):
            return jobs.finalize_lost_claim(job_id)

        import math
        from concurrent.futures import FIRST_EXCEPTION, wait

        cleanup_urls: list[str] = []
        submitted: dict[int, str] = {}
        abort = threading.Event()
        try:
            company = db.get_company(company_id)
            # Each scene is shown for exactly scene_seconds (clips are trimmed, even when the provider
            # returns a little more), so the video runs the requested length.
            footage_seconds = scene_count * scene_seconds
            plan = self._plan_dynamic_commercial_beats(
                job, company, scene_count, spoken_seconds=footage_seconds + planned_cta,
                clip_seconds=clip_seconds,
            )
            scenes = plan["scenes"]
            # Speaking scenes (Veo 3.1): the cast say the script on camera, with native lip-synced audio.
            dialogue_on = bool(plan.get("dialogue")) and bool(settings.get("native_dialogue"))

            vo_lang = str(settings.get("voiceover_language") or "none").strip().lower()

            post_image = self._post_image_for_first_scene(job, model, aspect)

            def _run_one_scene(idx: int, sc: dict[str, Any]) -> tuple[Path, str | None, float]:
                filename = f"scene_{idx + 1}_raw.mp4"
                manifest = {"prompt": str(sc.get("visual_prompt") or job["prompt"])[:2400], "aspect": aspect}
                from_post = idx == 0 and post_image is not None
                if from_post:
                    manifest["from_post_image"] = str(post_image.name)
                if clip_seconds != 5:
                    manifest["duration"] = clip_seconds
                if dialogue_on:
                    manifest["audio"] = True
                reused = self._reusable_clip(job, filename, manifest)
                if reused is not None:
                    return Path(reused), None, 0.0
                if abort.is_set():
                    raise VideoProviderError(f"Scene {idx + 1} aborted.", code="aborted", retryable=False)
                sub_rec = jobs.begin_scene_submission(job_id, idx, model)
                for attempt in (1, 2):
                    try:
                        return _submit_and_wait(idx, sc, filename, manifest, from_post, sub_rec if attempt == 1 else {})
                    except VideoProviderError as exc:
                        # A plan-credit clip the provider gave up on (no charge for a failed render): one fresh try.
                        rid = str(submitted.get(idx) or "")
                        if attempt == 2 or exc.code != "provider_failed" or not rid.startswith("hfcli:"):
                            raise
                        logger.warning("Job %s %s failed on Higgsfield; rendering it once more.", job_id, filename)
                raise VideoProviderError(f"{filename} failed on the provider.", code="provider_failed", retryable=False)

            def _submit_and_wait(idx: int, sc: dict[str, Any], filename: str, manifest: dict[str, Any],
                                 from_post: bool, sub_rec: dict[str, Any]) -> tuple[Path, str | None, float]:
                if sub_rec.get("status") == "submitted" and sub_rec.get("provider_request_id"):
                    req_id = str(sub_rec["provider_request_id"])
                    expected_cost = 0.0
                elif from_post:
                    # The company's own image post on this message is brought to life as the opening shot, so
                    # the video starts exactly from that picture (same people, place and look).
                    from video.providers.fal_provider import H3_I2V_MODEL

                    sub = self.provider.submit_image_to_video(
                        ImageToVideoRequest(
                            model=H3_I2V_MODEL,
                            prompt=str(sc.get("visual_prompt") or job["prompt"])[:2400],
                            image_bytes=post_image.read_bytes(),
                            image_content_type="image/png" if post_image.suffix.lower() == ".png" else "image/jpeg",
                            duration=clip_seconds,
                            resolution=resolution,
                            prompt_enhance=False,
                            approved=approved,
                            max_spend_usd=per_scene_max + 0.05,
                        )
                    )
                    req_id = sub.request_id
                    jobs.mark_scene_submitted(job_id, idx, req_id)
                    expected_cost = float(getattr(sub.estimated_cost, "estimated_total_usd", 0.0) or 0.0)
                    logger.info("Job %s scene 1: animated from the linked image post %s", job_id, post_image.name)
                else:
                    sub = self.provider.submit_text_to_video(
                        TextToVideoRequest(
                            model=model,
                            prompt=str(sc.get("visual_prompt") or job["prompt"])[:2400],
                            duration=clip_seconds,
                            resolution=resolution,
                            aspect_ratio=aspect,
                            prompt_enhance=False,
                            approved=approved,
                            max_spend_usd=per_scene_max + 0.05,
                            generate_audio=dialogue_on,
                            style="animated" if str(settings.get("visual_look") or "") == "animated_3d" else "realistic",
                        )
                    )
                    req_id = sub.request_id
                    jobs.mark_scene_submitted(job_id, idx, req_id)
                    expected_cost = float(getattr(sub.estimated_cost, "estimated_total_usd", 0.0) or 0.0)
                submitted[idx] = req_id
                # Shared poller: cancels on abort/user cancel, rides out transient poll errors, records spend.
                path, url, cost = self._await_fal_result(
                    job, model, req_id, filename, abort=abort, heartbeat=idx == 0,
                    expected_cost=expected_cost,
                )
                jobs.mark_scene_completed(job_id, idx, str(path))
                self._write_clip_manifest(job, filename, manifest)
                return Path(path), url, cost

            def _voice_job() -> float:
                # Runs WHILE fal renders the scenes, so voiceover adds ~0s to the total wait.
                if vo_lang not in ("en", "ar") or dialogue_on:
                    return 0.0  # speaking scenes carry their own voices
                _, seconds = self._synthesize_voiceover(
                    job, str(plan["voiceover_script"]), lang=vo_lang, default_gender="male"
                )
                limit = footage_seconds + planned_cta - 0.2
                if seconds > limit + 0.8:  # would stretch the end card past the chosen length: shorten the words
                    try:
                        cache = self.storage.job_dir(job_id) / f"spoken_script_{vo_lang}.txt"
                        spoken = cache.read_text(encoding="utf-8").strip() if cache.is_file() else ""
                        spoken = spoken or str(plan["voiceover_script"])
                        short = self._shorten_script(job, spoken, keep_ratio=limit / seconds, lang=vo_lang)
                        if short and short != spoken:
                            cache.write_text(short, encoding="utf-8")  # subtitles follow the same words
                            _, seconds = self._synthesize_voiceover(job, short, lang=vo_lang, default_gender="male")
                    except Exception as exc:  # noqa: BLE001 - the longer voice still works (end card covers it)
                        logger.warning("Job %s voiceover could not be shortened: %s", job_id, exc)
                return seconds

            jobs.mark_processing(job_id)
            raw_results: list[tuple[Path, str | None, float]] = []
            vo_seconds = 0.0
            # Bounded: a 60 s video has 11 scenes; render a few at a time. The voiceover has its own thread
            # so it never takes (or frees) a scene slot.
            pool_size = min(scene_count, scene_concurrency())
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"voice-{job_id}") as vo_pool, \
                    ThreadPoolExecutor(max_workers=pool_size, thread_name_prefix=f"scenes-{job_id}") as pool:
                vo_future = vo_pool.submit(_voice_job)
                futs = [pool.submit(_run_one_scene, i, sc) for i, sc in enumerate(scenes)]
                done, _pending = wait(futs, return_when=FIRST_EXCEPTION)
                first_exc = next((f.exception() for f in done if f.exception() is not None), None)
                if first_exc is not None:
                    # Stop paying for sibling scenes as soon as one fails or the user cancels.
                    abort.set()
                    for f in futs:
                        f.cancel()  # scenes still waiting for a pool slot are never submitted
                    for rid in list(submitted.values()):
                        try:
                            self.provider.cancel_job(model, rid)
                        except Exception:  # noqa: BLE001
                            pass
                    raise first_exc
                raw_results = [f.result() for f in futs]
                try:
                    vo_seconds = float(vo_future.result())
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Parallel voiceover failed for job %s (will retry in post-process): %s", job_id, exc)

            jobs.mark_downloading(job_id)  # "Editing": banners, end card, captions, music
            if dialogue_on:
                try:
                    vo_seconds = self._build_dialogue_track(job, [r[0] for r in raw_results], scene_seconds, scenes)
                except Exception as exc:  # noqa: BLE001 - fall back to a narrator so the video still has a voice
                    logger.warning("Job %s dialogue track failed, using a narrator instead: %s", job_id, exc)
                    if vo_lang in ("en", "ar"):
                        _, vo_seconds = self._synthesize_voiceover(
                            job, str(plan["voiceover_script"]), lang=vo_lang, default_gender="male")
            total_actual_cost = 0.0
            bannered_clips: list[Path] = []
            tw, _ = ASPECT_DIMENSIONS[aspect]
            cta_dur = planned_cta
            # Never cut the narration mid-sentence: extend the branded end card to cover the voiceover tail.
            overhang = vo_seconds + 0.6 - (footage_seconds + cta_dur)
            if overhang > 0:
                cta_dur = min(20, max(5, int(math.ceil(cta_dur + overhang))))

            from video.animated.branding import resolve_animated_brand

            banner_kwargs: dict[str, Any] = {}
            try:
                ban_brand = resolve_animated_brand(company)
                banner_kwargs["primary_rgb"] = tuple(ban_brand.bg_top)
                banner_kwargs["accent_rgb"] = tuple(ban_brand.accent)
            except Exception as exc:  # noqa: BLE001 - default banner colours are fine
                logger.info("Job %s banner uses default colours (%s).", job_id, exc)
            try:
                ban_logo = self._resolve_official_logo_path(company)
                if ban_logo:
                    banner_kwargs["logo_path"] = Path(ban_logo)
            except Exception:  # noqa: BLE001
                pass

            for idx, (raw_clip, vid_url, cost_usd) in enumerate(raw_results):
                if vid_url:
                    cleanup_urls.append(vid_url)
                total_actual_cost += cost_usd
                sc = scenes[idx]
                banner_png = self.storage.job_dir(job_id) / f"banner_{idx + 1}.png"
                render_scene_banner_png(
                    headline=str(sc.get("headline") or ""),
                    subtext=str(sc.get("subtext") or ""),
                    width=tw,
                    dest_path=banner_png,
                    **banner_kwargs,
                )
                _, ban_dest = self.storage.asset_path(job_id, f"scene_{idx + 1}_ban.mp4")
                apply_banner_to_clip(
                    raw_clip,
                    banner_png,
                    ban_dest,
                    aspect_ratio=aspect,
                    trim_seconds=scene_seconds,
                    # Arabic headlines use middle-right / top-left; top-right always belongs to the logo.
                    rtl=vo_lang == "ar" or str(settings.get("subtitle_language") or "").lower() == "ar",
                )
                bannered_clips.append(ban_dest)

            if cta_dur >= 5:
                cta_plan = plan_animated_scenes(
                    company,
                    prompt="",
                    animation_style="brand_intro",
                    visual_theme=str(settings.get("visual_theme") or "executive_navy"),
                    duration=cta_dur,
                    aspect_ratio=aspect,
                )
                _, cta_path = self.storage.asset_path(job_id, "cta_end.mp4")
                render_animated_video(
                    company=company,
                    plan=cta_plan,
                    output_path=cta_path,
                    work_dir=self.storage.job_dir(job_id) / "cta_frames",
                    caption_safe=self._bottom_captions_planned(settings),
                )
                bannered_clips.append(cta_path)

            storage_key, dest_path = self.storage.asset_path(job_id, "output.mp4")
            concat_many_clips(bannered_clips, dest_path, aspect_ratio=aspect)
            size_bytes, sha256 = storage.validate_video_file(dest_path)
            jobs.create_video_asset(
                job_id=job_id,
                company_id=company_id,
                asset_type="video",
                storage_key=storage_key,
                content_type="video/mp4",
                size_bytes=size_bytes,
                sha256=sha256,
            )
            self._auto_postprocess(job, dest_path)
            recorded = (jobs.get_job(job_id) or {}).get("actual_cost_usd")
            final_status = jobs.mark_completed(
                job_id, actual_cost_usd=None if recorded is not None else (total_actual_cost or float(job["estimated_cost_usd"]))
            )
            self._best_effort_provider_cleanup(cleanup_urls)
            return final_status
        except VideoProviderError as exc:
            self._best_effort_provider_cleanup(cleanup_urls)
            if exc.code == "cancelled":
                jobs.mark_cancelled(job_id, "Cancelled by user; remaining fal.ai scenes were cancelled.")
                return jobs.STATUS_CANCELLED
            return jobs.mark_failed_or_retry(job_id, error_code=exc.code, error_message=str(exc), retryable=exc.retryable)
        except Exception as exc:  # noqa: BLE001
            self._best_effort_provider_cleanup(cleanup_urls)
            logger.exception("Multi-scene fal job %s failed: %s", job_id, exc)
            return jobs.mark_failed_or_retry(
                job_id,
                error_code="multi_scene_error",
                error_message=f"Dynamic multi-scene generation failed: {exc}",
                retryable=False,
            )

    # ------------------------------------------------------------------------------------------
    # Presenter reel: lip-synced presenter + B-roll cutaways, edited like a professional reel
    # ------------------------------------------------------------------------------------------

    _REEL_DEFAULT_BROLL: tuple[tuple[str, str, str], ...] = (
        (
            "Expert review",
            "مراجعة دقيقة",
            "Close tracking shot of a professional's hands reviewing printed financial charts on a glass desk, "
            "a pen tracing a rising bar chart, slow dolly-in, soft daylight, shallow depth of field",
        ),
        (
            "Team at work",
            "فريق خبير",
            "Wide gimbal shot gliding through a bright modern office, consultants walking and talking past glass "
            "walls, city skyline through the windows, natural motion",
        ),
        (
            "Trusted partner",
            "شريك موثوق",
            "Medium shot of two business professionals shaking hands across a meeting table and smiling, the "
            "camera slowly orbits, warm window light",
        ),
        (
            "Built to grow",
            "نمو مستدام",
            "Aerial drone shot moving forward over a modern business district skyline at golden hour, light "
            "traffic flowing on the avenues below",
        ),
    )

    def _reel_llm_json(self, sys_msg: str, user_msg: str, *, max_tokens: int, temperature: float = 0.6) -> dict:
        import json as _json

        llm = self._script_llm_client()
        if llm is None:
            return {}
        client, model = llm
        resp = client.chat.completions.create(
            model=model,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": sys_msg}, {"role": "user", "content": user_msg}],
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return _json.loads(resp.choices[0].message.content or "{}")

    @staticmethod
    def _reel_brief(job: dict[str, Any], company: dict[str, Any] | None) -> str:
        company = company or {}
        settings = job.get("settings") or {}
        return (
            f"Company: {str(company.get('company_name') or '').strip()}\n"
            f"Services: {str(company.get('offer') or company.get('what_they_do') or '').strip()}\n"
            f"Platform: {settings.get('target_platform') or 'social media'}\n"
            f"{_business_context_safe(company)}\n"
            f"Brief:\n{_brief_with_linked_post(job)[:8400]}"
        )

    def _plan_reel_script(
        self,
        job: dict[str, Any],
        company: dict[str, Any] | None,
        *,
        dur_s: float,
        lang: str,
        words_per_second: float,
    ) -> dict[str, Any]:
        import json as _json

        job_id = int(job["id"])
        cache = self.storage.job_dir(job_id) / "reel_script.json"
        if cache.is_file():
            try:
                cached = _json.loads(cache.read_text(encoding="utf-8"))
                if cached.get("script"):
                    return cached
            except (OSError, ValueError):
                pass
        company = company or {}
        cname = str(company.get("company_name") or "").strip()
        offer = str(company.get("offer") or company.get("what_they_do") or "").strip()
        lang_name = "Modern Standard Arabic" if lang == "ar" else "English"
        # The presenter should talk for (almost) the whole approved duration: a 5 s video with 3.7 s of
        # speech looks unfinished. ElevenLabs Turbo reads ~10% faster than the cast's nominal pace, and
        # _fit_voiceover gently speeds up anything that still runs long.
        # Calm, natural pace (about 2.3 words a second for a middle-aged presenter); never rushed.
        target_words = max(8, min(120, int(round(max(3.0, dur_s - 0.6) * words_per_second))))
        plan: dict[str, Any] | None = None
        from video_engine.caption_extractor import extract_content_package

        # Words the client wrote to be spoken ("Voiceover: ...") are said exactly as written.
        _pkg = extract_content_package(main_description=str(job.get("prompt") or ""))
        written = _written_voiceover(str(job.get("prompt") or "")).strip(' "\'“”')
        # Said exactly as written when it fits at a calm pace; otherwise shortened, keeping every fact.
        locked = written if written and len(written.split()) <= target_words + 3 else ""
        too_long = written if written and not locked else ""
        try:
            proof = str(company.get("proof") or "").strip()
            parsed = self._reel_llm_json(
                "You write scripts for short talking-presenter social video ads that stop the scroll. Return ONLY "
                "JSON with keys 'script', 'headline' and 'cta'.\n"
                f"- script: exactly what the on-camera presenter says, in {lang_name}, {target_words - 2} to "
                f"{target_words} words, to fill {int(round(dur_s))} seconds. Spoken, confident, specific, "
                "contractions welcome. Structure: (1) a hook that names the viewer's problem or asks a pointed "
                "question, (2) one concrete benefit with a specific fact"
                + (f" (use this proof: {proof[:160]})" if proof else "")
                + ", (3) a clear call to action as the final sentence. Every sentence must be complete. Never "
                "read production notes, timings, captions, hashtags, URLs or instructions from the brief. Avoid "
                "clichés: unlock, elevate, game-changer, seamless, cutting-edge, look no further, in today's "
                "fast-paced world, take your business to the next level. FOLLOW THE BRIEF: its key messages, facts, "
                "names, numbers, offer, tone and order come first and override this default structure.\n"
                + (f"- THE SCRIPT IS FIXED by the client: script must be exactly these words: {locked}\n" if locked else "")
                + (f"- The client wrote these words, too long for {int(round(dur_s))} seconds at a calm pace: "
                   f"{too_long}\n  Shorten them to {target_words} words: keep their order, every price, number, "
                   "date, offer and the exact call to action; cut only filler.\n" if too_long else "")
                + f"- headline: the on-screen hook for the first two seconds, at most 5 words, {lang_name}: a tension "
                "or a question for the viewer, not the company name and not a generic slogan.\n"
                f"- cta: call-to-action button text, at most 4 words, {lang_name}, a specific action (e.g. "
                "'Book a free review').",
                self._reel_brief(job, company),
                max_tokens=260,
            )
            script = " ".join(str(parsed.get("script") or "").split()).strip('"“” ')
            script = locked or self._trim_script_to_sentences(script, target_words + 3)
            if script and len(script.split()) >= 5 and not self._looks_like_brief(script, strict=True):
                plan = {
                    "script": script,
                    "headline": " ".join(str(parsed.get("headline") or "").split()[:6]),
                    "cta": " ".join(str(parsed.get("cta") or "").split()[:5]),
                }
        except Exception as exc:  # noqa: BLE001
            logger.warning("Reel script planner fell back to the template script for job %s: %s", job_id, exc)
        if plan is None and locked:
            plan = {"script": locked, "headline": "", "cta": ""}
        if plan is None:
            plan = {
                "script": self._clean_spoken_script(
                    str(job.get("prompt") or ""), dur_s, company=company, lang=lang, job_id=job_id,
                    words_per_second=words_per_second,
                ),
                "headline": "",
                "cta": "",
            }
        if not plan["headline"]:
            plan["headline"] = cname if lang == "ar" or not offer else " ".join(offer.split()[:5]).rstrip(".,")
        if not plan["cta"]:
            plan["cta"] = "تواصل معنا اليوم" if lang == "ar" else "Contact us today"
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(_json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            (self.storage.job_dir(job_id) / f"spoken_script_{lang}.txt").write_text(plan["script"], encoding="utf-8")
        except OSError:
            pass
        return plan

    @staticmethod
    def _trim_script_to_sentences(script: str, max_words: int) -> str:
        """Fit a script to `max_words` without cutting a sentence in half.

        Keeps the opening sentences and always the final sentence (the call to action); if even that
        is too long, falls back to a clean word cut that ends with a full stop.
        """
        words = script.split()
        if len(words) <= max_words:
            return script
        sentences = [s.strip() for s in re.split(r"(?<=[.!?؟])\s+", script) if s.strip()]
        if len(sentences) >= 2:
            last = sentences[-1]
            budget = max_words - len(last.split())
            kept: list[str] = []
            for s in sentences[:-1]:
                n = len(s.split())
                if n <= budget:
                    kept.append(s)
                    budget -= n
                else:
                    break
            if kept:
                return " ".join([*kept, last])
        return " ".join(words[:max_words]).rstrip(",;:،") + "."

    def _plan_reel_broll(
        self, job: dict[str, Any], company: dict[str, Any] | None, *, broll_count: int, lang: str
    ) -> list[dict[str, str]]:
        import json as _json

        if broll_count <= 0:
            return []
        job_id = int(job["id"])
        cache = self.storage.job_dir(job_id) / "reel_broll.json"
        if cache.is_file():
            try:
                cached = _json.loads(cache.read_text(encoding="utf-8"))
                if isinstance(cached, list) and len(cached) >= broll_count:
                    return cached[:broll_count]
            except (OSError, ValueError):
                pass
        lang_name = "Modern Standard Arabic" if lang == "ar" else "English"
        shots: list[dict[str, str]] = []
        try:
            parsed = self._reel_llm_json(
                "You plan B-roll cutaways for a short talking-presenter social video. Return ONLY JSON: "
                f"{{\"broll\": [...]}} with exactly {broll_count} items in story order. Each item has:\n"
                f"- 'label': a 2-3 word benefit or claim the viewer should remember, in {lang_name} (for example "
                "'Audit-ready books' or 'Zakat filed on time'). Never a description of the scene.\n"
                "- 'visual': at most 45 words for a photoreal text-to-video model: a concrete subject doing a "
                "continuous physical action, one camera move (slow dolly-in, tracking shot, orbit or drone push), "
                "the setting and the light. Avoid faces in close-up. No on-screen text, readable screens, logos "
                "or watermarks. Respect every cultural and attire requirement stated in the brief. If the brief "
                "describes what should be shown (scenes, places, products, people, actions), the cutaways show exactly "
                "those, in the brief's order, before any idea of your own. Every shot must "
                "show this company's own field and customers (its services, its kind of workplace and tools); never "
                "hospitals, labs, doctors or scientists unless the company itself is medical or scientific.",
                self._reel_brief(job, company),
                max_tokens=120 + 110 * broll_count,
                temperature=0.7,
            )
            shots = [
                {"label": " ".join(str(b.get("label") or "").split()[:4]), "visual": str(b.get("visual") or "")}
                for b in (parsed.get("broll") or [])
                if isinstance(b, dict) and str(b.get("visual") or "").strip()
            ][:broll_count]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Reel B-roll planner fell back to stock shot ideas for job %s: %s", job_id, exc)
        services = [x.strip() for x in re.split(r",| and |\n", str((company or {}).get("what_they_do") or ""))
                    if 2 < len(x.strip()) < 50]
        k = 0
        while len(shots) < broll_count:
            if services:  # fallback shots about THIS company's services, not a generic office
                svc = services[k % len(services)]
                moves = ("slow dolly-in", "smooth tracking shot", "gentle orbit")
                shots.append({"label": svc[:28], "visual": (
                    f"A professional team working on {svc} in a modern workplace, hands on laptops and a large "
                    f"monitor with abstract charts, colleagues collaborating, {moves[k % 3]}, soft daylight")})
            else:
                en_label, ar_label, visual = self._REEL_DEFAULT_BROLL[len(shots) % len(self._REEL_DEFAULT_BROLL)]
                shots.append({"label": ar_label if lang == "ar" else en_label, "visual": visual})
            k += 1

        from guidelines.brand_guidelines import resolve_brand_guidelines

        raw_prompt = str(job.get("prompt") or "").lower()
        saudi = bool(getattr(resolve_brand_guidelines(company), "require_saudi_context", False)) or (
            "saudi" in raw_prompt or "riyadh" in raw_prompt
        )
        suffix = (
            " Authentic modern Saudi setting; men wear a white thobe and shemagh, women wear a modest black abaya "
            "and hijab." if saudi else ""
        ) + " Photoreal, natural continuous motion, cinematic 35mm look, shallow depth of field. No text, no logos, no watermarks."
        for b in shots:
            if "No text, no logos" not in b["visual"]:
                b["visual"] = (b["visual"].strip().rstrip(".") + "." + suffix)[:1800]
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(_json.dumps(shots, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return shots

    def _shorten_script(self, job: dict[str, Any], script: str, *, keep_ratio: float, lang: str) -> str:
        """Cut the narration to fit the approved length, keeping every price, date, offer and the call to action."""
        words = script.split()
        target = max(6, int(len(words) * max(0.4, min(0.95, keep_ratio))))
        try:
            parsed = self._reel_llm_json(
                "Shorten this voiceover for a talking presenter. Return ONLY JSON {\"script\": \"...\"}. "
                f"At most {target} words, same language, natural spoken sentences. Keep every price, number, date, "
                "offer and the call to action exactly; drop filler first. Never read out a full web address "
                "(say the domain only, for example blueledger.sa).",
                script, max_tokens=60 + 4 * target, temperature=0.2)
            out = " ".join(str(parsed.get("script") or "").split())
            if out and len(out.split()) <= target + 2:
                logger.info("Job %s voiceover shortened from %d to %d words to fit", job["id"], len(words), len(out.split()))
                return out
        except Exception as exc:  # noqa: BLE001
            logger.warning("Job %s voiceover shortening failed: %s", job["id"], exc)
        return script

    def _fit_voiceover(self, job: dict[str, Any], vo_path: Any, *, max_seconds: float) -> tuple[Any, float]:
        """Keep narration inside the approved (billable) avatar duration with a gentle speed-up."""
        from video import reel
        from video.composer import ffmpeg_bin

        secs = reel.media_duration(vo_path)
        limit = max(2.0, float(max_seconds) - 0.1)
        if secs <= limit + 0.15:
            return vo_path, secs
        # Barely faster at most: a rushed presenter sounds unnatural (the script is shortened instead).
        tempo = min(1.08, secs / limit)
        out = self.storage.job_dir(int(job["id"])) / "voiceover_fit.wav"
        proc = subprocess.run(
            [ffmpeg_bin(), "-y", "-v", "error", "-i", str(vo_path), "-filter:a", f"atempo={tempo:.4f}",
             "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le", str(out)],
            capture_output=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0 or not out.is_file():
            logger.warning("Voiceover fit failed for job %s; using original narration.", job["id"])
            return vo_path, secs
        fitted = reel.media_duration(out)
        if fitted > limit + 0.3:
            logger.warning("Job %s narration (%.1fs) still exceeds the approved %.1fs after speed-up.", job["id"], fitted, max_seconds)
        return out, fitted

    def _await_fal_result(
        self,
        job: dict[str, Any],
        model: str,
        request_id: str,
        filename: str,
        *,
        abort: threading.Event,
        heartbeat: bool = False,
        expected_cost: float = 0.0,
    ) -> tuple[Any, str | None, float]:
        """Poll one provider request to completion and download its video into the job folder.

        The spend is recorded on the job as soon as the clip is delivered, so retries and the daily
        budget see it even if a later step fails.
        """
        job_id = int(job["id"])
        deadline = time.monotonic() + self.job_timeout
        poll = min(self.poll_interval, 1.5)
        poll_errors = 0
        while True:
            if heartbeat:
                jobs.touch_job(job_id)
            cur = jobs.get_job(job_id)
            user_cancelled = bool(cur and cur["status"] in (jobs.STATUS_CANCEL_REQUESTED, jobs.STATUS_CANCELLED))
            if abort.is_set() or user_cancelled:
                try:
                    self.provider.cancel_job(model, request_id)
                except Exception:  # noqa: BLE001
                    pass
                if user_cancelled:
                    raise VideoProviderError("Cancelled by user.", code="cancelled", retryable=False)
                raise VideoProviderError(f"{filename} aborted.", code="aborted", retryable=False)
            if time.monotonic() > deadline:
                try:
                    self.provider.cancel_job(model, request_id)
                except Exception:  # noqa: BLE001
                    pass
                raise VideoProviderError(f"{filename} timed out on the provider.", code="timeout", retryable=True)
            try:
                st = self.provider.get_job_status(model, request_id)
                poll_errors = 0
            except VideoProviderError as exc:
                poll_errors += 1
                if exc.retryable and poll_errors < 6:
                    # A network blip / 429 / 5xx while polling is not a failed render: keep polling.
                    logger.warning("Job %s %s: status poll error %d (%s)", job_id, filename, poll_errors, exc.code)
                    self._sleep(min(10.0, poll * 2 * poll_errors))
                    continue
                raise
            if st.state == "completed":
                break
            if st.state in ("failed", "cancelled"):
                raise VideoProviderError(
                    st.error_message or f"{filename} failed on the provider.", code="provider_failed", retryable=False
                )
            self._sleep(poll)
        res = self.provider.get_job_result(model, request_id)
        _, dest = self.storage.asset_path(job_id, filename)
        dl = self.provider.download_result(res, dest)
        storage.validate_video_file(dl.local_path)
        if str(request_id).startswith("hfcli:"):  # Higgsfield plan credits: credits x price of one plan credit
            cost = float(expected_cost or 0.0)
            jobs.record_spend(job_id, cost, plan_credits=True)
        else:
            cost = float(res.actual_cost_usd or 0.0) or float(expected_cost or 0.0)
            jobs.record_spend(job_id, cost)
        return dl.local_path, res.video_url, cost

    def _reusable_clip(self, job: dict[str, Any], filename: str, manifest: dict[str, Any] | None = None) -> Any:
        """A clip already rendered (and paid for) by an earlier attempt of this job, if it is valid.

        `manifest` must match what was recorded when the clip was made (e.g. the audio span of an
        avatar chunk), so a retry never reuses a clip that no longer fits the new plan.
        """
        import json as _json

        _, path = self.storage.asset_path(int(job["id"]), filename)
        if not path.is_file():
            return None
        if manifest is not None:
            meta = path.with_suffix(".json")
            try:
                if _json.loads(meta.read_text(encoding="utf-8")) != manifest:
                    return None
            except (OSError, ValueError):
                return None
        try:
            storage.validate_video_file(path)
        except Exception:  # noqa: BLE001
            return None
        logger.info("Job %s: reusing %s from an earlier attempt (not billed again)", job["id"], filename)
        return path

    def _write_clip_manifest(self, job: dict[str, Any], filename: str, manifest: dict[str, Any]) -> None:
        import json as _json

        _, path = self.storage.asset_path(int(job["id"]), filename)
        try:
            path.with_suffix(".json").write_text(_json.dumps(manifest), encoding="utf-8")
        except OSError:
            pass

    def _post_image_broll(self, job: dict[str, Any], aspect: str, filename: str) -> Any:
        """A 5 s slow push-in on the linked image post's picture (smart-cropped so people stay in frame), or None
        when the video has no linked post or FFmpeg fails."""
        from pathlib import Path

        try:
            post = _linked_post_for(job)
            src = getattr(post, "image_path", None)
            if not src or not Path(src).is_file():
                return None
            from video.composer import ASPECT_DIMENSIONS, ffmpeg_bin
            from video_engine.framing import ffmpeg_cover_filter, subject_center
            from video_engine.renderers.realistic import VIBRANT_GRADE

            w, h = ASPECT_DIMENSIONS.get(aspect, (1280, 720))
            from PIL import Image

            with Image.open(src) as im:
                iw, ih = im.size
            cover = ffmpeg_cover_filter(w * 2, h * 2, iw, ih, subject_center(src))
            dest = self.storage.job_dir(int(job["id"])) / filename
            frames = 5 * 25
            vf = (f"{cover},"
                  f"zoompan=z='1+0.07*on/{frames}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
                  f"s={w}x{h}:fps=25,{VIBRANT_GRADE},format=yuv420p")
            subprocess.run([ffmpeg_bin(), "-y", "-v", "error", "-loop", "1", "-i", str(src), "-vf", vf, "-frames:v",
                            str(frames), "-c:v", "libx264", "-preset", "veryfast", "-an", str(dest)],
                           check=True, capture_output=True, timeout=120)
            logger.info("Job %s B-roll 1 is the linked image post's picture (no cost)", job["id"])
            return dest
        except Exception as exc:  # noqa: BLE001 - a normal cutaway then
            logger.warning("Job %s linked post picture not usable as B-roll: %s", job.get("id"), exc)
            return None

    def _render_reel_broll(
        self, job: dict[str, Any], idx: int, visual: str, aspect: str, abort: threading.Event, submitted: list
    ) -> tuple[Any, str | None, float]:
        from video import reel

        filename = f"broll_{idx + 1}.mp4"
        manifest = {"visual": visual[:1800], "aspect": aspect}
        reused = self._reusable_clip(job, filename, manifest)
        if reused is not None:
            return reused, None, 0.0
        if abort.is_set():
            raise VideoProviderError(f"{filename} skipped: job aborted.", code="aborted", retryable=False)
        if idx == 0:  # the image post this video belongs to opens the cutaways: same picture, no extra cost
            post_clip = self._post_image_broll(job, aspect, filename)
            if post_clip is not None:
                return post_clip, None, 0.0
        if reel.broll_source() == "stock":
            return self._stock_reel_broll(job, idx, visual, aspect, filename, manifest)
        try:  # cutaway people match the presenter's region (a Saudi presenter never cuts to a Western office)
            company = db.get_company(int(job["company_id"])) or {}
            if self._saudi_context(job, company) and "thobe" not in visual.lower():
                visual = (f"{visual} Saudi / Gulf setting in Riyadh: any men wear white thobes with shemagh or ghutra, "
                          "women wear abaya and hijab; no Western business suits.")
        except Exception:  # noqa: BLE001
            pass
        # The router picked the B-roll tier that fits the approved budget; older jobs fall back to the default.
        settings = job.get("settings") or {}
        model = str(settings.get("broll_model") or reel.broll_model())
        resolution = str(settings.get("broll_resolution") or reel.broll_resolution(model))
        sub = self.provider.submit_text_to_video(
            TextToVideoRequest(
                model=model,
                prompt=visual[:1800],
                duration=5,
                resolution=resolution,
                aspect_ratio=aspect,
                approved=bool(job.get("cost_approved")),
                max_spend_usd=float(job["estimated_cost_usd"]),
            )
        )
        submitted.append((model, sub.request_id))
        out = self._await_fal_result(
            job, model, sub.request_id, filename, abort=abort,
            expected_cost=float(getattr(sub.estimated_cost, "estimated_total_usd", 0.0) or 0.0),
        )
        self._write_clip_manifest(job, filename, manifest)
        return out

    def _stock_reel_broll(self, job: dict[str, Any], idx: int, visual: str, aspect: str, filename: str,
                          manifest: dict[str, Any]) -> tuple[Any, str | None, float]:
        """Free B-roll: a real stock clip (Pixabay, or Pexels when keyed) matched to the shot and filtered to the
        business (no doctors or labs for a law firm). No clip found = no cutaway; never a paid render."""
        import shutil

        from video_engine import ai_clients
        from video_engine.business_profile import business_context, business_profile
        from video_engine.renderers.realistic import MIN_FOOTAGE_SCORE, find_footage, search_terms

        company = db.get_company(int(job["company_id"])) or {}
        ai_clients.set_business_context(f"{company.get('what_they_do') or ''} {company.get('offer') or ''}", company)
        used = getattr(self, "_stock_broll_used", {}).setdefault(int(job["id"]), set())
        terms = list(business_profile(company).get("stock_terms") or [])
        queries = [search_terms(visual, max_words=3), search_terms(visual, max_words=2),
                   *(terms[idx % len(terms):][:2] if terms else [])]
        cands: list[dict[str, Any]] = []
        for q in dict.fromkeys(x for x in queries if x):
            for fn in (ai_clients.search_pexels_video, ai_clients.search_pixabay_video):
                try:
                    fn(q, aspect, skip=used, candidates=cands)
                except Exception as exc:  # noqa: BLE001
                    logger.info("Job %s stock B-roll search %r failed: %s", job["id"], q, exc)
            if len(cands) >= 8:
                break
        # Checked by eye (free vision model): only a clip that really shows the shot is cut in.
        for score, c in ai_clients.rank_footage(visual, cands, business=business_context(company)):
            if c["uid"] in used or (0 <= score < MIN_FOOTAGE_SCORE):
                continue
            if score < 0 and not ai_clients.tags_match(c, visual, terms):
                continue  # unchecked (no vision model) and its tags do not fit the shot
            try:
                f = ai_clients.download_candidate(c)
            except Exception as exc:  # noqa: BLE001
                logger.info("Job %s B-roll download %s failed: %s", job["id"], c["uid"], exc)
                continue
            used.add(f.key())
            dest = self.storage.job_dir(int(job["id"])) / filename
            shutil.copyfile(f.path, dest)
            self._write_clip_manifest(job, filename, manifest)
            logger.info("Job %s B-roll %d: free stock clip (%s, score %s) for %r", job["id"], idx + 1, f.source,
                        score, c.get("query"))
            return dest, None, 0.0
        if not cands:
            for q in dict.fromkeys(x for x in queries if x):
                f = find_footage(q, aspect, skip=used, allow_ai=False)  # the bundled assets/footage clips
                if f is not None and f.kind == "video":
                    used.add(f.key())
                    dest = self.storage.job_dir(int(job["id"])) / filename
                    shutil.copyfile(f.path, dest)
                    self._write_clip_manifest(job, filename, manifest)
                    return dest, None, 0.0
        raise VideoProviderError(f"No matching stock clip for B-roll {idx + 1}.", code="no_stock", retryable=False)

    @staticmethod
    def _post_image_for_first_scene(job: dict[str, Any], model: str, aspect: str) -> Any:
        """The linked image post's picture when it can open an AI video as image-to-video (H3 scenes only, the
        picture still kept, and its shape close to the video's so nothing important is cropped)."""
        from pathlib import Path

        from video.providers.fal_provider import H3_T2V_MODEL

        if model != H3_T2V_MODEL or str((job.get("settings") or {}).get("visual_look") or "") == "animated_3d":
            return None
        try:
            post = _linked_post_for(job)
            path = getattr(post, "image_path", None)
            if not path or not Path(path).is_file():
                return None
            from PIL import Image

            with Image.open(path) as im:
                ratio = im.width / max(1, im.height)
            w, h = (int(x) for x in str(aspect or "16:9").split(":"))
            return Path(path) if abs(ratio - w / h) / (w / h) <= 0.2 else None
        except Exception:  # noqa: BLE001 - plain text-to-video then
            return None

    @staticmethod
    def _linked_post(job: dict[str, Any]) -> Any:
        try:
            return _linked_post_for(job)
        except Exception:  # noqa: BLE001
            return None

    _stock_broll_used: dict[int, set] = {}
    _portrait_url_cache: dict[str, tuple[str, float]] = {}
    _portrait_url_lock = threading.Lock()

    def _portrait_url(self, portrait_f: Any) -> str | None:
        """Upload the presenter portrait once (as a ~200 KB JPEG) and reuse the CDN URL across jobs.

        Runs beside the voiceover, so the avatar request no longer waits on a multi-second PNG upload.
        Returns None if uploading isn't possible; the avatar call then uploads the bytes itself.
        """
        import hashlib
        import io

        upload = getattr(self.provider, "upload_media", None)
        if not callable(upload):
            return None
        img_bytes, _ = portrait_f.result()
        key = hashlib.sha256(img_bytes).hexdigest()
        try:
            ttl = max(300.0, float(os.getenv("FAL_OBJECT_TTL_SECONDS", "86400") or 86400))
        except ValueError:
            ttl = 86400.0
        now = time.time()
        with self._portrait_url_lock:
            hit = self._portrait_url_cache.get(key)
            if hit and now - hit[1] < min(ttl * 0.5, 12 * 3600):
                return hit[0]
        try:
            from PIL import Image

            with Image.open(io.BytesIO(img_bytes)) as im:
                buf = io.BytesIO()
                im.convert("RGB").save(buf, "JPEG", quality=92, optimize=True)
            url = upload(buf.getvalue(), "image/jpeg")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Portrait pre-upload failed (%s); the avatar request will upload it instead.", exc)
            return None
        with self._portrait_url_lock:
            self._portrait_url_cache[key] = (url, now)
        return url

    def _render_avatar_chunk(
        self,
        job: dict[str, Any],
        idx: int,
        span: tuple[float, float],
        *,
        voice_path: Any,
        single: bool,
        image_bytes: bytes,
        image_type: str,
        image_url: str | None,
        prompt: str,
        abort: threading.Event,
        submitted: list,
    ) -> tuple[Any, str | None, float, list[str]]:
        import math

        from video.composer import ffmpeg_bin

        from video.providers.fal_provider import AUDIO_LENGTH_AVATAR_MODELS, H3_LIPSYNC_MIN_AUDIO_SECONDS

        settings = job.get("settings") or {}
        model = str(job["model"])
        start, end = span
        span_s = max(0.5, end - start)
        filename = f"avatar_{idx + 1}.mp4"
        import hashlib as _hashlib
        from pathlib import Path

        manifest = {
            "model": model,
            "span": [round(start, 3), round(end, 3)],
            "audio": _hashlib.sha256(Path(voice_path).read_bytes()).hexdigest(),
        }
        reused = self._reusable_clip(job, filename, manifest)
        if reused is not None:
            return reused, None, 0.0, []
        if abort.is_set():
            raise VideoProviderError(f"{filename} skipped: job aborted.", code="aborted", retryable=False)
        # H3 Lip Sync needs >= 5 s of audio; pad with silence (the edit only uses the first span_s seconds).
        min_s = H3_LIPSYNC_MIN_AUDIO_SECONDS + 0.05 if model in AUDIO_LENGTH_AVATAR_MODELS else 0.0
        # Small MP3 instead of WAV: ~10x less to upload on the critical path.
        cut = self.storage.job_dir(int(job["id"])) / f"avatar_audio_{idx + 1}.mp3"
        trim = [] if single else ["-ss", f"{start:.3f}", "-to", f"{end:.3f}"]
        pad = ["-af", f"apad=whole_dur={min_s:.2f}"] if span_s < min_s else []
        proc = subprocess.run(
            [ffmpeg_bin(), "-y", "-v", "error", *trim, "-i", str(voice_path), *pad,
             "-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "128k", str(cut)],
            capture_output=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            raise VideoProviderError("Could not prepare the presenter audio.", code="audio_error", retryable=True)
        audio = cut.read_bytes()
        billed_s = max(span_s, min_s)
        if model in AUDIO_LENGTH_AVATAR_MODELS:
            bucket = max(5, math.ceil(billed_s - 0.06))  # billed per second of output (== audio length)
        else:
            bucket = next((d for d in (5, 10, 15) if d >= math.ceil(billed_s - 0.06)), 15)
        job_id = int(job["id"])
        if single and model in AUDIO_LENGTH_AVATAR_MODELS:
            approved_s = int(math.ceil(float(settings.get("duration") or 5)))
            if bucket > approved_s:
                raise VideoProviderError(
                    f"The voiceover runs {billed_s:.1f} seconds, longer than the {approved_s} seconds you approved. "
                    "Choose a longer duration or shorten the voiceover. No credits were used.",
                    code="voiceover_too_long", retryable=False)
        scene_key = 200 + idx
        sub_rec = jobs.begin_scene_submission(job_id, scene_key, model)
        if sub_rec["status"] == "submitted" and sub_rec.get("provider_request_id"):
            req_id = str(sub_rec["provider_request_id"])
            expected_cost = 0.0
            uploaded_urls: list[str] = []
        else:
            sub = self.provider.submit_talking_avatar(
                TalkingAvatarRequest(
                    model=model,
                    prompt=prompt,
                    image_bytes=None if image_url else image_bytes,
                    image_content_type=image_type,
                    image_url=image_url,
                    audio_bytes=audio,
                    audio_content_type="audio/mpeg",
                    duration=bucket,
                    resolution=str(settings.get("resolution") or "720P"),
                    approved=bool(job.get("cost_approved")),
                    max_spend_usd=float(job["estimated_cost_usd"]),
                    style="animated" if str(settings.get("visual_look") or "") == "animated_3d" else "realistic",
                )
            )
            req_id = sub.request_id
            jobs.mark_scene_submitted(job_id, scene_key, req_id)
            expected_cost = float(getattr(sub.estimated_cost, "estimated_total_usd", 0.0) or 0.0)
            uploaded_urls = list(sub.uploaded_input_urls)
        submitted.append((model, req_id))
        path, url, cost = self._await_fal_result(
            job, model, req_id, filename, abort=abort, heartbeat=idx == 0,
            expected_cost=expected_cost,
        )
        jobs.mark_scene_completed(job_id, scene_key, str(path))
        self._write_clip_manifest(job, filename, manifest)
        return path, url, cost, uploaded_urls

    def _process_presenter_reel_job(self, job: dict[str, Any]) -> str:
        """Talking presenter, edited like a pro reel, with every slow step running in parallel.

        Timeline (wall clock):
          plan (LLM, ~1-2 s) ─┬─ B-roll clips render on fal ......................┐
                              └─ voiceover (~2 s) → word timing (~1 s) → avatar chunks render in parallel ┤
          portrait (cached per company/persona) ──────────────────────────────────┘
          → one FFmpeg edit pass (~10-15 s) → done
        """
        import hashlib
        from concurrent.futures import FIRST_EXCEPTION, wait
        from pathlib import Path

        from video import reel
        from video.animated.branding import resolve_animated_brand
        from video.composer import ASPECT_DIMENSIONS, ffmpeg_bin
        from video.persona import avatar_motion_prompt, resolve_persona

        job_id = int(job["id"])
        company_id = int(job["company_id"])
        settings = job.get("settings") or {}
        aspect = str(settings.get("aspect_ratio") or "9:16")
        if aspect not in ASPECT_DIMENSIONS:
            aspect = "9:16"
        dur_s = float(settings.get("duration") or 5)
        vo_lang = str(settings.get("voiceover_language") or "en").strip().lower()
        if vo_lang not in ("en", "ar"):
            vo_lang = "en"  # a talking presenter always speaks
        sub_lang = str(settings.get("subtitle_language") or "en").strip().lower()

        if not jobs.mark_submitting(job_id):
            return jobs.finalize_lost_claim(job_id)

        abort = threading.Event()
        submitted: list[tuple[str, str]] = []
        cleanup_urls: list[str] = []
        t0 = time.monotonic()
        # portrait + B-roll plan + up to 5 B-roll clips + up to 4 avatar renders, all concurrently.
        pool = ThreadPoolExecutor(max_workers=14, thread_name_prefix=f"reel-{job_id}")
        try:
            company = db.get_company(company_id) or {}
            cast = self._voice_cast(job, lang=vo_lang)
            base_wps = {"young": 2.5, "middle": 2.3, "senior": 2.05}.get(cast.age_group, 2.3)
            user_speed = max(0.75, min(1.35, float(settings.get("voiceover_speed") or 1.0)))
            wps = base_wps * min(1.0, user_speed * float(cast.speed))
            n_broll = reel.broll_count_for(dur_s)
            # The ordered length includes the branded end card, so the presenter speaks for the rest.
            end_card_s = 1.6 if dur_s < 10 else 2.2
            speech_s = max(3.5, dur_s - end_card_s + 0.3)

            # Critical path: script (small LLM call) -> voiceover -> avatar. Everything else runs beside it.
            portrait_f = pool.submit(self._presenter_portrait, job)
            portrait_url_f = pool.submit(self._portrait_url, portrait_f)
            broll_plan_f = pool.submit(self._plan_reel_broll, job, company, broll_count=n_broll, lang=vo_lang)
            plan = self._plan_reel_script(job, company, dur_s=speech_s, lang=vo_lang, words_per_second=wps)
            logger.info("Job %s script ready in %.1fs", job_id, time.monotonic() - t0)
            jobs.mark_processing(job_id)

            def _broll_task(i: int) -> tuple[Any, str | None, float]:
                shot = broll_plan_f.result()[i]
                scene_key = 100 + i
                jobs.begin_scene_submission(job_id, scene_key, "presenter_reel_broll")
                clip_path, url, cost = self._render_reel_broll(job, i, shot["visual"], aspect, abort, submitted)
                jobs.mark_scene_completed(job_id, scene_key, str(clip_path))
                return clip_path, url, cost

            vo_path, _ = self._synthesize_voiceover(job, plan["script"], lang=vo_lang, default_gender="male")
            vo_path, vo_s = self._fit_voiceover(job, vo_path, max_seconds=speech_s + 0.2)
            if vo_s > speech_s + 0.3:  # still too long at a calm pace: shorten the words (free) instead of failing
                short = self._shorten_script(job, plan["script"], keep_ratio=(speech_s - 0.2) / max(vo_s, 0.1), lang=vo_lang)
                if short and short != plan["script"]:
                    plan["script"] = short
                    try:
                        (self.storage.job_dir(job_id) / "reel_script.json").write_text(
                            __import__("json").dumps(plan, ensure_ascii=False), encoding="utf-8")
                    except OSError:
                        pass
                    vo_path, _ = self._synthesize_voiceover(job, short, lang=vo_lang, default_gender="male")
                    vo_path, vo_s = self._fit_voiceover(job, vo_path, max_seconds=speech_s + 0.2)
            logger.info("Job %s voiceover ready (%.1fs audio) at %.1fs", job_id, vo_s, time.monotonic() - t0)
            avatar_prompt = self._presenter_motion_prompt(
                job, avatar_motion_prompt(resolve_persona(cast.gender, cast.age_group), personality=cast.personality))

            def _launch_avatar(spans: list[tuple[float, float]]) -> list[Any]:
                img_bytes, img_type = portrait_f.result()
                logger.info("Job %s portrait ready at %.1fs; %d avatar render(s)", job_id, time.monotonic() - t0, len(spans))
                try:
                    image_url = portrait_url_f.result()  # cached CDN URL, reused across jobs (expires via fal TTL)
                except Exception:  # noqa: BLE001
                    image_url = None
                return [
                    pool.submit(
                        self._render_avatar_chunk, job, k, span,
                        voice_path=Path(vo_path), single=len(spans) == 1, image_bytes=img_bytes, image_type=img_type,
                        image_url=image_url, prompt=avatar_prompt, abort=abort, submitted=submitted,
                    )
                    for k, span in enumerate(spans)
                ]

            chunk_limit = reel.avatar_chunk_seconds(str(job["model"]))
            if chunk_limit <= 0 or vo_s <= chunk_limit * 1.5:
                # One render: start it now and work out word timing / the cut while the avatar renders.
                chunks = [(0.0, vo_s)]
                chunk_futs = _launch_avatar(chunks)
                words = reel.word_timings(Path(vo_path), plan["script"], language=vo_lang, total=vo_s)
                shots = reel.plan_shots(vo_s, words, n_broll)
            else:
                # Parallel renders: the seams must sit inside B-roll, so plan the cut first (~1-2 s).
                words = reel.word_timings(Path(vo_path), plan["script"], language=vo_lang, total=vo_s)
                shots = reel.plan_shots(vo_s, words, n_broll)
                chunks = reel.plan_avatar_chunks(shots, vo_s, chunk_limit)
                chunk_futs = _launch_avatar(chunks)
            # B-roll starts as soon as fal has ACCEPTED every presenter render (the portrait, sign-in and rate
            # limits have passed, which is what used to fail), so the cutaways render alongside the presenter
            # instead of after it. A presenter that fails later still aborts (and cancels) the B-roll.
            broll_futs: dict[int, Any] = {}
            pending = set(chunk_futs)
            while pending:
                done, pending = wait(pending, timeout=1 if not broll_futs and n_broll else 5,
                                     return_when=FIRST_EXCEPTION)
                jobs.touch_job(job_id)
                failed = next((f.exception() for f in done if f.exception() is not None), None)
                if failed is not None:
                    abort.set()
                    raise failed
                if n_broll and not broll_futs and len(submitted) >= len(chunks):
                    logger.info("Job %s presenter accepted by fal at %.1fs; starting %d B-roll clip(s) alongside",
                                job_id, time.monotonic() - t0, n_broll)
                    broll_futs = {i: pool.submit(_broll_task, i) for i in range(n_broll)}
            avatar = [f.result() for f in chunk_futs]
            total_cost = sum(a[2] for a in avatar)
            for a in avatar:
                cleanup_urls.extend(a[3])
                if a[1]:
                    cleanup_urls.append(a[1])
            logger.info("Job %s presenter rendered at %.1fs", job_id, time.monotonic() - t0)

            if n_broll and not broll_futs:  # presenter came back from cache before any submission
                broll_futs = {i: pool.submit(_broll_task, i) for i in range(n_broll)}
            grace_until = time.monotonic() + float(os.getenv("VIDEO_BROLL_GRACE_SECONDS", "60") or 60)
            broll_clips: dict[int, Path] = {}
            for i, fut in broll_futs.items():
                try:
                    path, url, cost = fut.result(timeout=max(0.1, grace_until - time.monotonic()))
                    broll_clips[i] = Path(path)
                    total_cost += cost
                    if url:
                        cleanup_urls.append(url)
                except Exception as exc:  # noqa: BLE001 - a missing cutaway must not sink a paid presenter video
                    logger.warning("Job %s B-roll %d unavailable, cutting without it: %s", job_id, i + 1, exc)
            abort.set()  # stop (and cancel) any B-roll still rendering

            jobs.mark_downloading(job_id)
            # Raw presenter track (all chunks back to back) is kept as the job's source video.
            raw_key, raw_dest = self.storage.asset_path(job_id, "output.mp4")
            if len(avatar) == 1:
                if Path(avatar[0][0]).resolve() != raw_dest.resolve():
                    raw_dest.write_bytes(Path(avatar[0][0]).read_bytes())
            else:
                lst = self.storage.job_dir(job_id) / "avatar_chunks.txt"
                lst.write_text("".join(f"file '{Path(a[0]).resolve().as_posix()}'\n" for a in avatar), encoding="utf-8")
                proc = subprocess.run(
                    [ffmpeg_bin(), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(raw_dest)],
                    capture_output=True,
                    timeout=120,
                    check=False,
                )
                if proc.returncode != 0:
                    raw_dest.write_bytes(Path(avatar[0][0]).read_bytes())
            size_bytes, sha256 = storage.validate_video_file(raw_dest)
            jobs.create_video_asset(
                job_id=job_id, company_id=company_id, asset_type="video", storage_key=raw_key,
                content_type="video/mp4", size_bytes=size_bytes, sha256=sha256,
            )

            out_key, out_dest = self.storage.asset_path(job_id, "composed.mp4")
            try:
                # Everything below runs after the presenter is paid for: any failure here falls back to the
                # simple compose instead of failing the job.
                try:
                    brand = resolve_animated_brand(company)
                    style = reel.style_from_brand(brand.bg_top, brand.accent)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Job %s brand palette unavailable (%s); using the default style.", job_id, exc)
                    style = reel.style_from_brand(None, None)  # ReelStyle defaults (expects RGB tuples)
                try:
                    broll_labels = {i: str(b.get("label") or "") for i, b in enumerate(broll_plan_f.result(timeout=5))}
                except Exception:  # noqa: BLE001
                    broll_labels = {}
                try:
                    logo_path = self._resolve_official_logo_path(company)
                except Exception:  # noqa: BLE001
                    logo_path = None
                music_path = None
                music_name = str(settings.get("background_music") or "none").strip()
                if music_name and music_name != "none":
                    music_dir = Path(__file__).resolve().parent.parent / "assets" / "music"
                    candidate = (music_dir / Path(music_name).name).resolve()
                    if candidate.is_file() and candidate.parent == music_dir.resolve():
                        music_path = candidate
                website = re.sub(r"^https?://(www\.)?", "", str(company.get("website") or "").strip()).rstrip("/")
                inp = reel.ReelInputs(
                    presenter_chunks=[(Path(a[0]), span[0], span[1]) for a, span in zip(avatar, chunks)],
                    broll_clips=broll_clips,
                    shots=shots,
                    voiceover=Path(vo_path),
                    voice_seconds=vo_s,
                    words=words,
                    language=vo_lang,
                    aspect_ratio=aspect,
                    style=style,
                    headline=str(plan.get("headline") or ""),
                    broll_labels=broll_labels,
                    company_name=str(company.get("company_name") or ""),
                    cta=str(plan.get("cta") or ""),
                    website=website[:40],
                    logo_path=logo_path,
                    music_path=music_path,
                    music_volume=max(0.0, min(1.0, float(settings.get("music_volume") or 0.2))),
                    duck_music=bool(settings.get("duck_music", True)),
                    captions=sub_lang != "none",
                    # Only pin the caption language when the user chose one; otherwise follow the narration.
                    subtitle_language=(
                        sub_lang if settings.get("subtitle_language") and sub_lang in ("en", "ar", "none") else None
                    ),
                    end_card_seconds=end_card_s,
                )
                reel.render_reel(inp, work_dir=self.storage.job_dir(job_id) / "reel", output=out_dest)
            except Exception as exc:  # noqa: BLE001 - never lose a paid render: fall back to the simple compose
                logger.exception("Reel edit failed for job %s, falling back to simple compose: %s", job_id, exc)
                self._auto_postprocess(job, raw_dest)
            else:
                out_bytes = out_dest.read_bytes()
                jobs.create_video_asset(
                    job_id=job_id, company_id=company_id, asset_type="composed_video", storage_key=out_key,
                    content_type="video/mp4", size_bytes=len(out_bytes), sha256=hashlib.sha256(out_bytes).hexdigest(),
                )
                srt = reel.captions_srt(words, vo_s).encode("utf-8")
                srt_key, _ = self.storage.asset_path(job_id, "subtitles.srt")
                self.storage.put_bytes(srt_key, srt)
                jobs.create_video_asset(
                    job_id=job_id, company_id=company_id, asset_type="subtitles_srt", storage_key=srt_key,
                    content_type="text/plain; charset=utf-8", size_bytes=len(srt), sha256=hashlib.sha256(srt).hexdigest(),
                )
            # Spend was recorded per clip as it was delivered (including earlier attempts).
            recorded = (jobs.get_job(job_id) or {}).get("actual_cost_usd")
            final_status = jobs.mark_completed(
                job_id, actual_cost_usd=None if recorded is not None else float(job["estimated_cost_usd"])
            )
            logger.info("Job %s presenter reel completed in %.1fs (this attempt: $%.2f)", job_id, time.monotonic() - t0, total_cost)
            self._best_effort_provider_cleanup(cleanup_urls)
            return final_status
        except VideoProviderError as exc:
            abort.set()
            self._best_effort_provider_cleanup(cleanup_urls)
            if exc.code == "cancelled":
                jobs.mark_cancelled(job_id, "Cancelled by user; running renders were cancelled.")
                return jobs.STATUS_CANCELLED
            logger.warning("Presenter reel job %s failed (%s): %s", job_id, exc.code, exc)
            return jobs.mark_failed_or_retry(job_id, error_code=exc.code, error_message=str(exc), retryable=exc.retryable)
        except Exception as exc:  # noqa: BLE001
            abort.set()
            self._best_effort_provider_cleanup(cleanup_urls)
            logger.exception("Presenter reel job %s failed: %s", job_id, exc)
            return jobs.mark_failed_or_retry(
                job_id,
                error_code="presenter_reel_error",
                error_message=f"Presenter video failed: {exc}",
                retryable=False,
            )
        finally:
            # Every task checks `abort` between polls (<= ~2 s), so waiting is short and guarantees no
            # orphaned thread can still write broll_N/avatar_N files while a retry of this job starts.
            abort.set()
            pool.shutdown(wait=True, cancel_futures=True)

    def process_job(self, job: dict[str, Any]) -> str:
        """Execute a claimed job, heartbeating it every 30 s for its whole lifetime.

        Long local steps (portrait generation, FFmpeg edits waiting on a render slot, animated renders)
        must never look "stale" to recovery, or a sibling worker would re-run (and re-bill) the job.
        """
        job_id = int(job["id"])
        done = threading.Event()
        try:  # so engine choices (Higgsfield or fal, and why) are written on this job
            from video.providers.higgsfield_provider import LAST_JOB_ID
            from video_engine.motion import CURRENT_JOB_ID

            CURRENT_JOB_ID.set(job_id)
            LAST_JOB_ID["id"] = job_id
        except Exception:  # noqa: BLE001
            pass

        def _beat() -> None:
            while not done.wait(30.0):
                try:
                    jobs.touch_job(job_id)
                except Exception as exc:  # noqa: BLE001 - a missed beat is harmless; never crash the job
                    logger.debug("Heartbeat failed for job %s: %s", job_id, exc)

        beat = threading.Thread(target=_beat, name=f"job-{job_id}-heartbeat", daemon=True)
        beat.start()
        line = str((job.get("settings") or {}).get("business_line") or "")
        if line:  # the company is read narrowed to this line of business for the whole job (db.get_company)
            db.JOB_LINE[job_id] = line
            db.THREAD_JOB[threading.get_ident()] = job_id
        try:
            status = self._process_job(job)
            if status == jobs.STATUS_COMPLETED:
                self._attach_caption(job)
            return status
        except Exception as exc:  # noqa: BLE001 - last line of defence: a job error must not kill the worker
            logger.exception("Job %s crashed: %s", job_id, exc)
            try:
                return jobs.mark_failed_or_retry(
                    job_id,
                    error_code="internal_error",
                    error_message="The video could not be finished because of an internal error. Please try again.",
                    retryable=False,
                )
            except Exception:  # noqa: BLE001
                return jobs.STATUS_FAILED
        finally:
            done.set()
            db.JOB_LINE.pop(job_id, None)
            db.THREAD_JOB.pop(threading.get_ident(), None)

    def _attach_caption(self, job: dict[str, Any]) -> None:
        """Write the post caption for a finished video from what it actually says (never the generation prompt):
        the client's own caption from the brief wins, otherwise a platform-ready, content-aware caption."""
        job_id = int(job["id"])
        try:
            from video.social.smart_caption import build_caption_package
            from video_engine.caption_extractor import extract_explicit_caption

            settings = job.get("settings") or {}
            prompt = str(job.get("prompt") or "")
            explicit = extract_explicit_caption(main_description=prompt)
            # Only a caption the client labelled for this video ("Caption: ...") is kept as is. A pasted post (e.g. the
            # image post's caption used as the brief) is source material: the video gets its own caption written
            # from what the video actually says, so the image post and the video post do not repeat each other.
            if explicit.is_explicit and explicit.text.strip() and explicit.label != "trailing_hashtag_caption":
                jobs.merge_job_settings(job_id, {"caption": explicit.text.strip(), "caption_source": "client",
                                                 "caption_variants": [{"label": "Your caption", "caption": explicit.text.strip()}]})
                return
            jd = self.storage.job_dir(job_id)
            narration = ""
            for f in sorted(jd.glob("spoken_script_*.txt")) + [jd / "dialogue_script.txt"]:
                if f.is_file():
                    narration = f.read_text(encoding="utf-8", errors="ignore").strip()
                    if narration:
                        break
            company = db.get_company(int(job["company_id"])) or {}
            pkg = build_caption_package(
                company=company, platform=str(settings.get("target_platform") or ""),
                language=str(settings.get("voiceover_language") or settings.get("language") or "en"),
                narration=narration, brief=prompt,
            )
            jobs.merge_job_settings(job_id, {"caption": pkg["caption"], "caption_variants": pkg["variants"],
                                             "caption_source": pkg["source"]})
        except Exception as exc:  # noqa: BLE001 - a missing caption must never fail a finished video
            logger.warning("Caption for job %s could not be written: %s", job_id, exc)

    def _process_job(self, job: dict[str, Any]) -> str:
        if (
            job.get("provider") == "fal"
            and job.get("generation_mode") == "talking_avatar"
            and not (job.get("provider_request_id") or "").strip()
        ):
            from video import reel

            if reel.reel_enabled():
                return self._process_presenter_reel_job(job)
        if job.get("provider") == "free_engine":
            return self._process_free_engine_job(job)
        if job.get("provider") == "openai_video":
            return self._process_openai_video_job(job)
        if job.get("generation_mode") == "animated":
            return self._process_animated_job(job)
        if job.get("provider") == "stock":
            return self._process_stock_job(job)
        if job.get("provider") == "fal" and (job.get("settings") or {}).get("multi_scene"):
            return self._process_multi_scene_fal_job(job)
        job_id = int(job["id"])
        company_id = int(job["company_id"])
        model = str(job["model"])
        request_id = (job.get("provider_request_id") or "").strip()
        uploaded_urls: list[str] = list(job.get("uploaded_urls") or [])

        try:
            if not request_id:
                if not jobs.mark_submitting(job_id):
                    return jobs.finalize_lost_claim(job_id)
                request_id, uploaded_urls = self._submit_job(job)
                jobs.save_provider_submission(
                    job_id,
                    provider_request_id=request_id,
                    uploaded_urls=uploaded_urls,
                )
            elif job.get("status") != jobs.STATUS_CANCEL_REQUESTED:
                # Resumed after restart with an existing provider_request_id: do not re-submit.
                jobs.save_provider_submission(
                    job_id,
                    provider_request_id=request_id,
                    uploaded_urls=uploaded_urls,
                )

            deadline = time.monotonic() + self.job_timeout
            cancel_sent = False
            poll_errors = 0
            while True:
                jobs.touch_job(job_id)
                current = jobs.get_job(job_id)
                cancel_requested = bool(current and current["status"] == jobs.STATUS_CANCEL_REQUESTED)

                if cancel_requested and not cancel_sent:
                    try:
                        accepted = self.provider.cancel_job(model, request_id)
                        if accepted:
                            cancel_sent = True
                            jobs.record_cancel_attempt(
                                job_id,
                                error_code="cancel_pending",
                                error_message="Cancellation requested; awaiting provider terminal confirmation.",
                            )
                        else:
                            jobs.record_cancel_attempt(
                                job_id,
                                error_code="cancel_unconfirmed",
                                error_message="Provider did not confirm cancellation; checking provider status.",
                            )
                    except VideoProviderError as exc:
                        logger.warning(
                            "Provider cancel failed (%s) for job %s: %s", exc.code, job_id, exc
                        )
                        jobs.record_cancel_attempt(
                            job_id,
                            error_code=f"cancel_{exc.code}",
                            error_message="Cancellation unconfirmed due to provider error/timeout; checking provider status.",
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Provider cancel failed for job %s: %s", job_id, exc)
                        jobs.record_cancel_attempt(
                            job_id,
                            error_code="cancel_unconfirmed",
                            error_message="Cancellation unconfirmed due to unexpected error; checking provider status.",
                        )

                if time.monotonic() > deadline:
                    if cancel_requested:
                        jobs.record_cancel_attempt(
                            job_id,
                            error_code="cancel_unconfirmed",
                            error_message="Cancellation confirmation timed out; remote job status remains unconfirmed.",
                        )
                        return jobs.STATUS_CANCEL_REQUESTED
                    outcome = jobs.mark_failed_or_retry(
                        job_id,
                        error_code="timeout",
                        error_message="Video generation timed out while waiting for provider.",
                        retryable=True,
                    )
                    if outcome == jobs.STATUS_FAILED:
                        # Final attempt: stop the remote render so it doesn't keep running (and billing).
                        try:
                            self.provider.cancel_job(model, request_id)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("Cancel after final timeout failed for job %s: %s", job_id, exc)
                    return outcome

                try:
                    st = self.provider.get_job_status(model, request_id)
                    poll_errors = 0
                except VideoProviderError as exc:
                    poll_errors += 1
                    if exc.retryable and poll_errors < 6 and not cancel_requested:
                        # A blip (timeout/429/5xx) while polling is not a failed render: keep polling.
                        logger.warning("Status poll error %d for job %s (%s): %s", poll_errors, job_id, exc.code, exc)
                        self._sleep(min(10.0, self.poll_interval * poll_errors))
                        continue
                    if cancel_requested:
                        logger.warning(
                            "Status check during cancellation failed (%s) for job %s: %s",
                            exc.code,
                            job_id,
                            exc,
                        )
                        jobs.record_cancel_attempt(
                            job_id,
                            error_code="cancel_status_unconfirmed",
                            error_message="Cancellation requested, but provider status could not be retrieved.",
                        )
                        self._sleep(self.poll_interval)
                        continue
                    raise

                if st.state == "completed":
                    break
                if st.state == "cancelled":
                    jobs.mark_cancelled(job_id, "Cancelled and confirmed by provider.")
                    self._best_effort_provider_cleanup(uploaded_urls)
                    return jobs.STATUS_CANCELLED
                if st.state == "failed":
                    res_status = jobs.mark_failed_or_retry(
                        job_id,
                        error_code="provider_failed",
                        error_message=st.error_message or "Provider reported generation failure.",
                        retryable=False,
                    )
                    self._best_effort_provider_cleanup(uploaded_urls)
                    return res_status
                self._sleep(self.poll_interval)

            jobs.mark_downloading(job_id)
            result = self.provider.get_job_result(model, request_id)
            storage_key, dest_path = self.storage.asset_path(job_id, "output.mp4")
            dl = self.provider.download_result(result, dest_path)
            size_bytes, sha256 = storage.validate_video_file(dl.local_path)

            jobs.create_video_asset(
                job_id=job_id,
                company_id=company_id,
                asset_type="video",
                storage_key=storage_key,
                content_type=dl.content_type or "video/mp4",
                size_bytes=size_bytes,
                sha256=sha256,
            )
            compose_source = self._extend_fal_clip_if_needed(job, dl.local_path)
            self._auto_postprocess(job, compose_source)
            final_status = jobs.mark_completed(job_id, actual_cost_usd=result.actual_cost_usd)

            cleanup_targets = list(uploaded_urls)
            if result.video_url:
                cleanup_targets.append(result.video_url)
            self._best_effort_provider_cleanup(cleanup_targets)
            return final_status

        except VideoProviderError as exc:
            logger.warning("Provider error on video job %s (%s): %s", job_id, exc.code, exc)
            return jobs.mark_failed_or_retry(
                job_id,
                error_code=exc.code,
                error_message=str(exc),
                retryable=exc.retryable,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Unexpected error processing video job %s: %s", job_id, exc)
            return jobs.mark_failed_or_retry(
                job_id,
                error_code="worker_error",
                error_message=f"Video processing failed: {exc}",
                retryable=False,
            )

    def _resolve_official_logo_path(self, company: dict[str, Any] | None) -> Any:
        from pathlib import Path
        from guidelines.brand_guidelines import resolve_brand_guidelines

        if company and company.get("logo_path"):
            p = Path(str(company["logo_path"]))
            if p.is_file():
                return p
        if company and company.get("id"):
            from video_engine.logo_system import company_logo_path

            own = company_logo_path(int(company["id"]))  # the client's uploaded logo (brand asset / brand kit)
            if own and Path(own).is_file():
                return Path(own)
        brand = resolve_brand_guidelines(company)
        if brand.logo_available and brand.logo_path is not None:
            return brand.logo_path
        # Never fall back to "any image in assets/brands": that would stamp another client's logo
        # (or a presenter photo) on this company's video. No logo is better than a wrong one.
        return None

    def _extend_fal_clip_if_needed(self, job: dict[str, Any], raw_video_path: Any) -> Any:
        """Extend a 5s fal.ai hero clip with $0 branded animated scenes + official logo CTA to match target_duration."""
        from pathlib import Path
        from video.composer import concat_video_clips, probe_media_file

        raw_path = Path(raw_video_path)
        settings = job.get("settings") or {}
        target_dur = int(settings.get("target_duration") or settings.get("duration") or 5)
        try:
            probe = probe_media_file(raw_path, expect_audio=False)
        except Exception:  # noqa: BLE001
            return raw_path

        if target_dur <= probe.duration_seconds + 1.5:
            return raw_path

        job_id = int(job["id"])
        company_id = int(job["company_id"])
        company = db.get_company(company_id)
        ext_dur = max(3, min(45, int(round(target_dur - probe.duration_seconds))))
        aspect = str(settings.get("aspect_ratio") or "16:9")
        if aspect not in ("16:9", "9:16", "1:1"):
            aspect = "16:9"
        try:
            plan = plan_animated_scenes(
                company,
                prompt=str(job.get("prompt") or ""),
                animation_style=str(settings.get("animation_style") or "promo"),
                visual_theme=str(settings.get("visual_theme") or "executive_navy"),
                duration=ext_dur,
                aspect_ratio=aspect,
            )
            _, ext_path = self.storage.asset_path(job_id, "extension.mp4")
            work_dir = self.storage.job_dir(job_id) / "ext_frames"
            render_animated_video(
                company=company,
                plan=plan,
                output_path=ext_path,
                work_dir=work_dir,
                caption_safe=self._bottom_captions_planned(settings),
            )
            _, merged_path = self.storage.asset_path(job_id, "extended.mp4")
            concat_video_clips(raw_path, ext_path, merged_path, aspect_ratio=aspect)
            return merged_path
        except Exception as exc:  # noqa: BLE001
            logger.warning("Hybrid duration extension skipped for job %s: %s", job_id, exc)
            return raw_path

    def _auto_postprocess(self, job: dict[str, Any], raw_video_path: Any) -> None:
        """Automatically run optional voiceover, subtitles, music, and FFmpeg composition when auto_compose is enabled."""
        settings = job.get("settings") or {}
        if not settings.get("auto_compose"):
            return
        from pathlib import Path
        import hashlib
        from video.composer import ComposeOptions, compose_video, probe_media_file
        from video.subtitles import SubtitleStyle, build_subtitles
        from video.voiceover import VoiceoverError

        job_id = int(job["id"])
        company_id = int(job["company_id"])
        raw_path = Path(raw_video_path)
        if not raw_path.is_file():
            return

        vo_lang = str(settings.get("voiceover_language") or "none").strip().lower()
        sub_lang = str(settings.get("subtitle_language") or "none").strip().lower()
        if settings.get("captions_in_picture"):
            sub_lang = "none"  # word-by-word captions are already drawn in the picture
        music_name = str(settings.get("background_music") or "none").strip()

        target_dur_s = float(settings.get("target_duration") or settings.get("duration") or 15.0)
        company_obj = db.get_company(company_id) or {}
        official_logo = self._resolve_official_logo_path(company_obj)
        if str(job.get("generation_mode") or "") == "animated":
            # Animated frames draw the logo themselves; a second watermark would show it twice.
            official_logo = None
        script_lang = vo_lang if vo_lang in ("en", "ar") else ("ar" if sub_lang == "ar" else "en")
        # Script length follows the real picture length (not the nominal target) so narration fits.
        try:
            script_dur_s = probe_media_file(raw_path).duration_seconds
        except Exception:  # noqa: BLE001
            script_dur_s = target_dur_s
        dialogue_file = self.storage.job_dir(job_id) / "dialogue_script.txt"
        if settings.get("native_dialogue") and dialogue_file.is_file() and dialogue_file.stat().st_size > 2:
            spoken_script = dialogue_file.read_text(encoding="utf-8").strip()  # what the cast actually say
        else:
            spoken_script = self._clean_spoken_script(
                str(job["prompt"]),
                script_dur_s,
                company=company_obj,
                lang=script_lang,
                job_id=job_id,
                words_per_second=self._words_per_second(settings),
            )

        vo_path: Path | None = None
        _, existing_vo_dest = self.storage.asset_path(job_id, "voiceover.wav")
        if existing_vo_dest.is_file() and existing_vo_dest.stat().st_size > 44:
            vo_path = existing_vo_dest
        elif vo_lang in ("en", "ar"):
            try:
                vo_path, _ = self._synthesize_voiceover(job, spoken_script, lang=vo_lang, default_gender="male")
            except (VoiceoverError, Exception) as exc:  # noqa: BLE001
                logger.warning("Auto-voiceover skipped for job %s: %s", job_id, exc)

        sub_path: Path | None = None
        if sub_lang in ("en", "ar", "both"):
            try:
                dur = float(settings.get("duration") or 5.0)
                try:
                    dur = probe_media_file(raw_path).duration_seconds
                except Exception:  # noqa: BLE001
                    pass
                from video.subtitles import translate_script

                # The spoken script is in `script_lang`; translate for the other subtitle track instead of
                # showing English words under an "Arabic" subtitle (previous behaviour).
                script_en_txt = spoken_script if script_lang == "en" else ""
                script_ar_txt = spoken_script if script_lang == "ar" else ""
                for need, have_src in (("en", script_en_txt), ("ar", script_ar_txt)):
                    if sub_lang in (need, "both") and not have_src:
                        try:
                            translated = translate_script(
                                spoken_script, source_lang=script_lang, target_lang=need, provider="openai"
                            )
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("Subtitle translation to %s failed for job %s: %s", need, job_id, exc)
                            translated = ""
                        if need == "en":
                            script_en_txt = translated
                        else:
                            script_ar_txt = translated
                if sub_lang == "both" and not (script_en_txt and script_ar_txt):
                    sub_lang = "en" if script_en_txt else "ar"
                style = SubtitleStyle(
                    font_name=str(settings.get("subtitle_font_name") or "Tahoma"),
                    font_size=max(12, min(48, int(settings.get("subtitle_font_size") or 20))),
                    position=str(settings.get("subtitle_position") or "bottom"),
                    background_opacity=max(0.0, min(1.0, float(settings.get("subtitle_background_opacity") or 0.6))),
                    text_color=str(settings.get("subtitle_text_color") or "#FFFFFF"),
                )
                sub_res = build_subtitles(
                    subtitle_language=sub_lang,
                    script_en=script_en_txt if sub_lang in ("en", "both") else "",
                    script_ar=script_ar_txt if sub_lang in ("ar", "both") else "",
                    audio_path=vo_path,
                    audio_language=vo_lang if vo_path else "none",
                    duration_seconds=dur,
                    style=style,
                    use_whisper=True,
                )
                if sub_res.get("srt"):
                    srt_key, _ = self.storage.asset_path(job_id, "subtitles.srt")
                    srt_bytes = sub_res["srt"].encode("utf-8")
                    self.storage.put_bytes(srt_key, srt_bytes)
                    jobs.create_video_asset(
                        job_id=job_id,
                        company_id=company_id,
                        asset_type="subtitles_srt",
                        storage_key=srt_key,
                        content_type="text/plain; charset=utf-8",
                        size_bytes=len(srt_bytes),
                        sha256=hashlib.sha256(srt_bytes).hexdigest(),
                    )
                if sub_res.get("ass"):
                    ass_key, ass_dest = self.storage.asset_path(job_id, "subtitles.ass")
                    ass_bytes = sub_res["ass"].encode("utf-8")
                    self.storage.put_bytes(ass_key, ass_bytes)
                    jobs.create_video_asset(
                        job_id=job_id,
                        company_id=company_id,
                        asset_type="subtitles_ass",
                        storage_key=ass_key,
                        content_type="text/plain; charset=utf-8",
                        size_bytes=len(ass_bytes),
                        sha256=hashlib.sha256(ass_bytes).hexdigest(),
                    )
                    sub_path = ass_dest
            except Exception as exc:  # noqa: BLE001
                logger.warning("Auto-subtitles skipped for job %s: %s", job_id, exc)

        music_path: Path | None = None
        if music_name and music_name != "none":
            music_dir = Path(__file__).resolve().parent.parent / "assets" / "music"
            candidate = (music_dir / Path(music_name).name).resolve()
            if candidate.is_file() and candidate.parent == music_dir.resolve():
                music_path = candidate

        if vo_path is None and sub_path is None and music_path is None and official_logo is None:
            return

        try:
            out_key, out_dest = self.storage.asset_path(job_id, "composed.mp4")
            aspect = str(settings.get("aspect_ratio") or "16:9")
            comp = compose_video(
                video_path=raw_path,
                output_path=out_dest,
                voiceover_path=vo_path,
                music_path=music_path,
                subtitle_path=sub_path,
                options=ComposeOptions(
                    aspect_ratio=aspect,
                    music_volume=max(0.0, min(1.0, float(settings.get("music_volume") or 0.2))),
                    voiceover_volume=max(0.0, min(2.0, float(settings.get("voiceover_volume") or 1.0))),
                    duck_music=bool(settings.get("duck_music", True)),
                    burn_subtitles=sub_path is not None,
                    logo_path=official_logo,
                    logo_corner="tr",  # logo always top-right; headlines keep clear of it
                ),
            )
            out_bytes = comp.output_path.read_bytes()
            jobs.create_video_asset(
                job_id=job_id,
                company_id=company_id,
                asset_type="composed_video",
                storage_key=out_key,
                content_type="video/mp4",
                size_bytes=comp.probe.size_bytes,
                sha256=hashlib.sha256(out_bytes).hexdigest(),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Auto-compose skipped for job %s: %s", job_id, exc)

    def _best_effort_provider_cleanup(self, urls: list[str]) -> None:
        if not urls:
            return
        try:
            report = self.provider.cleanup_provider_media(urls)
            if not report.all_deleted:
                logger.warning(
                    "Partial provider CDN cleanup (deleted=%d, failed=%d)",
                    len(report.deleted_urls),
                    len(report.failed_urls),
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Provider CDN cleanup skipped/failed: %s", exc)

    _code_check_at = 0.0
    _code_stale = False

    def _code_current(self) -> bool:
        """False when the code on disk changed after this worker started (a git pull or deploy without a
        restart). A stale worker stops taking new jobs, so an old process sharing the database can never render
        a video with yesterday's code; it finishes what it already has and asks to be restarted."""
        now = time.monotonic()
        if now - self._code_check_at < 30:
            return not self._code_stale
        self._code_check_at = now
        try:
            from video.version import CODE_VERSION, _fingerprint

            on_disk = _fingerprint()
            stale = on_disk != CODE_VERSION
        except Exception:  # noqa: BLE001
            return True
        if stale and not self._code_stale:
            logger.error("Video worker %s runs code %s but the files on disk are %s: it takes no new jobs until "
                         "this server is restarted.", self.worker_id, CODE_VERSION, on_disk)
        self._code_stale = stale
        return not stale

    def run_once(self) -> bool:
        """Claim and process a single queued job if available. Returns True if a job ran."""
        if not self._code_current():
            return False
        job = jobs.claim_next_job(self.worker_id)
        if job is None:
            return False
        self.process_job(job)
        return True

    def run_forever(self, stop_event: threading.Event | None = None) -> None:
        """Run dedicated worker loop with bounded concurrency (cleanup owned by main.py)."""
        stop = stop_event or threading.Event()
        # Startup must never kill the worker: a locked DB just delays recovery to the next loop pass.
        startup_ok = False
        while not stop.is_set() and not startup_ok:
            try:
                db.init_db()
                rec = jobs.recover_interrupted_jobs()
                # Jobs owned by a worker process on this machine that no longer exists (server reload,
                # crash) are recovered now instead of after the 15-minute stale window.
                rec_dead = jobs.recover_jobs_of_dead_workers(socket.gethostname())
                from video.version import describe

                logger.warning("Video worker started id=%s code=%s recovery=%s dead_worker_recovery=%s",
                               self.worker_id, describe(), rec, rec_dead)
                startup_ok = True
            except Exception as exc:  # noqa: BLE001
                logger.exception("Video worker startup failed (%s); retrying in 5 s.", exc)
                stop.wait(5)

        concurrency = worker_concurrency()
        last_recovery = time.monotonic()
        failures = 0

        with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="video-worker") as pool:
            in_flight: list[Any] = []
            while not stop.is_set():
                try:
                    write_worker_heartbeat(self.worker_id)
                    in_flight = [f for f in in_flight if not f.done()]
                    # Periodic recovery: jobs orphaned by a crashed sibling worker (or a fast restart that
                    # happened inside the startup cutoff) are picked up without needing another restart.
                    # Live jobs heartbeat every 30 s (see process_job), so 15 minutes of silence is safe.
                    if time.monotonic() - last_recovery > 120:
                        last_recovery = time.monotonic()
                        try:
                            rec = jobs.recover_interrupted_jobs(stale_after_seconds=900)
                            if any(rec.values()):
                                logger.info("Periodic job recovery: %s", rec)
                        except Exception as exc:  # noqa: BLE001
                            logger.warning("Periodic job recovery failed: %s", exc)
                    while len(in_flight) < concurrency and not stop.is_set() and self._code_current():
                        claimed = jobs.claim_next_job(f"{self.worker_id}-{len(in_flight)}")
                        if claimed is None:
                            break
                        in_flight.append(pool.submit(self.process_job, claimed))
                    failures = 0
                except Exception as exc:  # noqa: BLE001 - e.g. "database is locked": back off, never die
                    failures += 1
                    logger.exception("Video worker loop error #%d: %s", failures, exc)
                    stop.wait(timeout=min(30.0, 2.0 * failures))
                    continue

                stop.wait(timeout=self.poll_interval)


def _heartbeat_path():
    return db.DATA_DIR / "video_worker.heartbeat"


def write_worker_heartbeat(worker_id: str) -> None:
    """Liveness marker so the web app can tell users when no worker is running (jobs would sit QUEUED)."""
    try:
        path = _heartbeat_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(f"{time.time():.0f} {worker_id}", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def worker_online(max_age_seconds: float = 45.0) -> bool:
    try:
        raw = _heartbeat_path().read_text(encoding="utf-8").split()[0]
        return (time.time() - float(raw)) <= max_age_seconds
    except (OSError, ValueError, IndexError):
        return False


def start_embedded_worker(stop_event: threading.Event) -> threading.Thread:
    """Run the worker inside the web process (VIDEO_WORKER_EMBEDDED=true): one command for demos.
    A separately started `python -m video.worker` can still run alongside; job claims are atomic."""
    worker = VideoWorker()
    t = threading.Thread(target=worker.run_forever, args=(stop_event,), name="embedded-video-worker", daemon=True)
    t.start()
    return t


def main() -> None:
    load_dotenv()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    stop_event = threading.Event()

    def _handle_signal(_signum: int, _frame: Any) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    worker = VideoWorker()
    worker.run_forever(stop_event)


if __name__ == "__main__":
    main()

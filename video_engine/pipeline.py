"""The $0 scene-video pipeline, from a written brief to a finished MP4 (no paid API is ever called):

1. **Plan** - script + scenes from the free LLM chain (:func:`video_engine.ai_clients.free_chat`: Gemini models,
   then Cloudflare models). If every writer is down, an offline script is built from the brief and the
   company profile (:func:`offline_script`).
2. **Visuals** - realistic style only: stock footage / AI stills / library photos per scene
   (:func:`video_engine.renderers.realistic.realistic_visuals`); 2D and 3D draw their own sets.
3. **Voice** - free voice chain: Gemini TTS models, Cloudflare Aura (English), offline Piper.
4. **Timing** - local whisper word timestamps (audio-envelope timing if whisper fails).
5. **Render** - the style's background feeder + titles, chips, karaoke captions, invoice and end card.
   If the realistic visuals or the 3D browser fail, the video is rendered in the 2D style (fully local).
6. **Subtitles / mix** - ``.ass`` + ``.srt`` sidecars, then voice + ducked music.

Everything except the final MP4 and its sidecars lives in a work folder (``<out>/`` without the extension)
so a re-run - for example after a quota error - resumes with the saved plan, visuals and voice.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from video_engine import compositor
from video_engine.ai_clients import Footage, free_chat, synthesize_voice
from video_engine.config import STYLES, accent_rgb, frame_size
from video_engine.errors import FreeVideoError
from video_engine.renderers import make_feeder
from video_engine.timeline import build_scene_timeline, word_timings, write_ass, write_srt, write_timeline_json

logger = logging.getLogger("postroom.video_engine.pipeline")


@dataclass
class FreeVideoResult:
    """What :func:`render_scene_video` produced."""

    path: Path
    seconds: float  # voice length
    script: str
    credits: str
    sources: list[str]  # visual source per scene (realistic style)
    style: str = "realistic"  # style actually rendered (may be "2d" after a fallback)
    cost_usd: float = 0.0
    thumbnail_path: Path | None = None
    qc_report: dict[str, Any] | None = None
    production_plan_used: bool = False


_BRIEF_LEAD = re.compile(r"^(please\s+)?(create|make|write|produce|generate|explain|describe|show|tell\s+(people|viewers)\s+about)"
                         r"(\s+(a|an|the))?(\s+(short|quick|marketing|promo(tional)?|social))*(\s+(video|reel|clip|ad))?"
                         r"(\s+(about|on|for|explaining))?\s+", re.IGNORECASE)


def offline_script(brief: str, company: dict[str, Any] | None, language: str = "en") -> str:
    """A plain spoken script built without any AI (used only when every free script writer is unavailable):
    the brief's topic, what the company does and offers, and its call to action."""
    c = company or {}
    name = str(c.get("company_name") or "").strip()
    topic = _BRIEF_LEAD.sub("", " ".join((brief or "").split())).strip().rstrip(".!?")
    topic = re.split(r"(?<=[.!?])\s+", topic)[0][:160].rstrip(".!?؟ ") if topic else ""
    if language == "ar":
        parts = [f"هل تحتاج إلى مساعدة في {topic}؟" if topic else "", f"{name} هنا لمساعدتك." if name else "",
                 str(c.get("what_they_do") or "").strip(), str(c.get("offer") or "").strip(),
                 str(c.get("cta") or "").strip() or "تواصل معنا اليوم."]
    else:
        parts = [f"Need help with {topic}?" if topic else "", f"{name} is here to help." if name else "",
                 str(c.get("what_they_do") or "").strip(), str(c.get("offer") or "").strip(),
                 str(c.get("cta") or "").strip() or "Talk to us today."]
    sentences = [x if x[-1:] in ".!?؟" else x + "." for x in (p.strip() for p in parts) if x]
    return " ".join(sentences)


def plan_from_scene_script(brief: str, *, company: dict[str, Any] | None, language: str) -> Any:
    """StudioPlan straight from a "Scene 1 / Visual: / Voiceover:" script (every scene must have spoken words),
    or None for any other brief. Scene visuals, must-show items and on-screen text are kept as written."""
    from video.animated.planner import strip_url_scheme
    from video.animated.studio3d import Beat, StudioPlan
    from video.script_parser import detect_structured_script, parse_script

    try:
        if not detect_structured_script(brief):
            return None
        scenes = parse_script(brief, default_language=language).scenes
    except Exception as exc:  # noqa: BLE001
        logger.warning("Scene script could not be read, planning from the brief instead: %s", exc)
        return None
    if len(scenes) < 1 or any(not sc.voiceover.strip() for sc in scenes):
        return None
    beats = []
    for i, sc in enumerate(scenes):
        say = " ".join(sc.voiceover.split()).strip(' "\'“”')
        visual = " ".join(f"{sc.visual} {('Must show: ' + ', '.join(sc.must_show)) if sc.must_show else ''}".split())
        head = " ".join((sc.on_screen_text or sc.purpose or say).split()[:5])
        kind = "hook" if i == 0 else ("cta" if i == len(scenes) - 1 and len(scenes) > 1 else "point")
        beats.append(Beat(say=say, headline=head, kind=kind, set_name=f"scene{i}", visual=visual))
    c = company or {}
    return StudioPlan(beats=tuple(beats), language=language, cta=str(c.get("cta") or "Talk to us today")[:60],
                      website=strip_url_scheme(str(c.get("website") or "")))


def _plan(work: Path, *, company: dict[str, Any] | None, brief: str, seconds: float, language: str,
          planning_brief: str = "") -> Any:
    """Script + scenes (cached in ``work/plan.json``). ``planning_brief`` (the brief plus notes such as the linked
    image post's picture) guides the shots; the spoken words always come from ``brief`` itself."""
    plan_brief = planning_brief or brief
    from video.animated.studio3d import StudioPlan, plan_beats

    plan_file = work / "plan.json"
    if plan_file.is_file():
        return StudioPlan.from_json(plan_file.read_text(encoding="utf-8"))
    from video_engine.caption_extractor import extract_content_package

    # A scene-by-scene script is followed exactly: one scene each, its Voiceover spoken, its Visual shown.
    scripted = plan_from_scene_script(brief, company=company, language=language)
    if scripted is not None:
        logger.info("Following the client's scene script exactly (%d scenes)", len(scripted.beats))
        plan_file.write_text(scripted.to_json(), encoding="utf-8")
        return scripted
    pkg = extract_content_package(main_description=brief)
    # Character lines ("Ahmed: ...", "Layla: ...") without a Voiceover section: one scene per line, so every
    # scene is spoken by exactly one of the brief's characters.
    if not pkg.voiceover_written and len({d["speaker"] for d in pkg.character_dialogue}) >= 2:
        from video.animated.studio3d import Beat, _add_visuals

        lines = [d for d in pkg.character_dialogue if d["line"].strip()]
        beats = tuple(
            Beat(say=" ".join(d["line"].split()), headline=" ".join(d["line"].split()[:4]),
                 kind="hook" if i == 0 else ("cta" if i == len(lines) - 1 else "point"), set_name=f"scene{i}")
            for i, d in enumerate(lines)
        )
        c = company or {}
        plan = StudioPlan(beats=beats, language=language, cta=str(c.get("cta") or "Talk to us today")[:60],
                          website=str(c.get("website") or "").split("://")[-1].rstrip("/"))
        try:
            plan = _add_visuals(free_chat(), plan, c, plan_brief)
        except FreeVideoError as exc:
            logger.warning("No scene visuals for the dialogue (%s); footage follows the lines", exc)
        logger.info("Following the client's dialogue exactly (%d lines)", len(beats))
        plan_file.write_text(plan.to_json(), encoding="utf-8")
        return plan
    # Words the client wrote to be spoken ("Voiceover: ...") are used exactly.
    locked = str(pkg.voiceover_script or "").strip() if pkg.voiceover_written else ""
    if not locked and len({d["speaker"] for d in pkg.character_dialogue}) >= 2:
        locked = " ".join(d["line"].strip() for d in pkg.character_dialogue if d["line"].strip())
    if locked:
        logger.info("Using the client's own voiceover words (%d words)", len(locked.split()))
    plan = plan_beats(chat=free_chat(), company=company, prompt=plan_brief, seconds=seconds, language=language,
                      words_per_second=2.4, with_visuals=True, locked_script=locked,
                      fallback_script=offline_script(brief, company, language))
    plan = replace(plan, beats=tuple(replace(b, set_name=f"scene{i}") for i, b in enumerate(plan.beats)))
    plan_file.write_text(plan.to_json(), encoding="utf-8")
    return plan


def _breathe_to_length(voice: Path, words: list[Any], target: float) -> bool:
    """A written voiceover shorter than the length the client chose: add natural pauses between its sentences
    (up to 2.2 s each) and a short opening beat on the first picture (up to 1 s), so the video runs close to
    the chosen length instead of ending early. The words are not changed or slowed down. Returns True when the
    voice file was rewritten."""
    import re
    import wave

    import numpy as np

    from video.animated.studio3d import END_HOLD

    have = float(words[-1].end)
    extra = target - END_HOLD - 0.3 - have
    ends = [i for i, w in enumerate(words[:-1]) if re.search(r"[.!?\u061f]$", w.text)]
    if extra < 1.5 or not ends:
        return False
    lead = min(1.0, extra * 0.15)
    gap = min(2.2, (extra - lead) / len(ends))
    try:
        with wave.open(str(voice), "rb") as wf:
            params = wf.getparams()
            raw = wf.readframes(wf.getnframes())
        dtype = {1: np.uint8, 2: np.int16, 4: np.int32}[params.sampwidth]
        audio = np.frombuffer(raw, dtype=dtype).reshape(-1, params.nchannels)
        sr = params.framerate
        silence = np.full((int(gap * sr), params.nchannels), 128 if dtype is np.uint8 else 0, dtype=dtype)
        parts, prev = [np.zeros((int(lead * sr), params.nchannels), dtype=dtype) + silence[:1]], 0
        for i in ends:
            cut = int(((words[i].end + words[i + 1].start) / 2) * sr)
            if prev < cut < len(audio):
                parts += [audio[prev:cut], silence]
                prev = cut
        parts.append(audio[prev:])
        out = np.concatenate(parts)
        with wave.open(str(voice), "wb") as wf:
            wf.setparams(params)
            wf.writeframes(out.astype(dtype).tobytes())
    except Exception as exc:  # noqa: BLE001 - the video is then just shorter
        logger.warning("Could not pace the voiceover to %.0fs: %s", target, exc)
        return False
    logger.info("Scene video: %.1fs opening and %d pauses of %.1fs added so the %.0fs voice fills the chosen %.0fs",
                lead, len(ends), gap, have, target)
    return True


def render_scene_video(
    *,
    company: dict[str, Any] | None,
    brief: str,
    output_path: Path,
    aspect_ratio: str = "9:16",
    seconds: float = 30.0,
    language: str = "en",
    voice_gender: str = "male",
    voice_personality: str = "auto",
    style: str = "realistic",
    character: str | None = None,
    work_dir: Path | None = None,
    music: Path | None = None,
    keep_work: bool = True,
    strict_style: bool = True,
    locked_voiceover: str = "",
    locked_tagline: str = "",
    production_plan: Any = None,
    voiceover_enabled: bool = True,
    subtitle_language: str | None = None,
    footage_source: str = "stock",
    linked_post: Any = None,
) -> FreeVideoResult:
    """Make one scene video.

    ``style``: "realistic" (stock footage / stills), "2d" (flat-vector sets + 2D character) or "3d" (low-poly
    Three.js sets + 3D character). ``character``: "male" | "female" (default: the voice's gender).
    Written next to ``output_path``: ``<name>_timeline.json``, ``<name>.ass`` / ``.srt`` and
    ``<name>_credits.txt``. ``keep_work=False`` deletes the work folder afterwards."""
    from video.animated.studio3d import PRINT_SECONDS

    style = (style or "realistic").lower()
    if style not in STYLES:
        raise FreeVideoError(f"Unknown style {style!r}: use {', '.join(STYLES)}.")
    # Subtitles OFF means no burned-in captions in ANY style (not just no .srt / .ass side files).
    _sub_choice = (
        subtitle_language.strip().lower()
        if subtitle_language is not None
        else (language if voiceover_enabled else "none")
    )
    show_captions = _sub_choice in ("en", "ar")
    if style == "commercial_3d":
        from video_engine.production_engine import produce_commercial_video
        from video_engine.qc_engine import extract_thumbnail, run_quality_control
        from video_engine.requirements_engine import extract_video_requirements

        w, h = frame_size(aspect_ratio)
        p3 = produce_commercial_video(
            company=company or {},
            brief=brief,
            output_path=output_path,
            work_dir=work_dir,
            duration=float(seconds),
            width=w,
            height=h,
            fps=24,
            language=language,
            voice_gender=voice_gender,
            locked_voiceover=locked_voiceover,
            locked_tagline=locked_tagline,
            music=music,
            show_captions=show_captions,
        )
        thumb = output_path.with_name(f"{output_path.stem}_thumb.png")
        try:
            extract_thumbnail(output_path, thumb, at_seconds=min(4.5, max(0.5, float(seconds) * 0.38)))
        except Exception:  # noqa: BLE001
            thumb = None
        req = extract_video_requirements(
            brief,
            company=company,
            ui_video_mode="commercial_3d",
            ui_animation_style="",
            ui_duration=int(round(seconds)),
            ui_aspect_ratio=aspect_ratio,
        )
        qc = run_quality_control(
            output_path,
            req,
            actual_style="commercial_3d",
            srt_path=p3.get("srt_path"),
            ass_path=p3.get("ass_path"),
            thumbnail_path=thumb if thumb and thumb.is_file() else None,
        )
        return FreeVideoResult(
            output_path,
            float(p3["voice_seconds"]),
            str(p3.get("script") or brief),
            "",
            ["commercial_3d"],
            style="commercial_3d",
            thumbnail_path=thumb if thumb and thumb.is_file() else None,
            qc_report=qc,
            production_plan_used=production_plan is not None,
        )
    if style == "glass_promo":
        from video_engine.qc_engine import extract_thumbnail, run_quality_control
        from video_engine.renderers.glass_promo import render_glass_promo
        from video_engine.requirements_engine import extract_video_requirements

        gp = render_glass_promo(
            company=company,
            brief=brief,
            output_path=output_path,
            work_dir=work_dir,
            seconds=float(seconds),
            aspect_ratio=aspect_ratio,
            language=language,
            voice_gender=voice_gender,
            locked_voiceover=locked_voiceover,
            locked_tagline=locked_tagline,
            show_captions=show_captions,
        )
        thumb = output_path.with_name(f"{output_path.stem}_thumb.png")
        try:
            extract_thumbnail(output_path, thumb, at_seconds=min(4.5, max(0.5, float(seconds) * 0.3)))
        except Exception:  # noqa: BLE001
            thumb = None
        req = extract_video_requirements(
            brief,
            company=company,
            ui_video_mode="glass_promo",
            ui_animation_style="",
            ui_duration=int(round(seconds)),
            ui_aspect_ratio=aspect_ratio,
        )
        qc = run_quality_control(
            output_path,
            req,
            actual_style="glass_promo",
            srt_path=gp.get("srt_path"),
            ass_path=gp.get("ass_path"),
            thumbnail_path=thumb if thumb and thumb.is_file() else None,
        )
        return FreeVideoResult(
            output_path,
            float(gp["voice_seconds"]),
            str(gp["script"]),
            "",
            ["glass_promo"],
            style="glass_promo",
            thumbnail_path=thumb if thumb and thumb.is_file() else None,
            qc_report=qc,
            production_plan_used=production_plan is not None,
        )
    work = work_dir or output_path.with_suffix("")
    voice = work / "voiceover.wav"
    work.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pruned = compositor.prune_cache()
    if pruned:
        logger.info("Removed %d old cached downloads", pruned)

    from video_engine.post_link import brief_with_post

    plan = _plan(work, company=company, brief=brief, seconds=seconds, language=language,
                 planning_brief=brief_with_post(brief, linked_post))

    footage: list[Footage] = []
    backdrops: dict[str, Path] = {}
    if style == "realistic":
        from video_engine.renderers.realistic import realistic_visuals

        try:
            from video_engine import ai_clients as _aic

            _aic.set_business_context(" ".join(str((company or {}).get(k) or "") for k in ("what_they_do", "offer")),
                                      company)
            footage, backdrops = realistic_visuals(plan, aspect_ratio, work, footage_source=footage_source,
                                                   company_id=(company or {}).get("id"), company=company,
                                                   hero=getattr(linked_post, "image_path", None),
                                                   cast_hint=getattr(linked_post, "scene", "") or brief)
        except FreeVideoError as exc:
            if strict_style:
                raise FreeVideoError(
                    f"Realistic visuals unavailable ({exc}). Not silently falling back to 2D animation."
                ) from exc
            logger.warning("Realistic visuals unavailable (%s); rendering in the 2D style instead.", exc)
            style = "2d"

    cast: list[Any] = []
    if style == "3d":
        from video_engine.caption_extractor import extract_content_package as _pkg
        from video_engine.renderers.choreography import plan_cast

        cast = plan_cast(plan, default_character=character or voice_gender, company=company,
                         dialogue=_pkg(main_description=brief).character_dialogue, brief=brief)
        logger.info("Animated cast: %s", [c.speaker() for c in cast])

    effective_sub_lang = (
        subtitle_language.strip().lower()
        if subtitle_language is not None
        else (language if voiceover_enabled else "none")
    )
    if not voiceover_enabled:
        voice_seconds = float(seconds)
        words, loudness, method = [], [], "disabled"
        logger.info("Scene video: voiceover disabled; skipping TTS synthesis (%.1fs)", voice_seconds)
    elif voice.is_file():
        from video.voiceover import validate_wav_bytes

        voice_seconds = float(validate_wav_bytes(voice.read_bytes())[0])
        words, loudness, method = word_timings(voice, plan.script, language=language)
    else:
        from video_engine.caption_extractor import extract_content_package

        pkg = extract_content_package(main_description=brief)
        segments = list(pkg.character_dialogue or [])
        if not segments and cast:
            # Animated video with a cast: each person speaks their own lines in a voice that fits them.
            from video_engine.renderers.choreography import dialogue_segments

            segments = dialogue_segments(plan, cast)
        voice_seconds = synthesize_voice(
            plan.script,
            voice,
            language=language,
            gender=voice_gender,
            company=company,
            prompt=brief,
            # "auto" picks the tone from the brief (e.g. calm for legal, energetic for a product launch).
            personality=voice_personality or "auto",
            dialogue_segments=segments or None,
        )
        words, loudness, method = word_timings(voice, plan.script, language=language)
    if voiceover_enabled and words and _breathe_to_length(voice, words, float(seconds)):
        from video.voiceover import validate_wav_bytes

        voice_seconds = float(validate_wav_bytes(voice.read_bytes())[0])
        words, loudness, method = word_timings(voice, plan.script, language=language)
    logger.info("Scene video: %d words timed via %s, %.1fs voice", len(words), method, voice_seconds)
    silent = work / "silent.mp4"

    def render(style: str) -> None:
        starts: dict[str, float] = {}
        if style == "realistic":
            from video_engine.renderers.realistic import clip_starts

            starts = clip_starts(work)
        tl = build_scene_timeline(plan=plan, words=words, loudness=loudness, audio_seconds=voice_seconds,
                                  company=company, aspect_ratio=aspect_ratio, backdrops=backdrops, style=style,
                                  target_seconds=float(seconds), show_captions=show_captions and bool(words),
                                  bg_starts=starts)
        hero = getattr(linked_post, "image_path", None)
        if hero and backdrops:  # the post picture already has the logo printed on it
            tl.branded_sets = {k for k, v in backdrops.items()
                               if str(v) == str(hero) or Path(v).name == "post_hero_motion.mp4"}
        if style == "3d" and len(cast) >= 2:
            from video_engine.renderers.choreography import scene_speakers

            tl.cast, tl.speakers = cast, scene_speakers(plan, cast)
        feeder = make_feeder(style, tl, character=character or voice_gender, ffmpeg_exe=compositor.ffmpeg_exe(),
                             print_seconds=PRINT_SECONDS)
        write_timeline_json(tl, output_path.with_name(f"{output_path.stem}_timeline.json"))
        compositor.encode(tl, silent, feeder=feeder)

    try:
        render(style)
    except Exception as exc:  # noqa: BLE001 - 3D needs a working headless browser; 2D is fully local
        if style != "3d":
            raise
        if strict_style:
            compositor.cleanup(silent)
            raise FreeVideoError(
                f"3D render failed ({exc}). Not silently falling back to 2D animation."
            ) from exc
        logger.warning("3D render failed (%s); rendering in the 2D style instead.", exc)
        compositor.cleanup(silent)
        style = "2d"
        render(style)

    width, height = frame_size(aspect_ratio)
    if effective_sub_lang in ("en", "ar") and words:
        write_ass(words, output_path.with_suffix(".ass"), width=width, height=height, language=effective_sub_lang,
                  accent=accent_rgb(company))
        write_srt(words, output_path.with_suffix(".srt"))

    compositor.mix_audio(silent, voice if voiceover_enabled else None, output_path, voice_seconds=voice_seconds, music=music)
    from video_engine.renderers.realistic import credits_line

    credits = credits_line(footage)
    output_path.with_name(f"{output_path.stem}_credits.txt").write_text(credits, encoding="utf-8")
    compositor.cleanup(silent)  # the big intermediate; plan / voice stay cached unless keep_work=False
    if not keep_work and work_dir is None:
        compositor.cleanup(work)
    return FreeVideoResult(
        output_path,
        voice_seconds,
        plan.script,
        credits,
        [f.source for f in footage],
        style=style,
        production_plan_used=production_plan is not None,
    )


__all__ = ["FreeVideoResult", "offline_script", "render_scene_video"]

"""Centralized, zero-rewrite LinkedIn & social caption extraction service.

Checks explicit user-supplied captions in strict documented precedence order:
1. Dedicated ``explicit_caption`` field  -> ``explicit_user_caption``
2. Main post description section         -> ``main_description``
3. Image generation description section  -> ``image_description``
4. Video generation description section  -> ``video_description``
5. None supplied                         -> ``ai_generated_fallback``

Preserves exact wording, paragraph breaks, punctuation, Unicode/Arabic, emojis,
and hashtags verbatim. Never merges multiple captions and never rewrites them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

SOURCE_EXPLICIT_FIELD = "explicit_user_caption"
SOURCE_MAIN_DESC = "main_description"
SOURCE_IMAGE_DESC = "image_description"
SOURCE_VIDEO_DESC = "video_description"
SOURCE_AI_FALLBACK = "ai_generated_fallback"

# Caption section header labels (supports Markdown #/##/###, bold **...**, and plain-text "Label:")
_CAPTION_LABEL_RE = re.compile(
    r"^(?P<hashes>#{1,6}\s+)?(?:\*\*)?\s*(?P<label>"
    r"linkedin\s+(?:(?:post|video)\s+)?caption|"
    r"post\s+caption|"
    r"social\s+(?:media\s+)?caption|"
    r"caption(?:\s+text)?"
    r")\s*(?:\*\*)?\s*(?::\s*(?P<inline>.*)|(?:\s*[-–—]\s*(?P<dash>.*))|\s*)$",
    re.IGNORECASE,
)

# Section boundaries that terminate a multiline caption block (keeps inline hashtag lines & blank lines intact,
# while stopping before any explicit structural heading such as Hashtags:, Video Title:, Description:, Content:!)
_NEXT_SECTION_RE = re.compile(
    r"^(?:"
    r"#{1,6}\s+\S|"
    r"---+|\*\*\*+|___+|"
    r"(?:\*\*)?\s*(?:"
    r"video\s+title|title|"
    r"hashtags?|tags|"
    r"(?:post\s+|social\s+(?:media\s+)?|linkedin\s+)?caption(?:\s+text)?|"
    r"(?:video\s+|image\s+|post\s+)?(?:description|content)|"
    r"image\s+(?:prompt|brief|generation|instructions?)|"
    r"video\s+(?:prompt|brief|generation|instructions?|script)|"
    r"visual(?:\s+(?:description|prompt|style|direction|brief))?|"
    r"scene\s+\d+|"
    r"storyboard|"
    r"voiceover(?:\s+script)?|narration|script|tagline|"
    r"on[- ]screen\s+(?:copy|text)|"
    r"character\s+dialogue|dialogue|"
    r"brand(?:\s+info(?:rmation)?)?|"
    r"production\s+note|design\s+brief|developer\s+brief|"
    r"alt\s+text|color\s+palette|palette|camera|lighting|music|subtitles|"
    r"duration|aspect\s+ratio|resolution|style|format|notes?|avoid|requirements?"
    r")\s*(?:\([^)]*\))?\s*(?:\*\*)?\s*:"
    r")",
    re.IGNORECASE,
)

_STRUCTURAL_HEADING_LINE_RE = re.compile(
    r"^\s*(?:#{1,6}\s+)?(?:\*\*)?\s*(?:"
    r"video\s+title|title|"
    r"(?:post\s+|social\s+(?:media\s+)?|linkedin\s+)?caption(?:\s+text)?|"
    r"hashtags?|tags|"
    r"(?:video\s+|image\s+|post\s+)?(?:description|content)"
    r")\s*(?:\*\*)?\s*:\s*(.*)$",
    re.IGNORECASE,
)

_HASHTAG_TOKEN_RE = re.compile(r"#[A-Za-z0-9_\u0600-\u06FF]+")


@dataclass(frozen=True)
class ExtractedCaption:
    text: str
    source: str
    label: str = ""
    matched_sources: tuple[str, ...] = field(default_factory=tuple)
    stripped_description: str = ""
    video_title: str = ""
    hashtags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_explicit(self) -> bool:
        return self.source != SOURCE_AI_FALLBACK and bool(self.text)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "source": self.source,
            "label": self.label,
            "is_explicit": self.is_explicit,
            "matched_sources": list(self.matched_sources),
            "video_title": self.video_title,
            "hashtags": list(self.hashtags),
        }


@dataclass(frozen=True)
class ContentPackage:
    """Eight independent content fields extracted without structural heading leakage or duplication."""

    video_title: str = ""
    caption: str = ""
    hashtags: tuple[str, ...] = field(default_factory=tuple)
    on_screen_text: tuple[str, ...] = field(default_factory=tuple)
    voiceover_script: str = ""
    # True only when the client WROTE the spoken words ("Voiceover:" section or a scene script). Words derived
    # from a pasted caption describe the topic; they are never read out word for word.
    voiceover_written: bool = False
    subtitles: str = ""
    character_dialogue: tuple[dict[str, str], ...] = field(default_factory=tuple)
    brand_info: str = ""
    source: str = SOURCE_AI_FALLBACK
    stripped_description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_title": self.video_title,
            "caption": self.caption,
            "hashtags": list(self.hashtags),
            "on_screen_text": list(self.on_screen_text),
            "voiceover_script": self.voiceover_script,
            "subtitles": self.subtitles,
            "character_dialogue": [dict(d) for d in self.character_dialogue],
            "brand_info": self.brand_info,
            "source": self.source,
            "stripped_description": self.stripped_description,
        }


_HASHTAG_LINE_RE = re.compile(r"^(?:#[A-Za-z0-9_\u0600-\u06FF]+(?:\s+|$)){2,}$")
_PRODUCTION_NOISE_RE = re.compile(
    r"\b(?:scene\s+\d+|ffmpeg|aspect\s+ratio\s*:|duration\s*:|resolution\s*:|frame\s+rate\s*:|"
    r"voiceover\s*:|subtitles?\s*:|storyboard|pipeline\s+execution)\b",
    re.IGNORECASE,
)


# Arabic / Urdu section labels mapped to the English headings the parser understands, so a brief written
# in Arabic ("الكابشن: ...", "الهاشتاقات: ...") never leaks its label into the published post.
_LABEL_ALIASES = (
    (r"التعليق\s+الصوتي|السكريبت|النص\s+الصوتي|وائس\s*اوور", "Voiceover"),
    (r"الكابشن|الكابتشن|التعليق|نص\s+المنشور|کیپشن|كيبشن", "Caption"),
    (r"الهاشتاقات|الهاشتاغات|الهاشتاجات|الوسوم|هاشتاق|ہیش\s*ٹیگز?|ہیش\s*ٹیگ", "Hashtags"),
    (r"العنوان|عنوان\s+الفيديو|عنوان", "Title"),
    (r"الوصف|وصف\s+الفيديو|تفصیل", "Description"),
    (r"الترجمة|ترجمة|سب\s*ٹائٹل", "Subtitles"),
)
_LABEL_LINE_RE = [
    (re.compile(rf"^(\s*(?:#{{1,6}}\s+)?(?:\*\*)?\s*)(?:{pat})(\s*(?:\*\*)?\s*[:：])", re.M), eng)
    for pat, eng in _LABEL_ALIASES
]
# "**Caption:** text" / "**Caption**: text" / "__Caption:__ text" -> "Caption: text"
_BOLD_LABEL_RE = re.compile(r"^(\s*(?:#{1,6}\s+)?)(?:\*\*|__)\s*([^\n:*_]{2,40}?)\s*[:：]\s*(?:\*\*|__)\s*", re.M)
_BOLD_LABEL_AFTER_RE = re.compile(r"^(\s*(?:#{1,6}\s+)?)(?:\*\*|__)\s*([^\n:*_]{2,40}?)\s*(?:\*\*|__)\s*[:：]\s*", re.M)


def _normalize_labels(text: str) -> str:
    """Make section labels parseable: drop bold markers around 'Label:' and translate Arabic/Urdu labels."""
    if not text:
        return text or ""
    out = text.replace("\r\n", "\n").replace("\r", "\n")
    out = _BOLD_LABEL_RE.sub(lambda m: f"{m.group(1)}{m.group(2).strip()}: ", out)
    out = _BOLD_LABEL_AFTER_RE.sub(lambda m: f"{m.group(1)}{m.group(2).strip()}: ", out)
    for rx, eng in _LABEL_LINE_RE:
        out = rx.sub(lambda m, e=eng: f"{m.group(1)}{e}:", out)
    out = re.sub(r"^(\s*\w[\w ]{1,30}):：", r"\1:", out, flags=re.M)
    return out


def _extract_unlabeled_trailing_caption(raw: str) -> tuple[str, str, str]:
    """Conservative detector for an unlabeled trailing social caption ending in 2+ hashtags."""
    if not raw:
        return "", "", raw
    normalized = raw.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    end = len(lines) - 1
    while end >= 0 and not lines[end].strip():
        end -= 1
    if end < 1 or not _HASHTAG_LINE_RE.match(lines[end].strip()):
        return "", "", raw
    # Walk backwards up to 16 lines to find the start of the social caption block (stop at headings or dividers).
    start = end
    blank_count = 0
    for i in range(end - 1, -1, -1):
        s = lines[i].strip()
        if not s:
            blank_count += 1
            if blank_count >= 3:
                break
            start = i
            continue
        blank_count = 0
        if re.match(r"^#{1,6}\s+\S", s) or re.match(r"^(?:---+|\*\*\*+|___+)$", s):
            start = i + 1
            break
        if _PRODUCTION_NOISE_RE.search(s):
            return "", "", raw
        start = i
        if end - start >= 18:
            break
    block_lines = lines[start : end + 1]
    while block_lines and not block_lines[0].strip():
        block_lines.pop(0)
        start += 1
    # Must contain actual prose before the hashtag line.
    if len([ln for ln in block_lines if ln.strip()]) < 2:
        return "", "", raw
    caption_text = "\n".join(block_lines)
    if _PRODUCTION_NOISE_RE.search(caption_text):
        return "", "", raw
    remaining = "\n".join(lines[:start] + lines[end + 1 :]).strip()
    return caption_text, "trailing_hashtag_caption", remaining


def _extract_from_text(raw: str) -> tuple[str, str, str]:
    """Extract (caption_text, matched_label, remaining_visual_text) from a description block.

    Preserves internal newlines, blank lines, punctuation, Unicode, emojis, and hashtags verbatim.
    """
    if not raw:
        return "", "", ""
    # Normalize CRLF -> LF only; never strip inner spaces, punctuation, or emojis.
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start_idx = -1
    matched_label = ""
    inline_first = ""
    header_level = 0

    for i, ln in enumerate(lines):
        m = _CAPTION_LABEL_RE.match(ln.strip())
        if m:
            start_idx = i
            matched_label = " ".join(m.group("label").split())
            inline_first = (m.group("inline") or m.group("dash") or "")
            hashes = (m.group("hashes") or "").strip()
            header_level = len(hashes)
            break

    if start_idx < 0:
        return _extract_unlabeled_trailing_caption(raw)

    body_lines: list[str] = []
    if inline_first:
        # Remove only balanced surrounding quotes if the whole inline value was wrapped in quotes.
        cleaned_inline = inline_first
        if (
            len(cleaned_inline) >= 2
            and cleaned_inline[0] == cleaned_inline[-1]
            and cleaned_inline[0] in ('"', "'")
        ):
            cleaned_inline = cleaned_inline[1:-1]
        body_lines.append(cleaned_inline)

    end_idx = len(lines)
    for j in range(start_idx + 1, len(lines)):
        cur = lines[j]
        stripped = cur.strip()
        # A blank line or hashtag line is ALWAYS part of the caption until a new section heading appears.
        if stripped and not stripped.startswith("#") or (stripped.startswith("#") and stripped.startswith("# ")):
            # Distinguish Markdown heading ("# Heading") from hashtag ("#SaudiBusiness")
            is_md_heading = bool(re.match(r"^#{1,6}\s+\S", stripped))
            if is_md_heading:
                if header_level > 0:
                    cur_level = len(stripped.split(" ", 1)[0])
                    if cur_level <= header_level:
                        end_idx = j
                        break
                else:
                    end_idx = j
                    break
            elif _NEXT_SECTION_RE.match(stripped):
                end_idx = j
                break
        body_lines.append(cur)

    # Trim only leading/trailing blank lines around the block — preserve inner blank lines & formatting!
    while body_lines and not body_lines[0].strip():
        body_lines.pop(0)
    while body_lines and not body_lines[-1].strip():
        body_lines.pop()

    caption_text = "\n".join(body_lines)
    if not caption_text.strip():
        return "", "", raw

    remaining = "\n".join(lines[:start_idx] + lines[end_idx:]).strip()
    return caption_text, matched_label, remaining


def _dedupe_blocks(text: str) -> str:
    """Remove duplicated paragraph blocks or verbatim half-repeats while preserving formatting."""
    norm = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not norm.strip():
        return ""
    blocks = [b for b in re.split(r"\n{2,}", norm) if b.strip()]
    seen: set[str] = set()
    unique: list[str] = []
    for b in blocks:
        key = re.sub(r"\s+", " ", b.strip()).lower()
        if key not in seen:
            seen.add(key)
            unique.append(b.strip("\n"))
    return "\n\n".join(unique)


def _extract_named_section(raw: str, label_pattern: str) -> tuple[str, str]:
    """Extract (section_body, remaining_text) for a heading matching ``label_pattern``."""
    if not raw or not raw.strip():
        return "", raw or ""
    rx = re.compile(
        rf"^(?:#{{1,6}}\s+)?(?:\*\*)?\s*(?:{label_pattern})\s*(?:\*\*)?\s*(?::\s*(?P<inline>.*)|(?:\s*[-–—]\s*(?P<dash>.*))|\s*)$",
        re.IGNORECASE,
    )
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start_idx = -1
    inline_first = ""
    for i, ln in enumerate(lines):
        m = rx.match(ln.strip())
        if m:
            start_idx = i
            inline_first = (m.group("inline") or m.group("dash") or "").strip()
            break
    if start_idx < 0:
        return "", raw
    body: list[str] = []
    if inline_first:
        body.append(inline_first)
    end_idx = len(lines)
    for j in range(start_idx + 1, len(lines)):
        st = lines[j].strip()
        if st and _NEXT_SECTION_RE.match(st):
            end_idx = j
            break
        body.append(lines[j])
    while body and not body[0].strip():
        body.pop(0)
    while body and not body[-1].strip():
        body.pop()
    remaining = "\n".join(lines[:start_idx] + lines[end_idx:]).strip()
    return "\n".join(body), remaining


def _extract_hashtags_list(text: str) -> tuple[str, ...]:
    seen: set[str] = set()
    tags: list[str] = []
    for tok in _HASHTAG_TOKEN_RE.findall(text or ""):
        low = tok.lower()
        if low not in seen:
            seen.add(low)
            tags.append(tok)
    return tuple(tags)


def _strip_structural_headings(text: str) -> str:
    """Remove standalone structural heading lines (Video Title:, Caption:, Hashtags:, Description:, Content:)."""
    if not text:
        return ""
    out_lines: list[str] = []
    for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        m = _STRUCTURAL_HEADING_LINE_RE.match(ln)
        if m:
            val = (m.group(1) or "").strip()
            if val:
                out_lines.append(val)
            continue
        out_lines.append(ln)
    return "\n".join(out_lines).strip()


_NOT_SPEAKERS = {
    "http", "https", "note", "notes", "scene", "visual", "visuals", "music", "audio", "voiceover", "voice over",
    "vo", "narrator", "narration", "caption", "cta", "title", "headline", "subtitle", "subtitles", "duration",
    "aspect ratio", "platform", "tone", "style", "camera", "shot", "transition", "sfx", "text", "on screen text",
    "end card", "logo", "brand", "goal", "audience", "length", "language", "format", "setting", "location",
}


def _structured_voiceover(text: str) -> str:
    """Spoken words of a scene-by-scene script, or "" when the text is not one."""
    try:
        from video.script_parser import detect_structured_script, parse_script

        if not detect_structured_script(text):
            return ""
        return " ".join(sc.voiceover.strip() for sc in parse_script(text).scenes if sc.voiceover.strip())
    except Exception:  # noqa: BLE001 - a parsing problem must not break caption extraction
        return ""


def extract_content_package(
    *,
    explicit_caption: str = "",
    main_description: str = "",
    image_description: str = "",
    video_description: str = "",
    brand_info: str = "",
) -> ContentPackage:
    """Extract all 8 independent content fields without structural heading leakage or duplication."""
    explicit_caption, main_description = _normalize_labels(explicit_caption), _normalize_labels(main_description)
    image_description, video_description = _normalize_labels(image_description), _normalize_labels(video_description)
    raw = (explicit_caption or main_description or image_description or video_description or "").strip()
    if not raw:
        return ContentPackage(brand_info=brand_info)

    working = (explicit_caption or "").strip() or (main_description or "").strip() or (image_description or "").strip() or (video_description or "").strip()

    # 1. Video Title
    video_title, working = _extract_named_section(working, r"video\s+title|title")
    video_title = _dedupe_blocks(video_title).split("\n")[0].strip() if video_title else ""

    # 2. Hashtags (explicit Hashtags:/Tags: section — may appear multiple times if duplicated!)
    collected_tags: list[str] = []
    while True:
        tag_block, next_working = _extract_named_section(working, r"hashtags?|tags")
        if not tag_block and next_working == working:
            break
        for t in _extract_hashtags_list(tag_block):
            if t.lower() not in {x.lower() for x in collected_tags}:
                collected_tags.append(t)
        working = next_working

    # 3. Voiceover / Script / Narration
    voiceover_script, working = _extract_named_section(working, r"voiceover(?:\s+script)?|narration|script")
    voiceover_script = _dedupe_blocks(_strip_structural_headings(voiceover_script))
    # Never include hashtags inside spoken voiceover
    voiceover_script = re.sub(r"(?:^|\s)#[A-Za-z0-9_\u0600-\u06FF]+", "", voiceover_script).strip()
    structured_vo = _structured_voiceover(raw)
    if structured_vo:
        # "Scene 1 / Visual: / Voiceover:" scripts: the spoken words are every scene's Voiceover line in order,
        # never the scene headings or timings that sit between them.
        voiceover_script = structured_vo

    # 4. On-screen text
    ost_raw, working = _extract_named_section(working, r"on[- ]screen\s+(?:copy|text)")
    on_screen_text = tuple(ln.strip("•-* \t") for ln in ost_raw.splitlines() if ln.strip()) if ost_raw else ()

    # 5. Subtitles
    subtitles_raw, working = _extract_named_section(working, r"subtitles?")

    # 6. Brand info
    extracted_brand, working = _extract_named_section(working, r"brand(?:\s+info(?:rmation)?)?")
    final_brand = (brand_info or extracted_brand).strip()

    # 7. Character dialogue (lines like "Alex: Hello..." when not a structural heading)
    dialogue: list[dict[str, str]] = []
    for ln in working.splitlines():
        m_diag = re.match(r"^\s*([A-Z][A-Za-z0-9_ ]{1,24})\s*:\s+(.+)$", ln.strip())
        if m_diag and not _STRUCTURAL_HEADING_LINE_RE.match(ln):
            spk, line = m_diag.group(1).strip(), m_diag.group(2).strip()
            if spk.lower() not in _NOT_SPEAKERS and not structured_vo:
                dialogue.append({"speaker": spk, "line": line})

    # 8. Caption
    cap_text, _lbl, remaining = _extract_from_text(working)
    if not cap_text and explicit_caption.strip():
        cap_text = _strip_structural_headings(working)
    cap_text = _dedupe_blocks(cap_text)

    # If hashtags weren't in a separate Hashtags: section, extract any from caption for metadata
    if not collected_tags and cap_text:
        collected_tags = list(_extract_hashtags_list(cap_text))

    voiceover_written = bool(voiceover_script)
    # Derive voiceover_script from clean caption prose (minus hashtags) if no explicit Voiceover: section
    if not voiceover_script and cap_text:
        prose_lines = [
            ln for ln in cap_text.splitlines()
            if ln.strip() and not _HASHTAG_LINE_RE.match(ln.strip())
        ]
        voiceover_script = re.sub(r"\s*#[A-Za-z0-9_\u0600-\u06FF]+", "", "\n".join(prose_lines)).strip()

    source = SOURCE_EXPLICIT_FIELD if explicit_caption.strip() else (
        SOURCE_MAIN_DESC if main_description.strip() else (
            SOURCE_IMAGE_DESC if image_description.strip() else SOURCE_VIDEO_DESC
        )
    )
    return ContentPackage(
        video_title=video_title,
        caption=cap_text,
        hashtags=tuple(collected_tags),
        on_screen_text=on_screen_text,
        voiceover_script=voiceover_script,
        voiceover_written=voiceover_written,
        subtitles=(subtitles_raw or voiceover_script).strip(),
        character_dialogue=tuple(dialogue),
        brand_info=final_brand,
        source=source if cap_text else SOURCE_AI_FALLBACK,
        stripped_description=_strip_structural_headings(remaining),
    )


def extract_explicit_caption(
    *,
    explicit_caption: str = "",
    main_description: str = "",
    image_description: str = "",
    video_description: str = "",
) -> ExtractedCaption:
    """Resolve explicit user caption by strict precedence without merging or rewriting."""
    candidates: list[tuple[str, str, str, str, str, tuple[str, ...]]] = []
    explicit_caption, main_description = _normalize_labels(explicit_caption), _normalize_labels(main_description)
    image_description, video_description = _normalize_labels(image_description), _normalize_labels(video_description)

    exp = (explicit_caption or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if exp.strip():
        # If the explicit_caption itself contains structural headings (Video Title:, Caption:, Hashtags:),
        # extract cleanly without leaking headings or duplicating blocks; otherwise preserve byte-for-byte.
        if re.search(r"^\s*(?:#{1,6}\s+)?(?:\*\*)?(?:video\s+title|caption|hashtags?)\s*(?:\*\*)?\s*:", exp, re.I | re.M):
            pkg = extract_content_package(explicit_caption=exp)
            candidates.append((SOURCE_EXPLICIT_FIELD, pkg.caption or _dedupe_blocks(_strip_structural_headings(exp)), "explicit_caption", main_description or "", pkg.video_title, pkg.hashtags))
        else:
            candidates.append((SOURCE_EXPLICIT_FIELD, _dedupe_blocks(exp) if exp.count("\n\n") >= 2 else exp, "explicit_caption", main_description or "", "", ()))

    for src_key, raw in (
        (SOURCE_MAIN_DESC, main_description),
        (SOURCE_IMAGE_DESC, image_description),
        (SOURCE_VIDEO_DESC, video_description),
    ):
        raw_str = raw or ""
        title, after_title = _extract_named_section(raw_str, r"video\s+title|title")
        tags_list: list[str] = []
        scan_str = after_title
        while True:
            tb, nxt = _extract_named_section(scan_str, r"hashtags?|tags")
            if not tb and nxt == scan_str:
                break
            for t in _extract_hashtags_list(tb):
                if t.lower() not in {x.lower() for x in tags_list}:
                    tags_list.append(t)
            scan_str = nxt
        text, label, remaining = _extract_from_text(scan_str)
        if text.strip():
            deduped = _dedupe_blocks(text)
            candidates.append((src_key, deduped, label, remaining, title.strip(), tuple(tags_list)))

    if not candidates:
        return ExtractedCaption(
            text="",
            source=SOURCE_AI_FALLBACK,
            label="",
            matched_sources=(),
            stripped_description=main_description or image_description or video_description or "",
        )

    chosen_src, chosen_text, chosen_label, chosen_remaining, chosen_title, chosen_tags = candidates[0]
    matched_sources = tuple(src for src, *_rest in candidates)
    return ExtractedCaption(
        text=chosen_text,
        source=chosen_src,
        label=chosen_label,
        matched_sources=matched_sources,
        stripped_description=chosen_remaining,
        video_title=chosen_title,
        hashtags=chosen_tags,
    )


def strip_caption_section(description: str) -> str:
    """Return description with any explicit LinkedIn/Social caption section removed for visual prompts."""
    description = _normalize_labels(description or "")
    _cap, _lbl, remaining = _extract_from_text(description)
    # Hashtag blocks are post metadata, never visual direction (they invite text on screen).
    while True:
        _tags, nxt = _extract_named_section(remaining, r"hashtags?|tags")
        if nxt == remaining:
            break
        remaining = nxt
    return remaining if remaining.strip() else description


__all__ = [
    "SOURCE_AI_FALLBACK",
    "SOURCE_EXPLICIT_FIELD",
    "SOURCE_IMAGE_DESC",
    "SOURCE_MAIN_DESC",
    "SOURCE_VIDEO_DESC",
    "ContentPackage",
    "ExtractedCaption",
    "extract_content_package",
    "extract_explicit_caption",
    "strip_caption_section",
]

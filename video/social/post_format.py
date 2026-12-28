"""One layout for every social post Postroom writes or publishes (images and videos, every platform).

The message comes first, in short paragraphs; the hashtags always sit on their own line after a blank line, the
way professional posts look, never glued to the last sentence:

    Inventory errors cost more than most retailers think.

    One client cut discrepancies by 75% in three months.

    #ERPSolutions #RetailTech #SaudiBusiness
"""
from __future__ import annotations

import re

_TRAILING_TAGS = re.compile(r"(?:[ \t]*\n?[ \t]*#[\w\u0600-\u06FF]+)+[ \t]*\n?\s*$", re.UNICODE)
_TAG = re.compile(r"#[\w\u0600-\u06FF]+", re.UNICODE)


def split_hashtags(text: str) -> tuple[str, list[str]]:
    """(message, hashtags at its end). Hashtags inside a sentence stay where they are."""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    m = _TRAILING_TAGS.search(t)
    if not m:
        return t, []
    tags = _TAG.findall(m.group(0))
    return t[: m.start()].rstrip(), tags


def format_post(text: str, platform: str = "") -> str:
    """The post with tidy paragraphs and its closing hashtags on their own line after a blank line (deduplicated,
    same order). Safe to run more than once."""
    body, tags = split_hashtags(text)
    lines = [ln.rstrip() for ln in body.split("\n")]
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    seen: set[str] = set()
    uniq = []
    for tag in tags:
        if tag.lower() not in seen:
            seen.add(tag.lower())
            uniq.append(tag)
    if not uniq:
        return body
    return f"{body}\n\n{' '.join(uniq)}" if body else " ".join(uniq)


__all__ = ["format_post", "split_hashtags"]

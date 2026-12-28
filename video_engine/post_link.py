"""Link a video to the company's own image post on the same message.

Clients often make an image post first and then a video from the same text. The video should then look like
the picture: the same scene, the same place, and (while the post's image file is still kept) the picture itself
as a shot. A post counts as the same message when most of the brief's words are in the post's caption or image
brief, or when the job names the post (``source_draft_id``).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_STOP = set("""a an the and or but of to in on for with at by from is are was were be been it its this that these
those you your we our they their as not no do does did can will just about into over than then so very more most
how what why when who which also each every all any some such here there out up down""".split())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z\u0600-\u06ff]{3,}", (text or "").lower()) if w not in _STOP}


def post_scene(image_prompt: str) -> str:
    """The scene sentence of a post's image prompt ("Primary scene: ...")."""
    m = re.search(r"Primary scene:\s*(.+?)(?:\.\s|$)", image_prompt or "", re.DOTALL)
    return " ".join((m.group(1) if m else "").split())[:400]


@dataclass(frozen=True)
class LinkedPost:
    draft_id: int
    caption: str
    scene: str
    image_path: Path | None


def find_linked_post(company_id: int, brief: str, *, draft_id: int | None = None, limit: int = 30) -> LinkedPost | None:
    """The image post this video is about, or None. Never raises."""
    try:
        import db

        drafts = [db.get_draft(int(draft_id), int(company_id))] if draft_id else db.list_drafts(int(company_id), limit)
        want = _words(brief)
        best: tuple[float, dict[str, Any]] | None = None
        for d in drafts:
            if not d or not (d.get("image_prompt") or d.get("image_path")):
                continue
            have = _words(f"{d.get('caption') or ''} {post_scene(str(d.get('image_prompt') or ''))}")
            share = len(want & have) / max(1, len(want)) if want else 0.0
            if draft_id or (len(want) >= 5 and share >= 0.5):
                if best is None or share > best[0]:
                    best = (share, d)
        if best is None:
            return None
        d = best[1]
        p = Path(str(d.get("image_path") or ""))
        linked = LinkedPost(int(d["id"]), str(d.get("caption") or ""), post_scene(str(d.get("image_prompt") or "")),
                            p if str(d.get("image_path") or "") and p.is_file() else None)
        logger.info("Video linked to image post %s (%.0f%% of the brief's words; picture %s)", linked.draft_id,
                    best[0] * 100, "kept" if linked.image_path else "expired")
        return linked
    except Exception as exc:  # noqa: BLE001 - linking is a bonus, never a failure
        logger.warning("Image post link skipped: %s", exc)
        return None


def brief_with_post(brief: str, post: LinkedPost | None) -> str:
    """The brief plus one line about the linked post's picture, for the planners (not for the spoken words)."""
    if post is None or not post.scene:
        return brief
    return (f"{brief}\n\nThe company's image post for this same message shows: {post.scene}. Keep the video's "
            "look and setting consistent with that picture.")


__all__ = ["LinkedPost", "brief_with_post", "find_linked_post", "post_scene"]

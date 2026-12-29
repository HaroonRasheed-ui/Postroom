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

logger = logging.getLogger("postroom.video_engine.post_link")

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


def _draft_caption(d: dict[str, Any]) -> str:
    """All caption text a draft holds (drafts keep a list of captions; older rows may have a single one)."""
    caps = d.get("captions") or []
    if isinstance(caps, str):
        caps = [caps]
    return " ".join([str(c) for c in caps if c] + [str(d.get(k) or "") for k in ("caption", "selected_caption")])


def _draft_image_file(d: dict[str, Any]) -> Path | None:
    """The draft's picture as a local file: from temporary storage (image_key) or its saved path."""
    try:
        import temp_storage

        key = str(d.get("image_key") or "").strip()
        if key:
            data = temp_storage.get_storage().get_bytes(key)
            if data:
                from video_engine.config import cache_dir

                out = cache_dir() / "post_images" / f"draft_{int(d['id'])}.png"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
                return out
    except Exception as exc:  # noqa: BLE001
        logger.info("Post image %s not in storage: %s", d.get("id"), exc)
    p = Path(str(d.get("image_path") or ""))
    return p if str(d.get("image_path") or "") and p.is_file() else None


def find_linked_post(company_id: int, brief: str, *, draft_id: int | None = None, limit: int = 30) -> LinkedPost | None:
    """The image post this video is about, or None. Never raises."""
    try:
        import db

        drafts = [db.get_draft(int(draft_id), int(company_id))] if draft_id else db.list_drafts(int(company_id), 10)
        want = _words(brief)
        best: tuple[float, dict[str, Any]] | None = None
        best_rank = -1.0
        # Newest first. The same idea is often used for several posts in a row: the video belongs to the post
        # made just before it, so recency outweighs a few more shared words with an older post.
        drafts = sorted((d for d in drafts if d), key=lambda d: int(d.get("id") or 0), reverse=True)
        for pos, d in enumerate(drafts):
            if not d or not (d.get("image_prompt") or d.get("image_path") or d.get("image_key")):
                continue
            # The brief may be the post's caption OR the same post idea typed for the picture; the draft keeps the
            # caption, the alt text and the full picture prompt (written from that idea), so all of them count.
            have = _words(f"{_draft_caption(d)} {d.get('alt_text') or ''} {d.get('image_prompt') or ''}")
            share = len(want & have) / max(1, len(want)) if want else 0.0
            if draft_id or (len(want) >= 5 and share >= 0.45):
                rank = share + 0.25 * (1.0 - pos / max(1, len(drafts)))
                if best is None or rank > best_rank:
                    best, best_rank = (share, d), rank
        if best is None:
            logger.info("No image post matches this video's brief (%d drafts checked)", len(drafts))
            return None
        d = best[1]
        linked = LinkedPost(int(d["id"]), _draft_caption(d), post_scene(str(d.get("image_prompt") or "")),
                            _draft_image_file(d))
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

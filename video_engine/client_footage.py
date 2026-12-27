"""A client's own video clips (office, team, products), used as the footage of their realistic videos.

Each company has its own folder (``DATA_DIR/client_footage/company_<id>``) with the clips and an ``index.json``
that keeps the upload order and what ffprobe found (duration, size). Clips are never shared between companies.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

ALLOWED_EXT = (".mp4", ".mov", ".webm", ".m4v")
MAX_CLIP_BYTES = 200 * 1024 * 1024
MAX_CLIPS = 30
MIN_SECONDS = 1.5


class FootageError(ValueError):
    """A clip that cannot be used (wrong type, too big, unreadable, too short)."""


def footage_dir(company_id: int) -> Path:
    import db

    d = Path(db.DATA_DIR) / "client_footage" / f"company_{int(company_id)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _index_path(company_id: int) -> Path:
    return footage_dir(company_id) / "index.json"


def _read_index(company_id: int) -> list[dict[str, Any]]:
    p = _index_path(company_id)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return [c for c in data if isinstance(c, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_index(company_id: int, items: list[dict[str, Any]]) -> None:
    p = _index_path(company_id)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1), encoding="utf-8")
    tmp.replace(p)


def probe(path: Path) -> dict[str, Any]:
    """Duration, width and height of the first video stream (raises FootageError when there is none)."""
    from video.composer import check_ffmpeg_available

    _, ffprobe = check_ffmpeg_available()
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height:format=duration", "-of", "json", str(path)],
            capture_output=True, timeout=60, check=False, text=True,
        )
        data = json.loads(out.stdout or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise FootageError("This file could not be read as a video.") from exc
    streams = data.get("streams") or []
    if not streams:
        raise FootageError("This file has no video in it.")
    w, h = int(streams[0].get("width") or 0), int(streams[0].get("height") or 0)
    dur = float((data.get("format") or {}).get("duration") or 0.0)
    if not w or not h:
        raise FootageError("This file has no video in it.")
    if dur < MIN_SECONDS:
        raise FootageError(f"Clips must be at least {MIN_SECONDS:g} seconds long.")
    return {"duration": round(dur, 2), "width": w, "height": h}


def list_clips(company_id: int | None) -> list[dict[str, Any]]:
    """The company's clips in upload order (only those still on disk)."""
    if company_id is None:
        return []
    d = footage_dir(int(company_id))
    out = []
    for c in _read_index(int(company_id)):
        p = d / str(c.get("file") or "")
        if p.is_file():
            out.append({**c, "path": str(p)})
    return out


def clip_paths(company_id: int | None) -> list[Path]:
    return [Path(c["path"]) for c in list_clips(company_id)]


def save_clip(company_id: int, filename: str, src: Path) -> dict[str, Any]:
    """Move an uploaded temp file into the company's folder after checking it is a usable video."""
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise FootageError("Upload an MP4, MOV, M4V or WEBM video.")
    if src.stat().st_size > MAX_CLIP_BYTES:
        raise FootageError("Each clip must be under 200 MB.")
    items = _read_index(company_id)
    if len(items) >= MAX_CLIPS:
        raise FootageError(f"You can keep up to {MAX_CLIPS} clips. Remove some first.")
    meta = probe(src)
    clip_id = uuid.uuid4().hex[:12]
    dest = footage_dir(company_id) / f"{clip_id}{ext}"
    src.replace(dest)
    label = re.sub(r"[^\w .-]", "", Path(filename).stem)[:60] or "clip"
    item = {"id": clip_id, "file": dest.name, "label": label, "size": dest.stat().st_size,
            "uploaded_at": int(time.time()), **meta}
    items.append(item)
    _write_index(company_id, items)
    return {**item, "path": str(dest)}


def delete_clip(company_id: int, clip_id: str) -> bool:
    items = _read_index(company_id)
    gone = next((c for c in items if c.get("id") == clip_id), None)
    if gone is None:
        return False
    try:
        (footage_dir(company_id) / str(gone.get("file") or "")).unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not delete clip file %s: %s", gone.get("file"), exc)
    _write_index(company_id, [c for c in items if c is not gone])
    return True


def reorder(company_id: int, ids: list[str]) -> list[dict[str, Any]]:
    """Put the clips in the given order (unknown ids are ignored, missing ones keep their place at the end)."""
    items = _read_index(company_id)
    by_id = {c.get("id"): c for c in items}
    ordered = [by_id[i] for i in ids if i in by_id]
    ordered += [c for c in items if c not in ordered]
    _write_index(company_id, ordered)
    return list_clips(company_id)


__all__ = ["ALLOWED_EXT", "FootageError", "MAX_CLIPS", "MAX_CLIP_BYTES", "clip_paths", "delete_clip",
           "footage_dir", "list_clips", "probe", "reorder", "save_clip"]

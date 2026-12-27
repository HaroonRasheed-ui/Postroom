"""Content-aware safe-zone detection and overlay placement (faces, people, subject, platform margins)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np


@dataclass(frozen=True)
class Box:
    x: float  # normalized 0..1
    y: float
    w: float
    h: float
    kind: str  # "face" | "person" | "subject" | "text"

    @property
    def x2(self) -> float:
        return self.x + self.w

    @property
    def y2(self) -> float:
        return self.y + self.h

    @property
    def area(self) -> float:
        return max(0.0, self.w) * max(0.0, self.h)


_ANALYSIS_CACHE: dict[tuple[str, int], dict[str, Any]] = {}

_FACE_CASCADE: "cv2.CascadeClassifier | None" = None
_PROFILE_CASCADE: "cv2.CascadeClassifier | None" = None
_HOG: "cv2.HOGDescriptor | None" = None


_WARNED = False


def detectors_available() -> bool:
    """False on OpenCV 5+, which dropped the Haar face cascade and the HOG people detector."""
    return hasattr(cv2, "CascadeClassifier") and hasattr(cv2, "HOGDescriptor")


def _warn_once() -> None:
    global _WARNED
    if not _WARNED:
        _WARNED = True
        import logging

        logging.getLogger(__name__).warning(
            "Face/person detection unavailable (OpenCV %s). Install opencv-python-headless>=4.9,<5 so video titles "
            "avoid people; layouts fall back to picking the calmest area of the shot.", getattr(cv2, "__version__", "?"))


def _get_face_cascade() -> "cv2.CascadeClassifier | None":
    global _FACE_CASCADE
    if not detectors_available():
        _warn_once()
        return None
    if _FACE_CASCADE is None:
        xml = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if xml.is_file():
            _FACE_CASCADE = cv2.CascadeClassifier(str(xml))
    return _FACE_CASCADE


def _get_profile_cascade() -> "cv2.CascadeClassifier | None":
    """Side-on faces (people looking at a screen or at each other), which the frontal cascade misses."""
    global _PROFILE_CASCADE
    if not detectors_available():
        return None
    if _PROFILE_CASCADE is None:
        xml = Path(cv2.data.haarcascades) / "haarcascade_profileface.xml"
        if xml.is_file():
            _PROFILE_CASCADE = cv2.CascadeClassifier(str(xml))
    return _PROFILE_CASCADE


def _get_hog() -> "cv2.HOGDescriptor":
    global _HOG
    if _HOG is None:
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        _HOG = hog
    return _HOG


def _pad_box(b: Box, pad: float = 0.04) -> Box:
    nx = max(0.0, b.x - pad)
    ny = max(0.0, b.y - pad)
    nx2 = min(1.0, b.x2 + pad)
    ny2 = min(1.0, b.y2 + pad)
    return Box(nx, ny, max(0.0, nx2 - nx), max(0.0, ny2 - ny), b.kind)


def detect_boxes_in_frame(bgr: np.ndarray) -> list[Box]:
    """Detect faces, people, main subject (saliency), and existing text in one BGR frame."""
    if bgr is None or bgr.size == 0:
        return []
    fh, fw = bgr.shape[:2]
    scale = min(1.0, 480.0 / max(fw, fh))
    small = cv2.resize(bgr, (max(64, int(fw * scale)), max(64, int(fh * scale)))) if scale < 1.0 else bgr
    sh, sw = small.shape[:2]
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    boxes: list[Box] = []

    # 1. Faces
    fc = _get_face_cascade()
    if fc is not None and not fc.empty():
        faces = fc.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=4, minSize=(24, 24))
        for (x, y, w, h) in faces:
            boxes.append(Box(x / sw, y / sh, w / sw, h / sh, "face"))
    pc = _get_profile_cascade()
    if pc is not None and not pc.empty():
        for flipped in (False, True):  # the cascade only knows one direction: run it on the mirror too
            g = cv2.flip(gray, 1) if flipped else gray
            for (x, y, w, h) in pc.detectMultiScale(g, scaleFactor=1.15, minNeighbors=5, minSize=(24, 24)):
                fx = (sw - x - w) if flipped else x
                boxes.append(Box(fx / sw, y / sh, w / sw, h / sh, "face"))

    # 2. People (HOG)
    try:
        hog = _get_hog()
        rects, _ = hog.detectMultiScale(small, winStride=(8, 8), padding=(8, 8), scale=1.08)
        for (x, y, w, h) in rects:
            boxes.append(Box(max(0.0, x / sw), max(0.0, y / sh), min(1.0, w / sw), min(1.0, h / sh), "person"))
    except Exception:  # noqa: BLE001
        pass

    # 3. Main subject fallback (spectral residual / gradient energy)
    if not boxes:
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        mag = cv2.magnitude(gx, gy)
        blur = cv2.GaussianBlur(mag, (21, 21), 0)
        thresh_val = float(np.percentile(blur, 82))
        mask = (blur >= thresh_val).astype(np.uint8) * 255
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if cnts:
            biggest = max(cnts, key=cv2.contourArea)
            x, y, w, h = cv2.boundingRect(biggest)
            if (w * h) > (sw * sh * 0.02):
                boxes.append(Box(x / sw, y / sh, w / sw, h / sh, "subject"))

    return boxes


def _union_and_pad(boxes: list[Box], pad: float = 0.04) -> list[Box]:
    """Group boxes by kind and pad by 4% of frame size."""
    out: list[Box] = []
    for kind in ("face", "person", "subject", "text"):
        group = [b for b in boxes if b.kind == kind]
        if not group:
            continue
        x1 = min(b.x for b in group)
        y1 = min(b.y for b in group)
        x2 = max(b.x2 for b in group)
        y2 = max(b.y2 for b in group)
        out.append(_pad_box(Box(x1, y1, x2 - x1, y2 - y1, kind), pad=pad))
    return out


def analyze_media_safe_zones(media_path: str | Path, *, fps_sample: float = 3.0, max_frames: int = 12) -> dict[str, Any]:
    """Sample frames from a video/image, detect faces/people/subject, union + 4% pad, and cache."""
    p = Path(media_path)
    if not p.is_file():
        return {"boxes": [], "max_face_ratio": 0.0, "frame_count": 0}
    mtime = p.stat().st_mtime_ns
    cache_key = (str(p.resolve()), mtime)
    if cache_key in _ANALYSIS_CACHE:
        return _ANALYSIS_CACHE[cache_key]

    all_boxes: list[Box] = []
    sampled = 0
    if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
        img = cv2.imread(str(p))
        if img is not None:
            all_boxes.extend(detect_boxes_in_frame(img))
            sampled = 1
    else:
        cap = cv2.VideoCapture(str(p))
        if cap.isOpened():
            fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            step = max(1, int(round(fps / max(0.5, fps_sample))))
            if total > 0 and (total / step) > max_frames:
                step = max(1, total // max_frames)
            idx = 0
            while sampled < max_frames:
                ok, frame = cap.read()
                if not ok:
                    break
                if idx % step == 0:
                    all_boxes.extend(detect_boxes_in_frame(frame))
                    sampled += 1
                idx += 1
            cap.release()

    padded = _union_and_pad(all_boxes, pad=0.04)
    max_face = max((b.area for b in all_boxes if b.kind == "face"), default=0.0)
    res = {"boxes": padded, "raw_boxes": all_boxes, "max_face_ratio": round(max_face, 4), "frame_count": sampled}
    _ANALYSIS_CACHE[cache_key] = res
    return res


def platform_safe_margins(aspect: str = "9:16") -> dict[str, float]:
    """Safe margin fractions (top, bottom, left, right) per aspect ratio."""
    if aspect == "9:16":
        return {"top": 0.10, "bottom": 0.18, "left": 0.04, "right": 0.12}
    if aspect == "1:1":
        return {"top": 0.06, "bottom": 0.10, "left": 0.04, "right": 0.05}
    return {"top": 0.06, "bottom": 0.10, "left": 0.04, "right": 0.05}


def _overlap_area(a: Box, b: Box) -> float:
    ix1 = max(a.x, b.x)
    iy1 = max(a.y, b.y)
    ix2 = min(a.x2, b.x2)
    iy2 = min(a.y2, b.y2)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    return (ix2 - ix1) * (iy2 - iy1)


def _score_candidate(cand: Box, boxes: list[Box]) -> tuple[float, bool]:
    weights = {"face": 1000.0, "person": 100.0, "subject": 20.0, "text": 20.0}
    total = 0.0
    hits_face = False
    for b in boxes:
        ov = _overlap_area(cand, b)
        if ov > 0:
            if b.kind == "face":
                hits_face = True
            total += ov * weights.get(b.kind, 10.0)
    return total, hits_face


def place_overlay(
    element: str,
    boxes: list[Box],
    *,
    aspect: str = "9:16",
) -> dict[str, Any]:
    """Choose optimal non-overlapping overlay placement band for subtitle, title, chip, or logo."""
    m = platform_safe_margins(aspect)
    usable_w = max(0.2, 1.0 - m["left"] - m["right"])
    usable_h = max(0.2, 1.0 - m["top"] - m["bottom"])

    # Candidate rectangles inside platform safe area
    candidates: dict[str, Box] = {
        "lower": Box(m["left"], 1.0 - m["bottom"] - 0.14, usable_w, 0.14, "cand"),
        "upper": Box(m["left"], m["top"], usable_w, 0.14, "cand"),
        "left_side": Box(m["left"], m["top"] + usable_h * 0.28, usable_w * 0.44, 0.20, "cand"),
        "right_side": Box(1.0 - m["right"] - usable_w * 0.44, m["top"] + usable_h * 0.28, usable_w * 0.44, 0.20, "cand"),
        "top_left": Box(m["left"], m["top"], 0.22, 0.08, "cand"),
        "top_right": Box(1.0 - m["right"] - 0.22, m["top"], 0.22, 0.08, "cand"),
    }

    if element == "subtitle":
        order = ["lower", "left_side", "right_side", "upper"]
    elif element == "title":
        order = ["upper", "left_side", "right_side"]
    elif element == "logo":
        order = ["top_left", "top_right"]
    else:  # chip
        order = ["lower", "upper", "left_side", "right_side"]

    best_name = order[0]
    best_score = float("inf")
    best_hits_face = False

    for name in order:
        cand = candidates[name]
        score, hits_face = _score_candidate(cand, boxes)
        # Enforce zero face overlap first; among face-free options, pick lowest score (preserving priority on ties)
        rank_key = (1 if hits_face else 0, score)
        best_key = (1 if best_hits_face else 0, best_score)
        if rank_key < best_key:
            best_name = name
            best_score = score
            best_hits_face = hits_face

    font_pct = 0.032 if aspect == "9:16" else 0.030
    max_lines = 2
    max_chars_per_line = 32 if aspect == "9:16" else 44
    reframe_pan: str | None = None
    reject_clip = False

    if best_hits_face:
        # Step 1 & 2: shrink font to min 2.6% and reduce to 1 line
        font_pct = 0.026
        max_lines = 1
        # Step 3: reframe suggestion
        faces = [b for b in boxes if b.kind == "face"]
        avg_y = sum(f.y + f.h / 2 for f in faces) / len(faces) if faces else 0.5
        reframe_pan = "pan_up" if avg_y > 0.5 else "pan_down"
        # Step 4: if single-line shrunk box STILL overlaps a face, mark clip for rejection
        shrunk = Box(candidates[best_name].x, candidates[best_name].y, candidates[best_name].w, 0.07, "cand")
        _, still_face = _score_candidate(shrunk, boxes)
        if still_face:
            reject_clip = True

    return {
        "element": element,
        "position": best_name,
        "box": candidates[best_name],
        "score": round(best_score, 4),
        "face_overlap": best_hits_face,
        "font_height_pct": font_pct,
        "max_lines": max_lines,
        "max_chars_per_line": max_chars_per_line,
        "reframe_pan": reframe_pan,
        "reject_clip": reject_clip,
    }



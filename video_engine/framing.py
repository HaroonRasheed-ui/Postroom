"""How a clip is framed in the output, shared by the renderer and the overlay layout.

* "cover": the clip fills the frame. The crop window follows the main subject (the biggest face, else the
           biggest person, found by the bundled detectors), so a landscape stock clip in a 9:16 or 1:1 video keeps
           the person in frame instead of showing an empty centre or a thin letterboxed strip.
* "fit":   the whole clip is shown in the middle, the sides filled with a blurred, zoomed copy of the same clip.
           Only for a clip much TALLER than the frame (a portrait phone clip in a landscape or square video), where
           any crop would cut heads and feet.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

FIT_RATIO = 2.0  # "fit" only when the clip is at least this much taller than the frame (portrait clip, landscape video)


def fit_mode(sw: int, sh: int, W: int, H: int) -> str:
    if not (sw and sh and W and H):
        return "cover"
    src, dst = sw / sh, W / H
    return "fit" if dst / src >= FIT_RATIO else "cover"


_CENTER_CACHE: dict[str, tuple[float, float]] = {}
DEFAULT_CENTER = (0.5, 0.45)  # a touch above the middle: heads sit in the upper half of most shots


def subject_center(path: Any) -> tuple[float, float]:
    """Where the main subject of a clip or still is, in its own 0..1 coordinates (cached).

    The biggest face wins (centred a little below the face so the shoulders stay in), else the biggest person
    (centred on the upper body), else the biggest information-carrying object; nothing found: slightly above
    the middle. Looks at three moments of a video so a subject that walks in still counts."""
    key = str(path)
    if key in _CENTER_CACHE:
        return _CENTER_CACHE[key]
    center = DEFAULT_CENTER
    try:
        import cv2

        from video_engine import detectors

        frames = []
        p = Path(key)
        if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
            img = cv2.imread(key)
            frames = [img] if img is not None else []
        else:
            cap = cv2.VideoCapture(key)
            n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            for f in (0.2, 0.5, 0.8) if n > 3 else (0.0,):
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(n * f))
                ok, img = cap.read()
                if ok and img is not None:
                    frames.append(img)
            cap.release()
        best: tuple[float, float, float] | None = None  # (score, cx, cy)
        for img in frames:
            h, w = img.shape[:2]
            if w > 960:
                img = cv2.resize(img, (960, max(2, int(h * 960 / w))), interpolation=cv2.INTER_AREA)
            for x0, y0, x1, y1 in detectors.faces(img):
                area = (x1 - x0) * (y1 - y0)
                cand = (3.0 + area, (x0 + x1) / 2, min(1.0, y0 + (y1 - y0) * 1.1))
                best = cand if best is None or cand[0] > best[0] else best
            for x0, y0, x1, y1, cls, conf in detectors.objects(img):
                area = (x1 - x0) * (y1 - y0) * conf
                score = (1.0 + area) if cls == 0 else area * 0.5
                cy = y0 + (y1 - y0) * (0.3 if cls == 0 else 0.5)
                cand = (score, (x0 + x1) / 2, cy)
                best = cand if best is None or cand[0] > best[0] else best
        if best is not None:
            center = (max(0.0, min(1.0, best[1])), max(0.0, min(1.0, best[2])))
    except Exception:  # noqa: BLE001 - no OpenCV/detectors or unreadable clip: plain centre crop
        center = DEFAULT_CENTER
    _CENTER_CACHE[key] = center
    return center


def crop_window(sw: int, sh: int, W: int, H: int, center: tuple[float, float] | None = None
                ) -> tuple[float, float, float, float]:
    """Visible part of the clip in "cover" framing, in the clip's 0..1 coordinates: (x0, y0, width, height)."""
    k = max(W / sw, H / sh)
    cw, ch = min(1.0, W / k / sw), min(1.0, H / k / sh)
    cx, cy = center or (0.5, 0.5)
    ox = max(0.0, min(1.0 - cw, cx - cw / 2))
    oy = max(0.0, min(1.0 - ch, cy - ch / 2))
    return ox, oy, cw, ch


def ffmpeg_cover_filter(out_w: int, out_h: int, sw: int, sh: int, center: tuple[float, float] | None) -> str:
    """scale + crop (no fps/colour) that fills out_w x out_h, the crop window placed by :func:`crop_window`."""
    ox, oy, cw, ch = crop_window(sw, sh, out_w, out_h, center) if (sw and sh) else (0.0, 0.0, 1.0, 1.0)
    fx = ox / (1 - cw) if cw < 0.999 else 0.5
    fy = oy / (1 - ch) if ch < 0.999 else 0.5
    return (f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase:flags=bicubic,"
            f"crop={out_w}:{out_h}:(in_w-{out_w})*{fx:.4f}:(in_h-{out_h})*{fy:.4f}")


def map_box(box: tuple[float, float, float, float], sw: int, sh: int, W: int, H: int,
            center: tuple[float, float] | None = None) -> tuple[float, float, float, float] | None:
    """A box in the clip's own 0..1 coordinates -> 0..1 coordinates of the output frame (None if cropped away)."""
    x0, y0, x1, y1 = box
    if fit_mode(sw, sh, W, H) == "fit":
        k = min(W / sw, H / sh)
        fw, fh = sw * k / W, sh * k / H
        ox, oy = (1 - fw) / 2, (1 - fh) / 2
        return ox + x0 * fw, oy + y0 * fh, ox + x1 * fw, oy + y1 * fh
    ox, oy, cw, ch = crop_window(sw, sh, W, H, center)
    nx0, ny0 = (x0 - ox) / cw, (y0 - oy) / ch
    nx1, ny1 = (x1 - ox) / cw, (y1 - oy) / ch
    if nx1 <= 0 or ny1 <= 0 or nx0 >= 1 or ny0 >= 1:
        return None
    return max(0.0, nx0), max(0.0, ny0), min(1.0, nx1), min(1.0, ny1)


def ffmpeg_fit_filter(sw: int, sh: int, fps: int) -> str:
    """Filter graph (input -> rgb frames of sw x sh) for "fit": blurred cover copy behind the whole clip."""
    return (f"split[a][b];[a]scale={sw // 4}:{sh // 4}:force_original_aspect_ratio=increase,crop={sw // 4}:{sh // 4},"
            f"boxblur=10:2,scale={sw}:{sh},eq=brightness=-0.06:saturation=0.9[bg];"
            f"[b]scale={sw}:{sh}:force_original_aspect_ratio=decrease:flags=bicubic[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={fps},eq=saturation=1.2:contrast=1.07:brightness=0.012:gamma=0.98,"
            "unsharp=5:5:0.45:3:3:0.0")


__all__ = ["FIT_RATIO", "crop_window", "ffmpeg_cover_filter", "ffmpeg_fit_filter", "fit_mode", "map_box", "subject_center"]

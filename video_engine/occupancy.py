"""Where is the picture empty? A per-scene "occupancy map" for placing titles and chips.

The map is built from the frames the viewer will actually see: the same seconds of the clip the scene plays,
framed the same way (centre crop, or the whole clip over a blurred copy). For each sampled frame it scores:

* detail: local edge energy (text, screens, charts, faces and objects are full of edges; walls, sky, desks,
  floors and blurred backgrounds are calm);
* attention: spectral-residual saliency (what the eye is drawn to, even when it is smooth);
* people: faces (frontal and side-on), upper bodies and whole people, filled in as fully occupied.

The worst moment wins (max over frames), so an overlay never lands where something passes by during the
scene. Values are 0 (empty) .. 1 (occupied) on a small grid (``GRID_W`` columns).
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

GRID_W = 96  # columns of the occupancy grid (rows follow the frame's shape)
SAMPLE_W = 384  # analysis frame width
_CACHE: dict[tuple, np.ndarray] = {}
PERSON_COST = 0.62  # a body (faces are 1.0)
OBJECT_COST = 0.5  # a laptop, screen, document...


def _frames(path: Path, start: float, seconds: float, W: int, H: int, n: int) -> list[np.ndarray]:
    """``n`` BGR frames of what the scene shows, at SAMPLE_W wide, framed like the renderer frames it."""
    import cv2

    from video_engine.framing import (
        crop_window,
        ffmpeg_cover_filter,
        fit_mode,
        subject_center,
    )

    sw = SAMPLE_W
    sh = max(2, int(round(SAMPLE_W * H / W / 2)) * 2)
    out: list[np.ndarray] = []
    if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
        img = cv2.imread(str(path))
        if img is None:
            return []
        ih, iw = img.shape[:2]
        ox, oy, cw, ch = crop_window(iw, ih, W, H, subject_center(path))
        img = img[int(oy * ih):int((oy + ch) * ih), int(ox * iw):int((ox + cw) * iw)]
        return [cv2.resize(img, (sw, sh), interpolation=cv2.INTER_AREA)]
    try:
        from video.composer import check_ffmpeg_available
        from video_engine.renderers.realistic import clip_size

        ff, _ = check_ffmpeg_available()
        cw, ch = clip_size(path)
        if fit_mode(cw, ch, W, H) == "fit":
            vf = (f"split[a][b];[a]scale={sw}:{sh}:force_original_aspect_ratio=increase,crop={sw}:{sh},boxblur=10:2[bg];"
                  f"[b]scale={sw}:{sh}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2")
        else:
            vf = ffmpeg_cover_filter(sw, sh, cw, ch, subject_center(path))
        for i in range(n):
            t = start + max(0.2, seconds) * (i + 0.5) / n
            r = subprocess.run([ff, "-v", "error", "-ss", f"{t:.2f}", "-i", str(path), "-frames:v", "1", "-vf", vf,
                                "-f", "rawvideo", "-pix_fmt", "bgr24", "-"], capture_output=True, timeout=40, check=False)
            if len(r.stdout) == sw * sh * 3:
                out.append(np.frombuffer(r.stdout, dtype=np.uint8).reshape(sh, sw, 3).copy())
    except Exception as exc:  # noqa: BLE001 - no frames: the caller falls back to calm defaults
        logger.debug("occupancy frames failed for %s: %s", path, exc)
    return out


def _saliency(gray: np.ndarray) -> np.ndarray:
    """Spectral residual saliency (Hou & Zhang), 0..1, same size as ``gray``."""
    import cv2

    small = cv2.resize(gray, (64, max(8, int(64 * gray.shape[0] / gray.shape[1]))), interpolation=cv2.INTER_AREA)
    f = np.fft.fft2(small.astype(np.float32))
    log_amp = np.log(np.abs(f) + 1e-6)
    phase = np.angle(f)
    resid = log_amp - cv2.blur(log_amp, (3, 3))
    sal = np.abs(np.fft.ifft2(np.exp(resid + 1j * phase))) ** 2
    sal = cv2.GaussianBlur(sal.astype(np.float32), (0, 0), 2.5)
    sal = sal / (sal.max() + 1e-6)
    return cv2.resize(sal, (gray.shape[1], gray.shape[0]), interpolation=cv2.INTER_LINEAR)


def _people_mask(bgr: np.ndarray) -> np.ndarray:
    """1.0 where people are (whole person, from the head down), 0.85 on screens, laptops, documents and other
    things the shot is about. Uses the modern YuNet / NanoDet models; Haar/HOG only when those are missing."""
    import cv2

    from video_engine import detectors

    h, w = bgr.shape[:2]
    mask = np.zeros((h, w), np.float32)

    def fill(x0: float, y0: float, x1: float, y1: float, v: float) -> None:
        ys, ye = max(0, int(y0 * h)), min(h, int(y1 * h) + 1)
        xs, xe = max(0, int(x0 * w)), min(w, int(x1 * w) + 1)
        if ye > ys and xe > xs:
            mask[ys:ye, xs:xe] = np.maximum(mask[ys:ye, xs:xe], v)

    if detectors.available():
        # Graded, so a shot full of people still has better and worse places: faces are never covered,
        # bodies are avoided, objects a little less.
        for (x0, y0, x1, y1, cid, _conf) in detectors.objects(bgr):
            pad = 0.015
            fill(x0 - pad, y0 - pad, x1 + pad, y1 + pad, PERSON_COST if cid == detectors.PERSON else OBJECT_COST)
        for (x0, y0, x1, y1) in detectors.faces(bgr):
            bw = x1 - x0
            fill(x0 - 0.5 * bw, y0 - 0.45 * bw, x1 + 0.5 * bw, min(1.0, y1 + 0.6 * bw), 1.0)  # the whole head
        return mask

    from video.safe_zones import detect_boxes_in_frame, detectors_available

    boxes: list[tuple[float, float, float, float, str]] = []
    try:
        for b in detect_boxes_in_frame(bgr):
            if b.kind in ("face", "person"):
                boxes.append((b.x, b.y, b.x2, b.y2, b.kind))
    except Exception:  # noqa: BLE001
        pass
    if detectors_available():
        try:
            casc = cv2.CascadeClassifier(str(Path(cv2.data.haarcascades) / "haarcascade_upperbody.xml"))
            gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            for (x, y, bw, bh) in casc.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(40, 40)):
                boxes.append((x / w, y / h, (x + bw) / w, (y + bh) / h, "upper"))
        except Exception:  # noqa: BLE001
            pass
    for (x0, y0, x1, y1, kind) in boxes:
        bw = x1 - x0
        if kind == "face":
            fill(x0 - 0.6 * bw, y0 - 0.35 * bw, x1 + 0.6 * bw, min(1.0, y1 + 2.5 * bw), 1.0)
        else:
            fill(x0 - 0.1 * bw, y0 - 0.05, x1 + 0.1 * bw, y1, 1.0)
    return mask


def occupancy_map(path: str | Path, *, start: float, seconds: float, W: int, H: int, n: int = 5) -> np.ndarray | None:
    """0..1 grid (rows x GRID_W) of how occupied each part of the frame is during the scene; None if unknown."""
    import cv2

    p = Path(path)
    if not p.is_file():
        return None
    key = (str(p), p.stat().st_mtime_ns, round(start, 2), round(seconds, 2), W, H, n)
    if key in _CACHE:
        return _CACHE[key]
    frames = _frames(p, start, seconds, W, H, n)
    if not frames:
        return None
    acc = None
    for bgr in frames:
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        mag = cv2.magnitude(gx, gy)
        # Fine detail (text, UI, faces) counts; soft gradients and blur do not.
        detail = np.clip(cv2.GaussianBlur(mag, (0, 0), 3.0) / 150.0, 0.0, 1.0)
        sal = _saliency(gray)
        people = _people_mask(bgr)
        texture = 0.55 * detail + 0.3 * sal  # at most 0.85: busy texture alone never ties with a face
        # People with busy detail (a patterned shirt, a gesturing hand) rank above calm bodies in the background.
        occ = np.clip(np.maximum(people, texture) + 0.25 * people * detail, 0.0, 1.0)
        acc = occ if acc is None else np.maximum(acc, occ)
    gh = max(4, int(round(GRID_W * H / W)))
    grid = cv2.resize(acc, (GRID_W, gh), interpolation=cv2.INTER_AREA)
    _CACHE[key] = grid
    return grid


def rect_cost(grid: np.ndarray, r: tuple[float, float, float, float]) -> float:
    """How occupied a normalised rect is: mostly its busiest part (so a face in one corner of the rect counts),
    partly its average."""
    gh, gw = grid.shape
    x0, y0 = int(r[0] * gw), int(r[1] * gh)
    x1, y1 = max(x0 + 1, int(np.ceil(r[2] * gw))), max(y0 + 1, int(np.ceil(r[3] * gh)))
    sub = grid[max(0, y0):min(gh, y1), max(0, x0):min(gw, x1)]
    if sub.size == 0:
        return 1.0
    return float(0.65 * np.percentile(sub, 90) + 0.35 * sub.mean())


def combine(maps: list[Any]) -> np.ndarray | None:
    ms = [m for m in maps if m is not None]
    if not ms:
        return None
    out = ms[0]
    for m in ms[1:]:
        if m.shape == out.shape:
            out = np.maximum(out, m)
    return out


__all__ = ["GRID_W", "combine", "occupancy_map", "rect_cost"]

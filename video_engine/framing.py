"""How a clip is framed in the output, shared by the renderer and the overlay layout.

* "cover": the clip fills the frame (centre crop). Used when the clip's shape is close to the frame's.
* "fit":   the whole clip is shown in the middle, the sides filled with a blurred, zoomed copy of the same clip
           (a portrait phone clip in a landscape video, or the other way round), instead of a crop so tight that
           faces are cut off.
"""
from __future__ import annotations

FIT_RATIO = 1.4  # fit when one shape is this much wider/taller than the other


def fit_mode(sw: int, sh: int, W: int, H: int) -> str:
    if not (sw and sh and W and H):
        return "cover"
    src, dst = sw / sh, W / H
    return "fit" if max(src / dst, dst / src) >= FIT_RATIO else "cover"


def map_box(box: tuple[float, float, float, float], sw: int, sh: int, W: int, H: int) -> tuple[float, float, float, float] | None:
    """A box in the clip's own 0..1 coordinates -> 0..1 coordinates of the output frame (None if cropped away)."""
    x0, y0, x1, y1 = box
    if fit_mode(sw, sh, W, H) == "fit":
        k = min(W / sw, H / sh)
        fw, fh = sw * k / W, sh * k / H
        ox, oy = (1 - fw) / 2, (1 - fh) / 2
        return ox + x0 * fw, oy + y0 * fh, ox + x1 * fw, oy + y1 * fh
    k = max(W / sw, H / sh)
    cw, ch = W / k / sw, H / k / sh  # visible part of the clip
    ox, oy = (1 - cw) / 2, (1 - ch) / 2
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
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={fps},eq=saturation=1.05:contrast=1.03")


__all__ = ["FIT_RATIO", "ffmpeg_fit_filter", "fit_mode", "map_box"]

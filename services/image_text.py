"""Text on image with one fixed template: headline, a second line and a price over the original picture.

Changing the words never makes a new picture (no AI call, no image allowance): the original picture is kept as
the base and the text is drawn again on top. Text stays inside a safe area, Arabic is shaped and drawn right to
left, and no logo is added here (the picture already carries exactly one).
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from video_engine.motion_graphics import shape_text as _reshape_bidi


@lru_cache(maxsize=1)
def _has_raqm() -> bool:
    try:
        from PIL import features

        return bool(features.check("raqm"))
    except Exception:  # noqa: BLE001
        return False


def shape_text(text: str) -> str:
    """With libraqm Pillow shapes Arabic itself (pre-shaping would reverse it twice); without it, reshape here."""
    return text if _has_raqm() else _reshape_bidi(text)

POSITIONS = ("top", "middle", "bottom")
SIZES = {"small": 0.8, "medium": 1.0, "large": 1.2}
SAFE = 0.06  # 6 % margin on every side

_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\tahomabd.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
)


@lru_cache(maxsize=1)
def _font_path() -> str | None:
    for p in _FONT_CANDIDATES:
        if Path(p).is_file():
            return p
    return None


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _font_path()
    if path:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def _is_arabic(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" or "\u0750" <= ch <= "\u077f" for ch in text)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: Any, max_w: int, max_lines: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if draw.textlength(shape_text(cand), font=font) <= max_w or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(".,") + "…"
    return [shape_text(ln) for ln in lines]


def clean_overlay(data: dict[str, Any]) -> dict[str, Any]:
    pos = str(data.get("position") or "bottom").lower()
    size = str(data.get("size") or "medium").lower()
    return {
        "headline": " ".join(str(data.get("headline") or "").split())[:90],
        "second_line": " ".join(str(data.get("second_line") or "").split())[:120],
        "price": " ".join(str(data.get("price") or "").split())[:40],
        "position": pos if pos in POSITIONS else "bottom",
        "size": size if size in SIZES else "medium",
    }


def render(base_bytes: bytes, overlay: dict[str, Any]) -> tuple[bytes, list[str]]:
    """Draw the template over the picture. Returns (png bytes, warnings)."""
    ov = clean_overlay(overlay)
    img = Image.open(io.BytesIO(base_bytes)).convert("RGBA")
    W, H = img.size
    warnings: list[str] = []
    if not (ov["headline"] or ov["second_line"] or ov["price"]):
        out = io.BytesIO()
        img.convert("RGB").save(out, "PNG")
        return out.getvalue(), warnings
    scale = SIZES[ov["size"]]
    margin_x, margin_y = int(W * SAFE), int(H * SAFE)
    max_w = W - 2 * margin_x
    probe = ImageDraw.Draw(img)
    head_font = _font(max(18, int(H * 0.062 * scale)))
    sub_font = _font(max(14, int(H * 0.036 * scale)))
    price_font = _font(max(16, int(H * 0.05 * scale)))
    head_lines = _wrap(probe, ov["headline"], head_font, max_w, 2) if ov["headline"] else []
    sub_lines = _wrap(probe, ov["second_line"], sub_font, max_w, 2) if ov["second_line"] else []
    if ov["headline"] and len(ov["headline"].split()) > 12:
        warnings.append("The headline is long; it was cut to two lines.")
    gap = int(H * 0.012)
    line_h = lambda f: int(f.size * 1.25) if hasattr(f, "size") else 16
    price_pad = int(price_font.size * 0.45) if hasattr(price_font, "size") else 8
    block_h = sum(line_h(head_font) for _ in head_lines) + sum(line_h(sub_font) for _ in sub_lines)
    if ov["price"]:
        block_h += line_h(price_font) + price_pad * 2 + gap
    block_h += gap * max(0, (len(head_lines) > 0) + (len(sub_lines) > 0) - 1)
    pad = int(H * 0.035)
    if ov["position"] == "top":
        y0 = margin_y
    elif ov["position"] == "middle":
        y0 = (H - block_h) // 2
    else:
        y0 = H - margin_y - block_h
    # Legibility: a soft dark band behind the text block, inside the safe area.
    band = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(band)
    bd.rounded_rectangle([margin_x - pad, y0 - pad, W - margin_x + pad, y0 + block_h + pad],
                         radius=int(H * 0.025), fill=(8, 14, 30, 150))
    band = band.filter(ImageFilter.GaussianBlur(2))
    img = Image.alpha_composite(img, band)
    draw = ImageDraw.Draw(img)
    rtl = _is_arabic(" ".join([ov["headline"], ov["second_line"]]))

    def _x(text_w: float) -> int:
        return int(W - margin_x - text_w) if rtl else margin_x

    y = y0
    for ln in head_lines:
        tw = draw.textlength(ln, font=head_font)
        draw.text((_x(tw), y), ln, font=head_font, fill=(255, 255, 255, 255))
        y += line_h(head_font)
    if head_lines and sub_lines:
        y += gap
    for ln in sub_lines:
        tw = draw.textlength(ln, font=sub_font)
        draw.text((_x(tw), y), ln, font=sub_font, fill=(226, 232, 240, 255))
        y += line_h(sub_font)
    if ov["price"]:
        y += gap
        label = shape_text(ov["price"])
        tw = draw.textlength(label, font=price_font)
        x = _x(tw + price_pad * 2)
        draw.rounded_rectangle([x, y, x + tw + price_pad * 2, y + line_h(price_font) + price_pad],
                               radius=int(price_pad), fill=(250, 204, 21, 255))
        draw.text((x + price_pad, y + price_pad // 2), label, font=price_font, fill=(15, 23, 42, 255))
    out = io.BytesIO()
    img.convert("RGB").save(out, "PNG")
    return out.getvalue(), warnings

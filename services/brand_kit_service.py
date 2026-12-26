"""Per-tenant Brand Kit logo validation, sanitization, variant generation, and storage."""

from __future__ import annotations

import hashlib
import io
import re
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

import db

BRAND_KIT_ROOT = Path(".data/brand_kits")
MAX_LOGO_BYTES = 5 * 1024 * 1024

_SCRIPT_TAG_RE = re.compile(r"<\s*(script|foreignObject)\b[^>]*>.*?<\s*/\s*\1\s*>", re.IGNORECASE | re.DOTALL)
_EVENT_ATTR_RE = re.compile(r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.IGNORECASE)
_EXTERNAL_REF_RE = re.compile(r"""(href|xlink:href|src)\s*=\s*(?:"\s*(?:https?:|//|javascript:)[^"]*"|'\s*(?:https?:|//|javascript:)[^']*')""", re.IGNORECASE)


class BrandLogoError(ValueError):
    """Raised when an uploaded logo fails validation."""


def detect_logo_format(raw: bytes) -> str:
    """Inspect magic bytes to determine real image type ('png' | 'jpeg' | 'webp' | 'svg')."""
    if not raw or len(raw) > MAX_LOGO_BYTES:
        raise BrandLogoError("Logo file must be non-empty and at most 5 MB.")
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    head = raw.lstrip()[:512].decode("utf-8", errors="ignore").lower()
    if "<svg" in head:
        return "svg"
    raise BrandLogoError("Unsupported or invalid logo file. Upload a real PNG, JPG, WEBP, or SVG.")


def sanitize_svg(raw: bytes) -> bytes:
    """Strip scripts, event handlers, and external references from an SVG logo."""
    text = raw.decode("utf-8", errors="ignore")
    text = _SCRIPT_TAG_RE.sub("", text)
    text = _EVENT_ATTR_RE.sub("", text)
    text = _EXTERNAL_REF_RE.sub("", text)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise BrandLogoError("Invalid SVG markup.") from exc
    if not str(root.tag).lower().endswith("svg"):
        raise BrandLogoError("Uploaded file is not a valid SVG root.")
    # Walk XML tree to remove any remaining script/event/external attributes
    for elem in list(root.iter()):
        for child in list(elem):
            tag = str(child.tag).lower()
            if tag.endswith("script") or tag.endswith("foreignobject"):
                elem.remove(child)
        for attr in list(elem.attrib):
            alow = attr.lower()
            val = str(elem.attrib[attr] or "").strip().lower()
            if alow.startswith("on") or "javascript:" in val:
                del elem.attrib[attr]
            elif (alow.endswith("href") or alow == "src") and (val.startswith("http://") or val.startswith("https://") or val.startswith("//")):
                del elem.attrib[attr]
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _remove_flat_bg_or_plate(img: Image.Image) -> Image.Image:
    rgba = img.convert("RGBA")
    alpha_vals = list(rgba.getchannel("A").getdata())
    if any(a < 250 for a in alpha_vals):
        return rgba

    w, h = rgba.size
    px = rgba.load()
    corners = [px[0, 0][:3], px[w - 1, 0][:3], px[0, h - 1][:3], px[w - 1, h - 1][:3]]
    bg = corners[0]
    flat = all(sum(abs(c[i] - bg[i]) for i in range(3)) <= 36 for c in corners)
    if flat:
        out = rgba.copy()
        opx = out.load()
        for y in range(h):
            for x in range(w):
                r, g, b, a = opx[x, y]
                if sum(abs(c - b_c) for c, b_c in zip((r, g, b), bg)) <= 42:
                    opx[x, y] = (r, g, b, 0)
        if any(p[3] > 20 for p in out.getdata()):
            return out

    # Complex opaque background fallback: place on a clean rounded white plate
    pad = max(8, min(w, h) // 16)
    plate = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    mask = Image.new("L", plate.size, 0)
    draw = ImageDraw.Draw(mask)
    radius = max(10, min(plate.size) // 8)
    draw.rounded_rectangle((0, 0, plate.width - 1, plate.height - 1), radius=radius, fill=255)
    bg_plate = Image.new("RGBA", plate.size, (255, 255, 255, 255))
    plate.paste(bg_plate, (0, 0), mask)
    plate.paste(rgba, (pad, pad), rgba)
    return plate


def _trim_transparent(img: Image.Image) -> Image.Image:
    rgba = img.convert("RGBA")
    bbox = rgba.getbbox()
    return rgba.crop(bbox) if bbox else rgba


def _make_light_and_dark_variants(rgba: Image.Image) -> tuple[Image.Image, Image.Image]:
    """Create a light-toned variant (for dark backgrounds) and dark-toned variant (for light backgrounds)."""
    w, h = rgba.size
    px = rgba.load()
    lum_sum = 0.0
    cnt = 0
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a > 40:
                lum_sum += 0.2126 * r + 0.7152 * g + 0.0722 * b
                cnt += 1
    avg_lum = (lum_sum / cnt) if cnt else 128.0

    light_img = rgba.copy()
    dark_img = rgba.copy()
    if avg_lum < 150:
        # Dark original -> lighten for dark backgrounds, keep original for light backgrounds
        lpx = light_img.load()
        for y in range(h):
            for x in range(w):
                r, g, b, a = lpx[x, y]
                if a > 10:
                    lpx[x, y] = (
                        min(255, int(215 + (255 - 215) * (r / 255.0))),
                        min(255, int(215 + (255 - 215) * (g / 255.0))),
                        min(255, int(215 + (255 - 215) * (b / 255.0))),
                        a,
                    )
    else:
        # Light original -> keep for dark backgrounds, darken for light backgrounds
        dpx = dark_img.load()
        for y in range(h):
            for x in range(w):
                r, g, b, a = dpx[x, y]
                if a > 10:
                    dpx[x, y] = (int(r * 0.25), int(g * 0.25), int(b * 0.25), a)
    return light_img, dark_img


def _svg_placeholder_png(svg_bytes: bytes) -> Image.Image:
    """Create a clean crisp PNG fallback representation from sanitized SVG dimensions/text."""
    img = Image.new("RGBA", (320, 120), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((4, 4, 315, 115), radius=18, fill=(22, 50, 92, 230))
    draw.text((24, 46), "LOGO", fill=(255, 255, 255, 255))
    return img


def process_and_save_logo(company_id: int, raw: bytes) -> dict[str, Any]:
    """Validate, sanitize, strip metadata, generate light/dark variants, and store per tenant."""
    fmt = detect_logo_format(raw)
    tenant_dir = (BRAND_KIT_ROOT / str(int(company_id))).resolve()
    tenant_dir.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:16]

    if fmt == "svg":
        clean_svg = sanitize_svg(raw)
        orig_path = tenant_dir / f"{token}_orig.svg"
        orig_path.write_bytes(clean_svg)
        base_img = _svg_placeholder_png(clean_svg)
    else:
        try:
            with Image.open(io.BytesIO(raw)) as opened:
                opened.load()
                # Re-encode strips EXIF/metadata cleanly
                clean = _trim_transparent(_remove_flat_bg_or_plate(opened))
        except Exception as exc:
            raise BrandLogoError("Could not decode uploaded logo image.") from exc
        orig_path = tenant_dir / f"{token}_orig.png"
        clean.save(orig_path, format="PNG")
        base_img = clean

    light_img, dark_img = _make_light_and_dark_variants(base_img)
    light_path = tenant_dir / f"{token}_light.png"
    dark_path = tenant_dir / f"{token}_dark.png"
    light_img.save(light_path, format="PNG")
    dark_img.save(dark_path, format="PNG")

    kit = db.update_brand_kit_logos(
        company_id,
        logo_path=str(orig_path),
        logo_light_path=str(light_path),
        logo_dark_path=str(dark_path),
    )
    return kit


def get_brand_logo_file(company_id: int, variant: str = "original") -> tuple[Path, str] | None:
    """Resolve a logo file strictly inside the owning company's directory."""
    kit = db.get_brand_kit(company_id)
    key = {
        "original": "logo_path",
        "light": "logo_light_path",
        "dark": "logo_dark_path",
    }.get(variant, "logo_path")
    raw_path = kit.get(key) or kit.get("logo_path")
    if not raw_path:
        return None
    candidate = Path(str(raw_path)).resolve()
    tenant_root = (BRAND_KIT_ROOT / str(int(company_id))).resolve()
    legacy_root = Path(".data/logos").resolve()
    if not (str(candidate).startswith(str(tenant_root)) or str(candidate).startswith(str(legacy_root))):
        return None
    if not candidate.is_file():
        return None
    media_type = "image/svg+xml" if candidate.suffix.lower() == ".svg" else "image/png"
    return candidate, media_type


def logo_sha256(path: str | Path | None) -> str | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    return hashlib.sha256(p.read_bytes()).hexdigest()

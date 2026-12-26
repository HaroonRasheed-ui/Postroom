import React, { useEffect, useState } from "react";
import { useAuth } from "../context/AuthContext";

/**
 * Universal logo presentation.
 *
 * The uploaded artwork is never recoloured, inverted, filtered, cropped or stretched
 * (object-contain inside a fixed-height box). Instead the logo sits on a neutral
 * plate chosen so the artwork stays readable:
 *
 * - Transparent logos (PNG/WEBP/SVG): every visible pixel is scored for contrast
 *   against a light plate and a dark plate; the plate that keeps more of the logo
 *   at >= 3:1 contrast wins. If both plates work about equally (multicoloured logos),
 *   the plate matching the active theme is used.
 * - Opaque logos (JPG with a white or coloured background): the plate matches the
 *   image's own edge colour, so the image reads as one clean tile.
 * - If the image cannot be analysed (e.g. cross-origin), a light plate is used,
 *   which is what most logos are designed for.
 * - If the image fails to load, the Postroom wordmark is shown instead of a broken icon.
 */

const LIGHT_PLATE_LUM = 0.955; // #fffaf0
const DARK_PLATE_LUM = 0.0058; // #1a100a
const analysisCache = new Map(); // logoUrl -> { kind, light, dark, edgeLum }

function channel(v) {
  const c = v / 255;
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

function relLum(r, g, b) {
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

function contrast(a, b) {
  const hi = Math.max(a, b);
  const lo = Math.min(a, b);
  return (hi + 0.05) / (lo + 0.05);
}

export function analyseLogo(img) {
  const nw = img.naturalWidth || 64;
  const nh = img.naturalHeight || 64;
  const scale = Math.min(1, 64 / Math.max(nw, nh));
  const w = Math.max(1, Math.round(nw * scale));
  const h = Math.max(1, Math.round(nh * scale));
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return null;
  ctx.drawImage(img, 0, 0, w, h);
  const { data } = ctx.getImageData(0, 0, w, h); // throws if cross-origin tainted

  let visible = 0;
  let transparent = 0;
  let lightScore = 0;
  let darkScore = 0;
  let edgeLum = 0;
  let edgeCount = 0;

  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      const a = data[i + 3];
      if (a < 16) {
        transparent++;
        continue;
      }
      const lum = relLum(data[i], data[i + 1], data[i + 2]);
      const weight = a / 255;
      visible += weight;
      if (contrast(lum, LIGHT_PLATE_LUM) >= 3) lightScore += weight;
      if (contrast(lum, DARK_PLATE_LUM) >= 3) darkScore += weight;
      if (x === 0 || y === 0 || x === w - 1 || y === h - 1) {
        edgeLum += lum;
        edgeCount++;
      }
    }
  }

  const total = w * h;
  if (!visible) return { kind: "empty" };
  const opaque = transparent / total < 0.02 && edgeCount > 0;
  return {
    kind: opaque ? "opaque" : "transparent",
    light: lightScore / visible,
    dark: darkScore / visible,
    edgeLum: edgeCount ? edgeLum / edgeCount : 1,
  };
}

export function pickPlate(analysis, themeMode) {
  const themePlate = themeMode === "dark" ? "dark" : "light";
  if (!analysis || analysis.kind === "empty" || analysis.kind === "unknown") return "light";
  if (analysis.kind === "opaque") {
    // The image brings its own background; frame it with a plate of the same tone.
    return analysis.edgeLum > 0.4 ? "light" : "dark";
  }
  const diff = analysis.light - analysis.dark;
  if (Math.abs(diff) < 0.12) return themePlate;
  return diff > 0 ? "light" : "dark";
}

function Wordmark({ collapsed }) {
  if (collapsed) {
    return (
      <span className="gold-fill grid h-9 w-9 place-items-center rounded-xl border text-sm font-extrabold">P</span>
    );
  }
  return (
    <span className="relative z-[1] inline-flex items-center gap-2.5 self-start bg-transparent">
      <span className="gold-fill grid h-8 w-8 place-items-center rounded-xl border text-sm font-extrabold">P</span>
      <span className="font-display text-[1.2rem] font-extrabold tracking-tight text-side-ink">
        Post<span className="bg-[linear-gradient(90deg,#a5b4fc,#f0abfc)] bg-clip-text text-transparent">room</span>
      </span>
    </span>
  );
}

export default function LogoBadge({ logoUrl = null, alt = "Postroom", collapsed = false, size = "sidebar" }) {
  const { themeMode } = useAuth();
  const [analysis, setAnalysis] = useState(() => (logoUrl ? analysisCache.get(logoUrl) : undefined));
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setAnalysis(logoUrl ? analysisCache.get(logoUrl) : undefined);
    setFailed(false);
  }, [logoUrl]);

  if (!logoUrl || failed) return <Wordmark collapsed={collapsed} />;

  function handleLoad(e) {
    if (analysisCache.has(logoUrl)) {
      setAnalysis(analysisCache.get(logoUrl));
      return;
    }
    let result = null;
    try {
      result = analyseLogo(e.currentTarget);
    } catch {
      result = null; // unreadable pixels: fall back to the light plate
    }
    const stored = result || { kind: "unknown" };
    analysisCache.set(logoUrl, stored);
    setAnalysis(stored);
  }

  const ready = analysis !== undefined;
  const plate = ready ? pickPlate(analysis, themeMode) : themeMode === "dark" ? "dark" : "light";

  const boxClasses =
    size === "auth"
      ? "px-3.5 py-2 max-w-[215px]"
      : collapsed
        ? "p-1.5"
        : "px-3 py-2 w-full max-w-[188px]";
  const imgClasses =
    size === "auth" ? "h-11 w-auto max-w-[190px]" : collapsed ? "h-8 w-8" : "h-10 w-full";

  return (
    <span
      className={`logo-plate logo-plate-${plate} relative z-[1] ${boxClasses}`}
      data-logo-plate={plate}
      data-logo-kind={analysis?.kind || "pending"}
    >
      <img
        src={logoUrl}
        alt={alt}
        onLoad={handleLoad}
        onError={() => setFailed(true)}
        draggable={false}
        className={`${imgClasses} block object-contain select-none transition-opacity duration-200 ${
          ready ? "opacity-100" : "opacity-0"
        }`}
      />
    </span>
  );
}

"""Post-render Quality Assurance pass for rendered videos and social captions."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from services.brand_kit_service import logo_sha256
from video.safe_zones import Box, _overlap_area
from video.social.caption_writer import contains_forbidden_metadata


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9\u0600-\u06FF]+", (text or "").lower())


def compute_wer(reference: str, hypothesis: str) -> float:
    """Standard Levenshtein Word Error Rate."""
    ref = _words(reference)
    hyp = _words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    dp = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev = dp[0]
        dp[0] = i
        for j, h in enumerate(hyp, 1):
            cur = dp[j]
            if r == h:
                dp[j] = prev
            else:
                dp[j] = 1 + min(prev, dp[j], dp[j - 1])
            prev = cur
    return round(dp[-1] / len(ref), 4)


def run_video_qa(
    *,
    target_duration: float,
    actual_duration: float,
    expected_scenes: int,
    rendered_scenes: int,
    mode: str = "creative",
    expected_voiceover: str = "",
    actual_voiceover_or_transcript: str = "",
    overlay_placements: list[dict[str, Any]] | None = None,
    face_boxes_by_scene: dict[int, list[Box]] | None = None,
    brand_kit_logo_path: str | Path | None = None,
    used_logo_path: str | Path | None = None,
    caption: str = "",
    company_brand: str = "",
    other_tenant_brands: list[str] | None = None,
    duration_tolerance: float = 1.0,
) -> dict[str, Any]:
    """Run all automated post-render QA checks and return checklist + flagged scenes."""
    checks: list[dict[str, Any]] = []
    flagged_scenes: set[int] = set()

    # 1. Duration within the tolerance (0.5 s against an approved storyboard, 1 s otherwise)
    dur_diff = abs(float(actual_duration or 0) - float(target_duration or 0))
    dur_ok = True if target_duration <= 0 else dur_diff <= duration_tolerance
    checks.append(
        {
            "id": "duration",
            "label": f"Duration matches target (±{duration_tolerance:g}s)",
            "passed": dur_ok,
            "severity": "error" if not dur_ok else "ok",
            "detail": f"Measured {actual_duration:.2f}s in the file vs {target_duration:.1f}s chosen.",
            "scene_index": None,
        }
    )

    # 2. Scene count matches plan
    # A scene can be made of two clips, so more cuts than scenes is fine; fewer means a scene is missing.
    scenes_ok = int(rendered_scenes) >= int(expected_scenes)
    checks.append(
        {
            "id": "scene_count",
            "label": "All planned scenes rendered",
            "passed": scenes_ok,
            "severity": "error" if not scenes_ok else "ok",
            "detail": f"{rendered_scenes} scenes found in the file, {expected_scenes} planned.",
            "scene_index": None,
        }
    )

    # 3. Voiceover WER in Strict mode (warn above 10%)
    if mode == "strict" and expected_voiceover.strip():
        wer = compute_wer(expected_voiceover, actual_voiceover_or_transcript)
        vo_ok = wer <= 0.10
        checks.append(
            {
                "id": "voiceover_wer",
                "label": "Voiceover matches script (Strict mode)",
                "passed": vo_ok,
                "severity": "warning" if not vo_ok else "ok",
                "detail": f"Word error rate: {wer:.1%} (threshold 10%).",
                "scene_index": None,
            }
        )

    # 4. No overlay box intersects a face box
    face_hits: list[int] = []
    for item in overlay_placements or []:
        s_idx = int(item.get("scene_index") or 0)
        box = item.get("box")
        if box is None:
            continue
        faces = (face_boxes_by_scene or {}).get(s_idx, [])
        if any(_overlap_area(box, f) > 0 for f in faces if f.kind == "face"):
            face_hits.append(s_idx)
            flagged_scenes.add(s_idx)
    overlay_ok = len(face_hits) == 0
    checks.append(
        {
            "id": "overlay_faces",
            "label": "No text/logo covers faces",
            "passed": overlay_ok,
            "severity": "error" if not overlay_ok else "ok",
            "detail": "All overlays clear of faces." if overlay_ok else f"Face overlap in scene(s): {sorted(set(face_hits))}.",
            "scene_index": face_hits[0] if face_hits else None,
        }
    )

    # 5. Tenant logo hash matches company Brand Kit
    expected_hash = logo_sha256(brand_kit_logo_path)
    actual_hash = logo_sha256(used_logo_path)
    if expected_hash or actual_hash:
        logo_ok = bool(expected_hash and actual_hash and expected_hash == actual_hash)
    else:
        logo_ok = True
    checks.append(
        {
            "id": "brand_logo_hash",
            "label": "Video uses your company logo",
            "passed": logo_ok,
            "severity": "error" if not logo_ok else "ok",
            "detail": "Logo asset hash verified." if logo_ok else "Rendered logo does not match your Brand Kit logo.",
            "scene_index": None,
        }
    )

    # 6. Caption safety (no metadata, no other tenant brand)
    bad_meta = contains_forbidden_metadata(caption)
    leaked_brand = None
    for ob in other_tenant_brands or []:
        if ob and ob.strip().lower() != (company_brand or "").strip().lower():
            if re.search(rf"\b{re.escape(ob.strip())}\b", caption or "", re.IGNORECASE):
                leaked_brand = ob.strip()
                break
    cap_ok = not bad_meta and not leaked_brand
    checks.append(
        {
            "id": "caption_clean",
            "label": "Caption free of script metadata and foreign brands",
            "passed": cap_ok,
            "severity": "error" if not cap_ok else "ok",
            "detail": (
                "Caption passed."
                if cap_ok
                else ("Caption contains raw script metadata." if bad_meta else f"Caption mentions foreign brand '{leaked_brand}'.")
            ),
            "scene_index": None,
        }
    )

    passed = all(c["passed"] or c["severity"] != "error" for c in checks)
    return {
        "passed": passed,
        "checks": checks,
        "flagged_scenes": sorted(flagged_scenes),
    }

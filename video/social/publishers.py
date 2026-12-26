"""Platform-specific social video publishers implementing verified API workflows."""

from __future__ import annotations

import logging
import os
import time
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

from video.social.base import (
    SocialAuthError,
    SocialPublishRequest,
    SocialPublishResult,
    SocialPublishingError,
)

logger = logging.getLogger("postroom.video.social")


def _graph() -> str:
    from video.social.oauth import graph_version  # one Graph API version for login and publishing

    return graph_version()


def _raise_for_http(resp: httpx.Response, platform: str) -> None:
    if 200 <= resp.status_code < 300:
        return
    snippet = resp.text[:350]
    try:
        err_obj = (resp.json() or {}).get("error") or {}
    except ValueError:
        err_obj = {}
    if isinstance(err_obj, dict) and err_obj.get("code") == 190:
        msg = str(err_obj.get("message") or snippet)[:300]
        raise SocialAuthError(f"{platform} authorization failed (error 190): {msg}")
    if resp.status_code == 402 or any(
        tok in snippet.lower() for tok in ("credits exhausted", "creditsdepleted", "usage cap", "insufficient_credits")
    ):
        if "x " in platform.lower() or "twitter" in platform.lower() or resp.status_code == 402:
            raise SocialPublishingError(
                "X API credits exhausted, top up in console.x.com",
                retryable=False,
                code="credits_exhausted",
            )
    if resp.status_code in (401, 403):
        raise SocialAuthError(f"{platform} authorization failed ({resp.status_code}): {snippet}")
    if resp.status_code == 429:
        reset_hdr = resp.headers.get("x-rate-limit-reset")
        retry_msg = ""
        if reset_hdr:
            try:
                from datetime import datetime, timezone

                dt = datetime.fromtimestamp(int(reset_hdr), tz=timezone.utc)
                retry_msg = f" Try again at {dt.strftime('%H:%M:%S UTC')}."
            except (TypeError, ValueError, OSError):
                retry_msg = ""
        raise SocialPublishingError(
            f"{platform} rate limit exceeded (429).{retry_msg}",
            retryable=True,
            code="rate_limit",
        )
    if resp.status_code >= 500:
        raise SocialPublishingError(
            f"{platform} server error ({resp.status_code}): {snippet}",
            retryable=True,
            code="server_error",
        )
    raise SocialPublishingError(
        f"{platform} rejected request ({resp.status_code}): {snippet}",
        retryable=False,
        code="api_error",
    )


LINKEDIN_PROCESSING_POLLS = 40
LINKEDIN_PROCESSING_POLL_SECONDS = 3


class LinkedInVideoPublisher:
    """Publishes MP4 videos to LinkedIn personal profiles or organization pages via /rest/videos."""

    def __init__(self, platform: str = "linkedin_personal", sleep_fn: Any = time.sleep) -> None:
        self.platform = platform
        self._sleep = sleep_fn

    def _headers(self, token: str, *, json_body: bool = True) -> dict[str, str]:
        from linkedin import _version  # one source for the LinkedIn-Version header (image + video posts)

        version = _version()
        h = {
            "Authorization": f"Bearer {token}",
            "LinkedIn-Version": version,
            "X-Restli-Protocol-Version": "2.0.0",
        }
        if json_body:
            h["Content-Type"] = "application/json"
        return h

    def publish_video(self, req: SocialPublishRequest) -> SocialPublishResult:
        account = str(req.account_id or "").strip()
        if account.startswith("urn:li:"):
            owner = account  # already a full URN (some OAuth flows store it that way)
        elif self.platform == "linkedin_organization":
            owner = f"urn:li:organization:{account}"
        else:
            owner = f"urn:li:person:{account}"
        video_bytes = req.video_path.read_bytes()
        size = len(video_bytes)

        with httpx.Client(timeout=90.0) as client:
            init_resp = client.post(
                "https://api.linkedin.com/rest/videos?action=initializeUpload",
                headers=self._headers(req.access_token),
                json={
                    "initializeUploadRequest": {
                        "owner": owner,
                        "fileSizeBytes": size,
                        "uploadCaptions": False,
                        "uploadThumbnail": False,
                    }
                },
            )
            _raise_for_http(init_resp, "LinkedIn")
            val = (init_resp.json() or {}).get("value") or {}
            video_urn = val.get("video")
            upload_token = val.get("uploadToken", "")
            instructions = val.get("uploadInstructions") or []
            if not video_urn or not instructions:
                raise SocialPublishingError("LinkedIn did not return video upload instructions.")

            etags: list[str] = []
            for part in instructions:
                start = int(part.get("firstByte", 0))
                end = int(part.get("lastByte", size - 1))
                chunk = video_bytes[start : end + 1]
                put_resp = client.put(
                    part["uploadUrl"],
                    content=chunk,
                    headers={
                        "Authorization": f"Bearer {req.access_token}",
                        "Content-Type": "application/octet-stream",
                    },
                )
                _raise_for_http(put_resp, "LinkedIn chunk upload")
                etag = put_resp.headers.get("etag") or put_resp.headers.get("ETag") or ""
                if etag:
                    etags.append(etag.strip('"'))

            fin_resp = client.post(
                "https://api.linkedin.com/rest/videos?action=finalizeUpload",
                headers=self._headers(req.access_token),
                json={
                    "finalizeUploadRequest": {
                        "video": video_urn,
                        "uploadToken": upload_token,
                        "uploadedPartIds": etags,
                    }
                },
            )
            _raise_for_http(fin_resp, "LinkedIn finalizeUpload")

            encoded_urn = urllib.parse.quote(str(video_urn), safe="")
            # LinkedIn transcodes server-side; a 30-60 s clip usually needs 20-90 s to become AVAILABLE.
            for _ in range(LINKEDIN_PROCESSING_POLLS):
                st_resp = client.get(
                    f"https://api.linkedin.com/rest/videos/{encoded_urn}",
                    headers=self._headers(req.access_token, json_body=False),
                )
                _raise_for_http(st_resp, "LinkedIn video status")
                st_data = st_resp.json() or {}
                status = str(st_data.get("status") or "").upper()
                if status == "AVAILABLE":
                    break
                if status in ("PROCESSING_FAILED", "FAILED"):
                    raise SocialPublishingError("LinkedIn video processing failed.")
                self._sleep(LINKEDIN_PROCESSING_POLL_SECONDS)
            else:
                raise SocialPublishingError("LinkedIn video processing timed out.", retryable=True)

            post_resp = client.post(
                "https://api.linkedin.com/rest/posts",
                headers=self._headers(req.access_token),
                json={
                    "author": owner,
                    "commentary": req.caption[:3000],
                    "visibility": "PUBLIC",
                    "distribution": {
                        "feedDistribution": "MAIN_FEED",
                        "targetEntities": [],
                        "thirdPartyDistributionChannels": [],
                    },
                    "content": {
                        "media": {
                            "id": video_urn,
                            "title": (req.title or "Video post")[:200],
                        }
                    },
                    "lifecycleState": "PUBLISHED",
                    "isReshareDisabledByAuthor": False,
                },
            )
            _raise_for_http(post_resp, "LinkedIn post")
            post_id = post_resp.headers.get("x-restli-id") or post_resp.headers.get("X-Restli-Id") or str(video_urn)
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=post_id,
                platform_post_url=f"https://www.linkedin.com/feed/update/{post_id}/" if post_id.startswith("urn:") else "",
            )


class FacebookPageVideoPublisher:
    """Publishes Reels/videos to a Facebook Page via the Graph API (version: META_GRAPH_API_VERSION)."""

    platform = "facebook_page"

    def publish_video(self, req: SocialPublishRequest) -> SocialPublishResult:
        video_bytes = req.video_path.read_bytes()
        with httpx.Client(timeout=120.0) as client:
            start_resp = client.post(
                f"https://graph.facebook.com/{_graph()}/{req.account_id}/video_reels",
                data={"upload_phase": "start", "access_token": req.access_token},
            )
            _raise_for_http(start_resp, "Facebook Page")
            start_data = start_resp.json() or {}
            video_id = start_data.get("video_id")
            upload_url = start_data.get("upload_url") or f"https://rupload.facebook.com/video-upload/{_graph()}/{video_id}"
            if not video_id:
                raise SocialPublishingError("Facebook Page did not return a video_id.")

            up_resp = client.post(
                upload_url,
                content=video_bytes,
                headers={
                    "Authorization": f"OAuth {req.access_token}",
                    "offset": "0",
                    "file_size": str(len(video_bytes)),
                    "Content-Type": "application/octet-stream",
                },
            )
            _raise_for_http(up_resp, "Facebook upload")

            fin_resp = client.post(
                f"https://graph.facebook.com/{_graph()}/{req.account_id}/video_reels",
                data={
                    "upload_phase": "finish",
                    "video_id": str(video_id),
                    "video_state": "PUBLISHED",
                    "description": req.caption[:2200],
                    "access_token": req.access_token,
                },
            )
            _raise_for_http(fin_resp, "Facebook publish")
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=str(video_id),
                platform_post_url=f"https://www.facebook.com/reel/{video_id}",
            )

    def publish_text(self, account_id: str, access_token: str, message: str) -> SocialPublishResult:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                f"https://graph.facebook.com/{_graph()}/{account_id}/feed",
                data={"message": (message or "")[:63206], "access_token": access_token},
            )
            _raise_for_http(resp, "Facebook Page")
            post_id = str((resp.json() or {}).get("id") or "")
            if not post_id:
                raise SocialPublishingError("Facebook Page did not return a post id.")
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=post_id,
                platform_post_url=f"https://www.facebook.com/{post_id}",
            )

    def publish_image(
        self,
        account_id: str,
        access_token: str,
        *,
        image_url: str | None = None,
        image_bytes: bytes | None = None,
        caption: str = "",
    ) -> SocialPublishResult:
        if not image_url and not image_bytes:
            raise SocialPublishingError("Facebook Page image post requires image_url or image_bytes.")
        with httpx.Client(timeout=60.0) as client:
            if image_bytes:
                resp = client.post(
                    f"https://graph.facebook.com/{_graph()}/{account_id}/photos",
                    data={"caption": (caption or "")[:63206], "access_token": access_token},
                    files={"source": ("post.jpg", image_bytes, "image/jpeg")},
                )
            else:
                resp = client.post(
                    f"https://graph.facebook.com/{_graph()}/{account_id}/photos",
                    data={"url": image_url, "caption": (caption or "")[:63206], "access_token": access_token},
                )
            _raise_for_http(resp, "Facebook Page")
            data = resp.json() or {}
            post_id = str(data.get("post_id") or data.get("id") or "")
            if not post_id:
                raise SocialPublishingError("Facebook Page did not return a photo post id.")
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=post_id,
                platform_post_url=f"https://www.facebook.com/{post_id}",
            )


class InstagramReelsPublisher:
    """Publishes Instagram images and Reels via Graph API (requires publicly accessible HTTPS media URL)."""

    platform = "instagram_reels"
    REEL_STATUS_POLLS = 60
    REEL_STATUS_POLL_SECONDS = 5

    def __init__(self, sleep_fn: Any = time.sleep) -> None:
        self._sleep = sleep_fn

    @staticmethod
    def preflight_check_media_url(url: str, client: httpx.Client | None = None) -> dict[str, Any]:
        """Verify that ``url`` is publicly reachable (200/206) and not an HTML warning/interstitial page."""
        if not url or not url.startswith("https://"):
            raise SocialPublishingError("Instagram requires an https:// public media URL.")
        owns_client = client is None
        c = client or httpx.Client(timeout=15.0, follow_redirects=True)
        try:
            resp = c.head(url, headers={"ngrok-skip-browser-warning": "true"})
            if resp.status_code in (403, 405):
                resp = c.get(url, headers={"Range": "bytes=0-0", "ngrok-skip-browser-warning": "true"})
            if resp.status_code not in (200, 206):
                raise SocialPublishingError(f"Public media URL pre-flight failed with HTTP {resp.status_code}.")
            ctype = (resp.headers.get("content-type") or "").lower()
            if "text/html" in ctype:
                raise SocialPublishingError("Public media URL returned HTML instead of media bytes (check ngrok/proxy).")
            return {"ok": True, "status_code": resp.status_code, "content_type": ctype}
        except SocialPublishingError:
            raise
        except Exception as exc:
            raise SocialPublishingError(f"Public media URL is not reachable: {exc}") from exc
        finally:
            if owns_client:
                c.close()

    @staticmethod
    def prepare_instagram_image(image_bytes: bytes, *, max_bytes: int = 8 * 1024 * 1024) -> bytes:
        """Convert PNG/RGBA/WebP to RGB JPEG and validate Instagram aspect ratio (4:5 to 1.91:1) and size."""
        import io
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            w, h = img.size
            if w <= 0 or h <= 0:
                raise SocialPublishingError("Invalid image dimensions.")
            ratio = w / h
            if ratio < 0.8 or ratio > 1.91:
                raise SocialPublishingError(
                    f"Instagram image aspect ratio {ratio:.2f} is outside supported range (0.80 to 1.91)."
                )
            rgb = img.convert("RGB")
            out = io.BytesIO()
            rgb.save(out, format="JPEG", quality=92, optimize=True)
            data = out.getvalue()
            if len(data) > max_bytes:
                raise SocialPublishingError("Converted Instagram JPEG exceeds 8 MB limit.")
            return data

    def publish_image(
        self,
        account_id: str,
        access_token: str,
        *,
        image_url: str,
        caption: str = "",
    ) -> SocialPublishResult:
        if not image_url or not image_url.startswith("https://"):
            raise SocialPublishingError(
                "Instagram API requires a publicly accessible HTTPS image_url."
            )
        with httpx.Client(timeout=60.0) as client:
            c_resp = client.post(
                f"https://graph.facebook.com/{_graph()}/{account_id}/media",
                data={
                    "image_url": image_url,
                    "caption": (caption or "")[:2200],
                    "access_token": access_token,
                },
            )
            _raise_for_http(c_resp, "Instagram container")
            container_id = (c_resp.json() or {}).get("id")
            if not container_id:
                raise SocialPublishingError("Instagram did not return a container id.")

            pub_resp = client.post(
                f"https://graph.facebook.com/{_graph()}/{account_id}/media_publish",
                data={"creation_id": str(container_id), "access_token": access_token},
            )
            _raise_for_http(pub_resp, "Instagram publish")
            media_id = str((pub_resp.json() or {}).get("id") or container_id)
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=media_id,
            )

    def publish_video(self, req: SocialPublishRequest) -> SocialPublishResult:
        if not req.public_video_url or not req.public_video_url.startswith("https://"):
            raise SocialPublishingError(
                "Instagram Reels API requires a publicly accessible HTTPS video_url."
            )
        with httpx.Client(timeout=60.0) as client:
            c_resp = client.post(
                f"https://graph.facebook.com/{_graph()}/{req.account_id}/media",
                data={
                    "media_type": "REELS",
                    "video_url": req.public_video_url,
                    "caption": req.caption[:2200],
                    "share_to_feed": "true",
                    "access_token": req.access_token,
                },
            )
            _raise_for_http(c_resp, "Instagram container")
            container_id = (c_resp.json() or {}).get("id")
            if not container_id:
                raise SocialPublishingError("Instagram did not return a container id.")

            for _ in range(self.REEL_STATUS_POLLS):
                st_resp = client.get(
                    f"https://graph.facebook.com/{_graph()}/{container_id}",
                    params={"fields": "status_code", "access_token": req.access_token},
                )
                _raise_for_http(st_resp, "Instagram status")
                code = str((st_resp.json() or {}).get("status_code") or "").upper()
                if code == "FINISHED":
                    break
                if code == "ERROR":
                    raise SocialPublishingError("Instagram video container processing failed.")
                self._sleep(self.REEL_STATUS_POLL_SECONDS)
            else:
                raise SocialPublishingError("Instagram container processing timed out.", retryable=True)

            pub_resp = client.post(
                f"https://graph.facebook.com/{_graph()}/{req.account_id}/media_publish",
                data={"creation_id": str(container_id), "access_token": req.access_token},
            )
            _raise_for_http(pub_resp, "Instagram publish")
            media_id = str((pub_resp.json() or {}).get("id") or container_id)
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=media_id,
            )


_TIKTOK_ERROR_MAP: dict[str, tuple[str, bool]] = {
    "unaudited_client_can_only_post_to_private_accounts": (
        "Set the TikTok account to Private and try again.",
        False,
    ),
    "scope_not_authorized": (
        "Reconnect TikTok and allow posting permission.",
        False,
    ),
    "access_token_invalid": (
        "TikTok session expired. Reconnect your TikTok account.",
        False,
    ),
    "rate_limit_exceeded": (
        "TikTok rate limit exceeded. Try again later.",
        True,
    ),
    "url_ownership_unverified": (
        "TikTok URL ownership unverified (unexpected with FILE_UPLOAD).",
        False,
    ),
    "spam_risk_too_many_posts": (
        "TikTok temporarily blocked posting because this account has too many recent posts.",
        False,
    ),
    "reached_active_user_cap": (
        "TikTok daily active user cap reached for this unaudited app. Try again tomorrow.",
        False,
    ),
}


def _map_tiktok_error(code: str, message: str = "") -> SocialPublishingError:
    norm = (code or "").strip().lower()
    if norm in ("scope_not_authorized", "access_token_invalid"):
        mapped, _ = _TIKTOK_ERROR_MAP[norm]
        return SocialAuthError(mapped)
    if norm in _TIKTOK_ERROR_MAP:
        mapped, retryable = _TIKTOK_ERROR_MAP[norm]
        return SocialPublishingError(mapped, retryable=retryable, code=norm)
    detail = (message or code or "TikTok request failed.").strip()
    return SocialPublishingError(detail, retryable=False, code=norm or "tiktok_error")


def _check_tiktok_json(resp: httpx.Response, context: str) -> dict[str, Any]:
    if resp.status_code == 401:
        raise SocialAuthError("TikTok session expired. Reconnect your TikTok account.")
    if resp.status_code == 429:
        raise SocialPublishingError("TikTok rate limit exceeded. Try again later.", retryable=True, code="rate_limit_exceeded")
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or "").strip()
            msg = str(err.get("message") or "").strip()
            if code and code.lower() != "ok":
                raise _map_tiktok_error(code, msg)
    _raise_for_http(resp, context)
    return body if isinstance(body, dict) else {}


def query_tiktok_creator_info(access_token: str, client: httpx.Client | None = None) -> dict[str, Any]:
    """Call TikTok creator_info/query and return normalized creator capabilities."""
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
    }
    if client is not None:
        resp = client.post(
            "https://open.tiktokapis.com/v2/post/publish/creator_info/query/",
            headers=headers,
            json={},
        )
    else:
        with httpx.Client(timeout=30.0) as owned:
            resp = owned.post(
                "https://open.tiktokapis.com/v2/post/publish/creator_info/query/",
                headers=headers,
                json={},
            )
    body = _check_tiktok_json(resp, "TikTok creator_info")
    data = body.get("data") or {}
    return {
        "creator_nickname": str(data.get("creator_nickname") or ""),
        "creator_username": str(data.get("creator_username") or ""),
        "creator_avatar_url": str(data.get("creator_avatar_url") or ""),
        "privacy_level_options": list(data.get("privacy_level_options") or ["SELF_ONLY"]),
        "comment_disabled": bool(data.get("comment_disabled")),
        "duet_disabled": bool(data.get("duet_disabled")),
        "stitch_disabled": bool(data.get("stitch_disabled")),
        "max_video_post_duration_sec": int(data.get("max_video_post_duration_sec") or 600),
    }


def compute_tiktok_chunks(video_size: int) -> tuple[int, int, list[tuple[int, int]]]:
    """Compute TikTok FILE_UPLOAD chunk_size, total_chunk_count, and inclusive byte ranges."""
    if video_size <= 0:
        raise SocialPublishingError("Video file is empty.", code="invalid_video")
    limit_single = 64 * 1024 * 1024
    if video_size < limit_single:
        return video_size, 1, [(0, video_size - 1)]
    chunk_size = 32 * 1024 * 1024
    total_chunks = video_size // chunk_size
    ranges: list[tuple[int, int]] = []
    for idx in range(total_chunks):
        start = idx * chunk_size
        end = (video_size - 1) if idx == total_chunks - 1 else ((idx + 1) * chunk_size - 1)
        ranges.append((start, end))
    return chunk_size, total_chunks, ranges


def validate_tiktok_video(
    video_path: Path,
    caption: str,
    *,
    max_duration_sec: int = 600,
    probe: Any = None,
) -> None:
    """Validate TikTok caption length, file size (<4 GB), MP4 container, codecs, and duration."""
    if len(caption or "") > 2200:
        raise SocialPublishingError("TikTok caption must be 2,200 characters or fewer.", code="caption_too_long")
    if not video_path.exists():
        raise SocialPublishingError("Video file not found.", code="video_missing")
    size = video_path.stat().st_size
    if size <= 0:
        raise SocialPublishingError("Video file is empty.", code="invalid_video")
    if size >= 4 * 1024 * 1024 * 1024:
        raise SocialPublishingError("Video exceeds TikTok's 4 GB file size limit.", code="video_too_large")
    if video_path.suffix.lower() not in (".mp4", ".mov"):
        raise SocialPublishingError("TikTok requires an MP4 video file.", code="invalid_format")
    if probe is not None:
        v_codec = str(getattr(probe, "video_codec", "") or "").lower()
        a_codec = str(getattr(probe, "audio_codec", "") or "").lower()
        dur = float(getattr(probe, "duration_seconds", 0.0) or 0.0)
        if v_codec and v_codec not in ("h264", "avc1"):
            raise SocialPublishingError(f"TikTok requires H.264 video (got {v_codec}).", code="invalid_codec")
        if a_codec and a_codec != "aac":
            raise SocialPublishingError(f"TikTok requires AAC audio (got {a_codec}).", code="invalid_codec")
        if max_duration_sec > 0 and dur > float(max_duration_sec):
            raise SocialPublishingError(
                f"Video duration ({dur:.1f}s) exceeds TikTok creator limit ({max_duration_sec}s).",
                code="duration_exceeded",
            )


class TikTokVideoPublisher:
    """Publishes videos via TikTok Content Posting API v2 (FILE_UPLOAD)."""

    platform = "tiktok"

    def __init__(self, sleep_fn: Any = time.sleep, probe_fn: Any = None) -> None:
        self._sleep = sleep_fn
        self._probe_fn = probe_fn

    def publish_video(self, req: SocialPublishRequest) -> SocialPublishResult:
        from video.composer import probe_media_file
        from video.social import apps as social_apps

        probe = self._probe_fn(req.video_path) if self._probe_fn else probe_media_file(req.video_path)
        audited = bool(social_apps.tiktok_settings()["audited"])
        extra = dict(req.extra or {})
        headers = {
            "Authorization": f"Bearer {req.access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        }
        with httpx.Client(timeout=120.0) as client:
            creator = query_tiktok_creator_info(req.access_token, client=client)
            validate_tiktok_video(
                req.video_path,
                req.caption,
                max_duration_sec=int(creator.get("max_video_post_duration_sec") or 600),
                probe=probe,
            )
            privacy_opts = creator.get("privacy_level_options") or ["SELF_ONLY"]
            if not audited:
                privacy = "SELF_ONLY"
            else:
                requested_privacy = str(extra.get("privacy_level") or "").strip()
                if requested_privacy and requested_privacy in privacy_opts:
                    privacy = requested_privacy
                elif "PUBLIC_TO_EVERYONE" in privacy_opts:
                    privacy = "PUBLIC_TO_EVERYONE"
                else:
                    privacy = privacy_opts[0]

            disable_comment = bool(creator.get("comment_disabled")) or bool(extra.get("disable_comment", False))
            disable_duet = bool(creator.get("duet_disabled")) or bool(extra.get("disable_duet", False))
            disable_stitch = bool(creator.get("stitch_disabled")) or bool(extra.get("disable_stitch", False))

            video_bytes = req.video_path.read_bytes()
            size = len(video_bytes)
            chunk_size, total_chunks, ranges = compute_tiktok_chunks(size)

            init_resp = client.post(
                "https://open.tiktokapis.com/v2/post/publish/video/init/",
                headers=headers,
                json={
                    "post_info": {
                        "title": (req.caption or "")[:2200],
                        "privacy_level": privacy,
                        "disable_comment": disable_comment,
                        "disable_duet": disable_duet,
                        "disable_stitch": disable_stitch,
                        "video_cover_timestamp_ms": 1000,
                    },
                    "source_info": {
                        "source": "FILE_UPLOAD",
                        "video_size": size,
                        "chunk_size": chunk_size,
                        "total_chunk_count": total_chunks,
                    },
                },
            )
            init_body = _check_tiktok_json(init_resp, "TikTok init")
            data = init_body.get("data") or {}
            publish_id = data.get("publish_id")
            upload_url = data.get("upload_url")
            if not publish_id or not upload_url:
                raise SocialPublishingError("TikTok did not return publish_id and upload_url.")

            for start, end in ranges:
                chunk = video_bytes[start : end + 1]
                put_resp = client.put(
                    upload_url,
                    content=chunk,
                    headers={
                        "Content-Type": "video/mp4",
                        "Content-Length": str(len(chunk)),
                        "Content-Range": f"bytes {start}-{end}/{size}",
                    },
                )
                _raise_for_http(put_resp, "TikTok file upload")

            # Poll every 5s for the first 30s (6 sleeps), then every 10s up to 5 minutes (27 sleeps).
            poll_waits = [5] * 6 + [10] * 27
            public_post_id = ""
            for idx in range(len(poll_waits) + 1):
                st_resp = client.post(
                    "https://open.tiktokapis.com/v2/post/publish/status/fetch/",
                    headers=headers,
                    json={"publish_id": publish_id},
                )
                st_body = _check_tiktok_json(st_resp, "TikTok status")
                st_data = st_body.get("data") or {}
                st_val = str(st_data.get("status") or "").upper()
                if st_val == "PUBLISH_COMPLETE":
                    pub_ids = st_data.get("publicaly_available_post_id")
                    if isinstance(pub_ids, list) and pub_ids:
                        public_post_id = str(pub_ids[0])
                    elif pub_ids:
                        public_post_id = str(pub_ids)
                    break
                if st_val in ("FAILED", "PUBLISH_FAILED"):
                    fail_reason = str(st_data.get("fail_reason") or "").strip()
                    raise _map_tiktok_error(fail_reason, fail_reason or "TikTok publishing failed.")
                if idx < len(poll_waits):
                    self._sleep(poll_waits[idx])
            else:
                raise SocialPublishingError(
                    "Still processing on TikTok, check your profile in a few minutes.",
                    retryable=False,
                    code="unconfirmed",
                )

            warnings: tuple[str, ...] = ()
            if not audited or privacy == "SELF_ONLY":
                warnings = ("Test mode: TikTok posts are visible only to you (Only me).",)
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=public_post_id or str(publish_id),
                warnings=warnings,
            )


    def publish_photo(self, access_token: str, *, image_url: str, caption: str = "",
                      privacy_level: str = "") -> SocialPublishResult:
        """Photo post via the Content Posting API (PULL_FROM_URL). TikTok only pulls photos from a URL
        prefix verified in the TikTok developer portal (URL properties), so ``image_url`` must be one."""
        from video.social import apps as social_apps

        if not str(image_url or "").startswith("https://"):
            raise SocialPublishingError(
                "TikTok photo posts need a public HTTPS image link on a domain verified in the TikTok "
                "developer portal (URL properties). Set PUBLIC_MEDIA_BASE_URL or cloud storage.",
                code="public_url_required",
            )
        audited = bool(social_apps.tiktok_settings()["audited"])
        headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json; charset=UTF-8"}
        with httpx.Client(timeout=60.0) as client:
            creator = query_tiktok_creator_info(access_token, client=client)
            opts = creator.get("privacy_level_options") or ["SELF_ONLY"]
            if not audited:
                privacy = "SELF_ONLY"
            elif privacy_level and privacy_level in opts:
                privacy = privacy_level
            else:
                privacy = "PUBLIC_TO_EVERYONE" if "PUBLIC_TO_EVERYONE" in opts else opts[0]
            text = " ".join((caption or "").split())
            init = client.post(
                "https://open.tiktokapis.com/v2/post/publish/content/init/",
                headers=headers,
                json={
                    "post_info": {
                        "title": text[:90],
                        "description": text[:4000],
                        "privacy_level": privacy,
                        "disable_comment": bool(creator.get("comment_disabled")),
                        "auto_add_music": True,
                    },
                    "source_info": {"source": "PULL_FROM_URL", "photo_cover_index": 0, "photo_images": [image_url]},
                    "post_mode": "DIRECT_POST",
                    "media_type": "PHOTO",
                },
            )
            body = _check_tiktok_json(init, "TikTok photo init")
            publish_id = (body.get("data") or {}).get("publish_id")
            if not publish_id:
                raise SocialPublishingError("TikTok did not return a publish_id for the photo post.")
            for wait in [3] * 10 + [6] * 15:
                st = _check_tiktok_json(client.post(
                    "https://open.tiktokapis.com/v2/post/publish/status/fetch/", headers=headers,
                    json={"publish_id": publish_id}), "TikTok status")
                data = st.get("data") or {}
                val = str(data.get("status") or "").upper()
                if val == "PUBLISH_COMPLETE":
                    break
                if val in ("FAILED", "PUBLISH_FAILED"):
                    reason = str(data.get("fail_reason") or "").strip()
                    raise _map_tiktok_error(reason, reason or "TikTok photo post failed.")
                self._sleep(wait)
        warnings: tuple[str, ...] = ("Test mode: TikTok posts are visible only to you (Only me).",) if privacy == "SELF_ONLY" else ()
        return SocialPublishResult(platform=self.platform, status="PUBLISHED", platform_post_id=str(publish_id),
                                   warnings=warnings)


def _x_data(resp: httpx.Response) -> dict[str, Any]:
    """X v2 media responses wrap the payload in "data"; older responses were flat."""
    body = resp.json() or {}
    inner = body.get("data")
    return inner if isinstance(inner, dict) else body


def count_x_chars(text: str) -> int:
    """Count X post length where every http(s) URL counts as 23 characters."""
    import re

    t = text or ""
    urls = re.findall(r"https?://\S+", t)
    stripped = re.sub(r"https?://\S+", "", t)
    return len(stripped) + len(urls) * 23


def _x_status_url(tweet_id: str, username: str | None = None) -> str:
    uname = (username or "").strip().lstrip("@")
    if uname:
        return f"https://x.com/{uname}/status/{tweet_id}"
    return f"https://x.com/i/web/status/{tweet_id}"


class TwitterXVideoPublisher:
    """Publishes text, images, and videos via X API v2 chunked media upload + POST /2/tweets.

    Docs: https://docs.x.com/x-api/media/quickstart/media-upload-chunked
    """

    platform = "twitter_x"
    MAX_IMAGE_BYTES = 5 * 1024 * 1024
    MAX_VIDEO_BYTES = 512 * 1024 * 1024
    VIDEO_STATUS_POLLS = 60

    def __init__(self, sleep_fn: Any = time.sleep) -> None:
        self._sleep = sleep_fn

    def _validate_text(self, text: str) -> str:
        clean = (text or "").strip()
        if not clean:
            raise SocialPublishingError("X post text cannot be empty.")
        if count_x_chars(clean) > 280:
            raise SocialPublishingError("X post exceeds 280 characters (URLs count as 23 characters).")
        return clean

    def _upload_media(
        self,
        client: httpx.Client,
        access_token: str,
        media_bytes: bytes,
        *,
        media_type: str,
        media_category: str,
        poll_processing: bool = False,
    ) -> str:
        size = len(media_bytes)
        auth_header = {"Authorization": f"Bearer {access_token}"}
        chunk_size = 4 * 1024 * 1024
        base = "https://api.x.com/2/media/upload"

        init_resp = client.post(
            f"{base}/initialize",
            headers={**auth_header, "Content-Type": "application/json"},
            json={"media_type": media_type, "total_bytes": size, "media_category": media_category},
        )
        _raise_for_http(init_resp, "X media initialize")
        init_json = _x_data(init_resp)
        media_id = str(init_json.get("id") or init_json.get("media_id_string") or init_json.get("media_id") or "")
        if not media_id:
            raise SocialPublishingError("X media initialize did not return a media id.")

        for idx, offset in enumerate(range(0, size, chunk_size)):
            part = media_bytes[offset : offset + chunk_size]
            app_resp = client.post(
                f"{base}/{media_id}/append",
                headers=auth_header,
                data={"segment_index": str(idx)},
                files={"media": ("chunk", part, "application/octet-stream")},
            )
            _raise_for_http(app_resp, "X media append")

        fin_resp = client.post(f"{base}/{media_id}/finalize", headers=auth_header)
        _raise_for_http(fin_resp, "X media finalize")

        if poll_processing:
            proc_info = _x_data(fin_resp).get("processing_info") or {}
            state = str(proc_info.get("state") or "succeeded").lower()
            for _ in range(self.VIDEO_STATUS_POLLS):
                if state == "succeeded":
                    break
                if state == "failed":
                    raise SocialPublishingError("X video processing failed.")
                wait_s = min(5, max(1, int(proc_info.get("check_after_secs", 5))))
                self._sleep(wait_s)
                st_resp = client.get(
                    base,
                    headers=auth_header,
                    params={"command": "STATUS", "media_id": media_id},
                )
                _raise_for_http(st_resp, "X media STATUS")
                proc_info = _x_data(st_resp).get("processing_info") or {}
                state = str(proc_info.get("state") or "").lower()
            else:
                raise SocialPublishingError("X video processing timed out.", retryable=True)

        return media_id

    def _is_test_mode(self) -> bool:
        return (
            os.getenv("X_TEST_MODE", "").strip().lower() in ("1", "true", "yes")
            and os.getenv("APP_ENV", "").strip().lower() != "production"
        )

    def publish_text(self, access_token: str, text: str, *, username: str | None = None) -> SocialPublishResult:
        clean = self._validate_text(text)
        if self._is_test_mode():
            tid = f"test_{int(time.time())}"
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=tid,
                platform_post_url=_x_status_url(tid, username),
                warnings=("X_TEST_MODE=1 active: simulated local publish (not sent to live x.com).",),
            )
        auth_header = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
        with httpx.Client(timeout=30.0) as client:
            tw_resp = client.post("https://api.x.com/2/tweets", headers=auth_header, json={"text": clean})
            _raise_for_http(tw_resp, "X tweet")
            tweet_id = str(((tw_resp.json() or {}).get("data") or {}).get("id") or "")
            if not tweet_id:
                raise SocialPublishingError("X did not return a tweet id.")
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=tweet_id,
                platform_post_url=_x_status_url(tweet_id, username),
            )

    def publish_image(
        self,
        access_token: str,
        *,
        image_bytes: bytes,
        text: str = "",
        media_type: str = "image/jpeg",
        username: str | None = None,
    ) -> SocialPublishResult:
        if not image_bytes:
            raise SocialPublishingError("X image post requires image bytes.")
        if len(image_bytes) > self.MAX_IMAGE_BYTES:
            raise SocialPublishingError("X image exceeds the 5 MB limit.")
        clean = (text or "").strip()
        if clean and count_x_chars(clean) > 280:
            raise SocialPublishingError("X post exceeds 280 characters (URLs count as 23 characters).")
        if self._is_test_mode():
            tid = f"test_{int(time.time())}"
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=tid,
                platform_post_url=_x_status_url(tid, username),
                warnings=("X_TEST_MODE=1 active: simulated local publish (not sent to live x.com).",),
            )

        auth_header = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
        with httpx.Client(timeout=60.0) as client:
            media_id = self._upload_media(
                client,
                access_token,
                image_bytes,
                media_type=media_type,
                media_category="tweet_image",
                poll_processing=False,
            )
            payload: dict[str, Any] = {"media": {"media_ids": [media_id]}}
            if clean:
                payload["text"] = clean
            tw_resp = client.post("https://api.x.com/2/tweets", headers=auth_header, json=payload)
            _raise_for_http(tw_resp, "X tweet")
            tweet_id = str(((tw_resp.json() or {}).get("data") or {}).get("id") or media_id)
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=tweet_id,
                platform_post_url=_x_status_url(tweet_id, username),
            )

    def publish_video(self, req: SocialPublishRequest) -> SocialPublishResult:
        video_bytes = req.video_path.read_bytes()
        if len(video_bytes) > self.MAX_VIDEO_BYTES:
            raise SocialPublishingError("X video exceeds the 512 MB limit.")
        clean = (req.caption or "").strip()
        if clean and count_x_chars(clean) > 280:
            clean = clean[:277].rstrip() + "..."
        if self._is_test_mode():
            tid = f"test_{int(time.time())}"
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=tid,
                platform_post_url=_x_status_url(tid, req.account_name),
                warnings=("X_TEST_MODE=1 active: simulated local publish (not sent to live x.com).",),
            )
        auth_header = {"Authorization": f"Bearer {req.access_token}", "Content-Type": "application/json"}
        with httpx.Client(timeout=120.0) as client:
            media_id = self._upload_media(
                client,
                req.access_token,
                video_bytes,
                media_type="video/mp4",
                media_category="tweet_video",
                poll_processing=True,
            )
            payload: dict[str, Any] = {"media": {"media_ids": [media_id]}}
            if clean:
                payload["text"] = clean
            tw_resp = client.post("https://api.x.com/2/tweets", headers=auth_header, json=payload)
            _raise_for_http(tw_resp, "X tweet")
            tweet_id = str(((tw_resp.json() or {}).get("data") or {}).get("id") or media_id)
            return SocialPublishResult(
                platform=self.platform,
                status="PUBLISHED",
                platform_post_id=tweet_id,
                platform_post_url=_x_status_url(tweet_id, req.account_name),
            )


XPublisher = TwitterXVideoPublisher


class SnapchatManualPublisher:
    """Snapchat has no public headless organic publishing API; provides manual fallback."""

    platform = "snapchat"

    def publish_video(self, req: SocialPublishRequest) -> SocialPublishResult:
        return SocialPublishResult(
            platform=self.platform,
            status="MANUAL_REQUIRED",
            manual_instructions=(
                "Snapchat does not offer a public headless organic publishing API (Marketing API is Ads-only "
                "and Creative Kit requires interactive mobile app confirmation). Download the MP4 from Video Studio "
                "and upload it manually via Snapchat Public Profile / Web Creator Studio."
            ),
        )


def get_publisher(platform: str) -> Any:
    if platform in ("linkedin_personal", "linkedin_organization"):
        return LinkedInVideoPublisher(platform=platform)
    if platform == "facebook_page":
        return FacebookPageVideoPublisher()
    if platform == "instagram_reels":
        return InstagramReelsPublisher()
    if platform == "tiktok":
        return TikTokVideoPublisher()
    if platform == "twitter_x":
        return TwitterXVideoPublisher()
    if platform == "snapchat":
        return SnapchatManualPublisher()
    raise SocialPublishingError(f"Unsupported platform: {platform}")

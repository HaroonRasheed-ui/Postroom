"""OTP generation, HMAC-SHA256 verification, rate limiting, and Email/WhatsApp delivery.

Security guarantees:
- Codes are never stored in plaintext (HMAC-SHA256 with SESSION_SECRET).
- Rate-limited: max 3 sends per 15 minutes per (target, channel), max 5 verification attempts.
- Development OTP echo is strictly disabled when ``APP_ENV=production``.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

import db

logger = logging.getLogger("postroom.services.otp")

OTP_TTL_SECONDS = int(os.getenv("OTP_TTL_SECONDS", "300"))
OTP_SEND_WINDOW_SECONDS = int(os.getenv("OTP_SEND_WINDOW_SECONDS", "900"))
OTP_MAX_SENDS_PER_WINDOW = int(os.getenv("OTP_MAX_SENDS_PER_WINDOW", "3"))
OTP_MAX_VERIFY_ATTEMPTS = int(os.getenv("OTP_MAX_VERIFY_ATTEMPTS", "5"))


def _secret_key() -> str:
    return (os.getenv("SESSION_SECRET") or os.getenv("TOKEN_ENCRYPTION_KEY") or "dev-otp-secret-change-me").strip()


def _is_production() -> bool:
    return (os.getenv("APP_ENV") or "development").strip().lower() == "production"


def _dev_echo_allowed() -> bool:
    if _is_production():
        return False
    return (os.getenv("OTP_DEV_ECHO") or "0").strip().lower() in ("1", "true", "yes")


def _hash_code(target: str, channel: str, code: str) -> str:
    msg = f"{target.strip().lower()}|{channel.strip().lower()}|{code.strip()}".encode("utf-8")
    return hmac.new(_secret_key().encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(_secret_key(), salt="postroom-otp-verified")


def _send_email_otp(recipient: str, code: str) -> bool:
    host = (os.getenv("SMTP_HOST") or "").strip()
    if not host:
        return False
    port = int(os.getenv("SMTP_PORT", "587"))
    user = (os.getenv("SMTP_USER") or "").strip()
    password = (os.getenv("SMTP_PASS") or "").strip()
    sender = (os.getenv("SMTP_FROM") or user or "no-reply@postroom.local").strip()
    msg = EmailMessage()
    msg["Subject"] = "Postroom Verification Code (OTP)"
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(f"Your Postroom verification code is: {code}\n\nThis code expires in {OTP_TTL_SECONDS // 60} minutes.")
    with smtplib.SMTP(host, port, timeout=15) as server:
        if port in (587, 25):
            server.starttls()
        if user and password:
            server.login(user, password)
        server.send_message(msg)
    return True


def _send_whatsapp_otp(phone: str, code: str) -> bool:
    provider = (os.getenv("WHATSAPP_PROVIDER") or "disabled").strip().lower()
    if provider in ("", "disabled", "none"):
        return False
    # Pluggable WhatsApp Cloud API hook when credentials are configured
    token = (os.getenv("WHATSAPP_ACCESS_TOKEN") or "").strip()
    phone_id = (os.getenv("WHATSAPP_PHONE_NUMBER_ID") or "").strip()
    if provider == "meta_cloud" and token and phone_id:
        import httpx

        url = f"https://graph.facebook.com/v20.0/{phone_id}/messages"
        resp = httpx.post(
            url,
            headers={"Authorization": f"Bearer {token}"},
            json={
                "messaging_product": "whatsapp",
                "to": phone.lstrip("+"),
                "type": "text",
                "text": {"body": f"Your Postroom verification code is: {code}"},
            },
            timeout=15.0,
        )
        resp.raise_for_status()
        return True
    return False


def send_otp(*, target: str, channel: str, purpose: str = "signup") -> dict[str, Any]:
    clean_target = (target or "").strip().lower()
    clean_channel = (channel or "email").strip().lower()
    if clean_channel not in ("email", "whatsapp"):
        raise ValueError("OTP channel must be 'email' or 'whatsapp'.")
    if not clean_target:
        raise ValueError("OTP target is required.")

    now = datetime.now(timezone.utc)
    since_iso = (now - timedelta(seconds=OTP_SEND_WINDOW_SECONDS)).isoformat()
    recent = db.count_recent_otp_sends(clean_target, clean_channel, since_iso)
    if recent >= OTP_MAX_SENDS_PER_WINDOW:
        raise PermissionError("Too many OTP requests. Please wait 15 minutes before trying again.")

    code = f"{secrets.randbelow(1_000_000):06d}"
    expires_iso = (now + timedelta(seconds=OTP_TTL_SECONDS)).isoformat()
    db.create_otp_challenge(
        target=clean_target,
        channel=clean_channel,
        purpose=purpose,
        code_hash=_hash_code(clean_target, clean_channel, code),
        expires_at=expires_iso,
        max_attempts=OTP_MAX_VERIFY_ATTEMPTS,
    )

    delivered = False
    delivery_note = ""
    try:
        if clean_channel == "email":
            delivered = _send_email_otp(clean_target, code)
            if not delivered:
                delivery_note = "SMTP not configured"
        else:
            delivered = _send_whatsapp_otp(clean_target, code)
            if not delivered:
                delivery_note = "WhatsApp provider not configured"
    except Exception as exc:  # noqa: BLE001
        logger.warning("OTP delivery error (%s): %s", clean_channel, exc)
        delivery_note = "Delivery failed"

    out: dict[str, Any] = {
        "sent": delivered or _dev_echo_allowed(),
        "channel": clean_channel,
        "expires_in_seconds": OTP_TTL_SECONDS,
        "delivery": "provider" if delivered else ("dev_echo" if _dev_echo_allowed() else "unconfigured"),
    }
    if delivery_note and not delivered:
        out["note"] = delivery_note
    if _dev_echo_allowed():
        out["dev_code"] = code
    return out


def verify_otp(*, target: str, channel: str, code: str, purpose: str = "signup") -> str:
    clean_target = (target or "").strip().lower()
    clean_channel = (channel or "email").strip().lower()
    clean_code = (code or "").strip()
    ch = db.get_latest_otp_challenge(clean_target, clean_channel, purpose)
    if not ch:
        raise ValueError("No active OTP challenge found. Request a new code.")

    if int(ch.get("attempts") or 0) >= int(ch.get("max_attempts") or OTP_MAX_VERIFY_ATTEMPTS):
        raise PermissionError("Maximum OTP verification attempts exceeded. Request a new code.")

    try:
        exp = datetime.fromisoformat(str(ch["expires_at"]).replace("Z", "+00:00"))
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ValueError("Invalid OTP expiry.") from exc

    if datetime.now(timezone.utc) > exp:
        raise ValueError("OTP code has expired. Request a new code.")

    expected_hash = str(ch["code_hash"])
    actual_hash = _hash_code(clean_target, clean_channel, clean_code)
    if not hmac.compare_digest(expected_hash, actual_hash):
        db.increment_otp_attempts(int(ch["id"]))
        raise ValueError("Invalid OTP code.")

    db.mark_otp_verified(int(ch["id"]))
    return _serializer().dumps({"target": clean_target, "channel": clean_channel, "purpose": purpose})


def validate_verification_token(token: str, *, expected_target: str, expected_channel: str, purpose: str = "signup") -> bool:
    if not token:
        return False
    try:
        data = _serializer().loads(token, max_age=1800)
    except (BadSignature, SignatureExpired):
        return False
    return (
        isinstance(data, dict)
        and str(data.get("target") or "").lower() == (expected_target or "").strip().lower()
        and str(data.get("channel") or "").lower() == (expected_channel or "").strip().lower()
        and str(data.get("purpose") or "").lower() == purpose.lower()
    )

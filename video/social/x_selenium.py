"""Isolated Selenium-based X (Twitter) publishing module.

Architecture:
- Runs a visible Chrome or Edge browser in the interactive workstation session using an isolated
  per-company / per-user browser profile directory (never sharing cookies across companies/users
  and never storing plaintext X passwords).
- Two-phase human-in-the-loop workflow:
  1. start_or_check_auth(): launches visible browser, checks session or lets user log in + complete 2FA.
  2. prepare_post(): validates caption/media, opens composer, enters text/media, pauses for user review.
  3. confirm_and_publish(): requires explicit confirmed=True, submits, verifies X confirmation/URL,
     enforces idempotency, and persists results in SQL Server.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import db

logger = logging.getLogger("postroom.video.social.x_selenium")

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
ALLOWED_VIDEO_EXTS = {".mp4", ".mov"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_GIF_BYTES = 15 * 1024 * 1024
MAX_VIDEO_BYTES = 512 * 1024 * 1024

_STATUS_URL_RE = re.compile(r"https?://(?:x|twitter)\.com/[^/]+/status/(\d+)")


class XSeleniumError(RuntimeError):
    def __init__(self, message: str, *, code: str = "x_selenium_error", web_intent_url: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.web_intent_url = web_intent_url


def web_intent_fallback_url(caption: str) -> str:
    return f"https://x.com/intent/post?{urllib.parse.urlencode({'text': caption or ''})}"


def validate_media_attachment(media_path: str | Path | None) -> dict[str, Any] | None:
    if not media_path:
        return None
    p = Path(media_path)
    if not p.is_file():
        raise XSeleniumError(f"Media file not found: {p.name}", code="media_not_found")
    ext = p.suffix.lower()
    size = p.stat().st_size
    if size <= 0:
        raise XSeleniumError("Media file is empty.", code="media_empty")
    if ext in ALLOWED_IMAGE_EXTS:
        limit = MAX_GIF_BYTES if ext == ".gif" else MAX_IMAGE_BYTES
        if size > limit:
            raise XSeleniumError(f"Image exceeds {limit // (1024 * 1024)} MB limit for X.", code="media_too_large")
        return {"kind": "image", "path": str(p.resolve()), "size_bytes": size, "ext": ext}
    if ext in ALLOWED_VIDEO_EXTS:
        if size > MAX_VIDEO_BYTES:
            raise XSeleniumError("Video exceeds 512 MB limit for X.", code="media_too_large")
        return {"kind": "video", "path": str(p.resolve()), "size_bytes": size, "ext": ext}
    raise XSeleniumError(
        f"Unsupported media format '{ext}'. Supported: PNG, JPG, WEBP, GIF, MP4, MOV.",
        code="media_unsupported",
    )


def _session_root() -> Path:
    root = Path(os.getenv("X_SELENIUM_PROFILE_ROOT", "./data/x_sessions")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sanitize_account_key(account_key: str | None) -> str:
    raw = re.sub(r"[^a-zA-Z0-9_-]+", "_", (account_key or "").strip().lstrip("@")).strip("_")
    return raw[:48].lower()


def profile_dir_for(company_id: int, user_id: int | None = None, *, account_key: str | None = None) -> Path:
    uid = int(user_id) if user_id is not None else 0
    acct = _sanitize_account_key(account_key)
    name = f"company_{int(company_id)}_user_{uid}_{acct}" if acct else f"company_{int(company_id)}_user_{uid}"
    d = _session_root() / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def _is_profile_locked_by_os(sub: Path) -> bool:
    """Return True if an active Chrome/Edge process holds the profile lockfile on disk."""
    lf = sub / "lockfile"
    if not lf.exists():
        return False
    try:
        # On Windows Chrome holds an exclusive sharing lock on lockfile while running.
        with open(lf, "a+b"):
            pass
        return False
    except OSError:
        return True


def _profile_has_session_data(sub: Path) -> bool:
    return any(
        (sub / rel).is_file() and (sub / rel).stat().st_size > 0
        for rel in ("Default/Network/Cookies", "Default/Cookies")
    )


def _prepare_browser_profile(profile_dir: Path, browser_name: str) -> Path:
    sub = profile_dir / browser_name
    sub.mkdir(parents=True, exist_ok=True)
    if _is_profile_locked_by_os(sub):
        raise XSeleniumError(
            "Another browser process is already using this X profile. Use the open browser window or close it first.",
            code="profile_in_use",
        )
    for lock_name in ("lockfile", "SingletonLock", "SingletonSocket", "SingletonCookie"):
        lp = sub / lock_name
        if lp.exists():
            try:
                lp.unlink()
            except OSError as exc:
                raise XSeleniumError(
                    "Browser profile lock is active; cannot launch a duplicate browser on the same profile.",
                    code="profile_in_use",
                ) from exc
    return sub


def _apply_browser_options(opts: Any, profile_subdir: Path, *, headless: bool = False) -> None:
    """Configure isolated browser profile and disable native password/passkey popups."""
    opts.add_argument(f"--user-data-dir={profile_subdir}")
    opts.add_argument("--remote-debugging-port=0")
    opts.add_argument("--no-first-run")
    opts.add_argument("--no-default-browser-check")
    opts.add_argument("--disable-save-password-bubble")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option(
        "prefs",
        {
            "credentials_enable_service": False,
            "profile.password_manager_enabled": False,
            "profile.password_manager_leak_detection": False,
            "autofill.profile_enabled": False,
            "autofill.credit_card_enabled": False,
        },
    )
    if headless:
        opts.add_argument("--headless=new")
    else:
        opts.add_argument("--start-maximized")


def _launch_chrome(profile_dir: Path, *, headless: bool = False):
    from selenium import webdriver

    sub = _prepare_browser_profile(profile_dir, "chrome")
    opts = webdriver.ChromeOptions()
    _apply_browser_options(opts, sub, headless=headless)
    return webdriver.Chrome(options=opts)


def _launch_edge(profile_dir: Path, *, headless: bool = False):
    from selenium import webdriver

    sub = _prepare_browser_profile(profile_dir, "edge")
    opts = webdriver.EdgeOptions()
    _apply_browser_options(opts, sub, headless=headless)
    return webdriver.Edge(options=opts)


def _default_driver_factory(profile_dir: Path, browser: str = "chrome"):
    pref = (browser or os.getenv("X_SELENIUM_BROWSER", "chrome")).strip().lower()
    # Visible browser only: headless Chrome receives HTTP 403 from X/Cloudflare.
    headless = False
    if pref == "edge":
        try:
            return _launch_edge(profile_dir, headless=headless)
        except Exception:
            return _launch_chrome(profile_dir, headless=headless)
    try:
        return _launch_chrome(profile_dir, headless=headless)
    except Exception:
        return _launch_edge(profile_dir, headless=headless)


class XSeleniumPublisher:
    """Thread-safe, per-company/user isolated visible browser publisher for X."""

    def __init__(
        self,
        driver_factory: Callable[[Path, str], Any] | None = None,
        *,
        composer_timeout_seconds: float = 15.0,
        confirmation_timeout_seconds: float = 20.0,
    ) -> None:
        self._driver_factory = driver_factory or _default_driver_factory
        self._composer_timeout_seconds = float(composer_timeout_seconds)
        self._confirmation_timeout_seconds = float(confirmation_timeout_seconds)
        self._drivers: dict[tuple[int, int], Any] = {}
        self._locks: dict[tuple[int, int], threading.Lock] = {}
        self._meta: dict[str, dict[str, Any]] = {}
        self._global_lock = threading.Lock()

    def _lock_for(self, company_id: int, user_id: int | None) -> threading.Lock:
        key = (int(company_id), int(user_id or 0))
        with self._global_lock:
            if key not in self._locks:
                self._locks[key] = threading.Lock()
            return self._locks[key]

    def _get_or_start_driver(
        self,
        company_id: int,
        user_id: int | None,
        browser: str = "chrome",
        *,
        account_key: str | None = None,
    ):
        key = (int(company_id), int(user_id or 0))
        drv = self._drivers.get(key)
        if drv is not None:
            try:
                _ = drv.current_url
                return drv
            except Exception:
                self._drivers.pop(key, None)
        pdir = profile_dir_for(company_id, user_id, account_key=account_key)
        try:
            drv = self._driver_factory(pdir, browser)
            if hasattr(drv, "set_page_load_timeout"):
                drv.set_page_load_timeout(30)
            if hasattr(drv, "set_script_timeout"):
                drv.set_script_timeout(30)
        except XSeleniumError:
            raise
        except Exception as exc:
            raise XSeleniumError(
                f"Could not launch visible {browser} browser: {exc}",
                code="browser_launch_failed",
            ) from exc
        self._drivers[key] = drv
        return drv

    def close_session(self, company_id: int, user_id: int | None = None) -> None:
        key = (int(company_id), int(user_id or 0))
        drv = self._drivers.pop(key, None)
        if drv is not None:
            try:
                drv.quit()
            except Exception:
                pass

    @staticmethod
    def _is_on_x_domain(url: str) -> bool:
        low = (url or "").lower()
        return low.startswith("https://x.com") or low.startswith("https://twitter.com") or low.startswith("http://x.com")

    @staticmethod
    def _is_login_or_challenge_url(url: str) -> bool:
        low = (url or "").lower()
        return any(
            marker in low
            for marker in (
                "/i/flow/login",
                "/i/jf/onboarding",
                "/i/jf/",
                "knowledge_check",
                "/login",
                "/account/access",
                "/account/login_verification",
                "mode=login",
            )
        )

    @staticmethod
    def _wait_for_auth_surface(drv: Any, timeout: float = 8.0) -> None:
        """Wait briefly for X home/composer or login DOM to render without failing on fake drivers."""
        from selenium.webdriver.common.by import By

        deadline = time.monotonic() + max(0.2, timeout)
        while time.monotonic() < deadline:
            try:
                if hasattr(drv, "execute_script"):
                    ready = drv.execute_script("return document.readyState")
                    if ready != "complete":
                        time.sleep(0.15)
                        continue
            except Exception:
                pass
            cur = str(getattr(drv, "current_url", "") or "").lower()
            if XSeleniumPublisher._is_login_or_challenge_url(cur):
                try:
                    if drv.find_elements(
                        By.CSS_SELECTOR,
                        'input[name="username_or_email"], input[name="text"], input[name="password"], input[autocomplete="one-time-code"]',
                    ):
                        return
                except Exception:
                    return
            try:
                if drv.find_elements(
                    By.CSS_SELECTOR,
                    '[data-testid="SideNav_NewTweet_Button"], [data-testid="tweetTextarea_0"]',
                ):
                    return
            except Exception:
                return
            if not hasattr(drv, "execute_script"):
                return
            time.sleep(0.15)

    @staticmethod
    def _visible_elements(drv: Any, selector: str) -> list[Any]:
        from selenium.webdriver.common.by import By

        try:
            elems = drv.find_elements(By.CSS_SELECTOR, selector)
        except Exception:
            return []
        visible: list[Any] = []
        for el in elems:
            try:
                if el.is_displayed():
                    visible.append(el)
            except Exception:
                visible.append(el)
        return visible

    @staticmethod
    def _detect_auth_state(drv: Any) -> dict[str, Any]:
        url = str(getattr(drv, "current_url", "") or "").lower()
        src = str(getattr(drv, "page_source", "") or "").lower()
        url_path = urllib.parse.urlparse(url).path or "/"

        if "arkose" in src or "captcha" in src or "/account/access" in url:
            logger.warning("X Selenium auth state: captcha_blocked at path=%s", url_path)
            return {"authenticated": False, "challenge": "captcha_blocked", "step": "captcha_blocked", "handle": None}

        if "temporarily limited your login" in src or "try again later" in src:
            logger.warning("X Selenium auth state: rate_limited at path=%s", url_path)
            return {"authenticated": False, "challenge": "rate_limited", "step": "rate_limited", "handle": None}

        if "knowledge_check" in url or "confirm your account" in src:
            logger.warning("X Selenium auth state: verification_required step=knowledge_check path=%s", url_path)
            return {
                "authenticated": False,
                "challenge": "verification_required",
                "step": "knowledge_check",
                "handle": None,
            }

        has_identifier = bool(
            XSeleniumPublisher._visible_elements(drv, 'input[name="username_or_email"], input[name="text"]')
        )
        has_password = bool(XSeleniumPublisher._visible_elements(drv, 'input[name="password"]'))
        has_otp = bool(XSeleniumPublisher._visible_elements(drv, 'input[autocomplete="one-time-code"]'))
        visible_submits = XSeleniumPublisher._visible_elements(
            drv, 'button[type="submit"], [data-testid="LoginForm_Login_Button"]'
        )

        if XSeleniumPublisher._is_login_or_challenge_url(url) or has_identifier or has_password or has_otp:
            if has_otp or "/account/login_verification" in url:
                step = "2fa_verification"
            elif "confirm your account" in src:
                step = "confirm_account"
            elif has_password and not has_identifier:
                step = "password_entry"
            elif has_identifier:
                step = "identifier_entry"
            else:
                step = "login_flow"
            logger.info(
                "X Selenium auth state: login_required step=%s path=%s visible_submits=%d",
                step,
                url_path,
                len(visible_submits),
            )
            return {"authenticated": False, "challenge": "login_required", "step": step, "handle": None}

        try:
            from selenium.webdriver.common.by import By

            elems = drv.find_elements(By.CSS_SELECTOR, '[data-testid="SideNav_NewTweet_Button"], [data-testid="tweetTextarea_0"]')
            if elems:
                handle = None
                try:
                    prof = drv.find_elements(By.CSS_SELECTOR, '[data-testid="AppTabBar_Profile_Link"]')
                    if prof:
                        href = str(prof[0].get_attribute("href") or "")
                        if href:
                            handle = "@" + href.rstrip("/").split("/")[-1]
                except Exception:
                    pass
                logger.info("X Selenium auth state: authenticated path=%s handle=%s", url_path, handle or "unknown")
                return {"authenticated": True, "challenge": None, "step": "authenticated", "handle": handle}
        except Exception:
            pass
        logger.info("X Selenium auth state: login_required step=unknown path=%s", url_path)
        return {"authenticated": False, "challenge": "login_required", "step": "unknown", "handle": None}

    def start_or_check_auth(self, company_id: int, user_id: int | None = None, *, browser: str = "chrome") -> dict[str, Any]:
        lock = self._lock_for(company_id, user_id)
        with lock:
            drv = self._get_or_start_driver(company_id, user_id, browser)
            cur_url = str(getattr(drv, "current_url", "") or "")
            state: dict[str, Any] | None = None
            # Preserve any active login/2FA/verification DOM on x.com (even when X keeps URL at https://x.com/).
            if self._is_on_x_domain(cur_url):
                self._wait_for_auth_surface(drv, timeout=2.0)
                pre_state = self._detect_auth_state(drv)
                if pre_state["authenticated"] or pre_state.get("step") != "unknown":
                    state = pre_state

            if state is None:
                try:
                    drv.get("https://x.com/home")
                    self._wait_for_auth_surface(drv, timeout=8.0)
                except Exception as exc:
                    logger.warning("X Selenium browser navigation failed for company=%s: %s", company_id, exc)
                    self.close_session(company_id, user_id)
                    raise XSeleniumError(f"Browser navigation failed: {exc}", code="browser_crashed") from exc
                state = self._detect_auth_state(drv)

            if state["challenge"] == "captcha_blocked":
                return {
                    "ok": False,
                    "status": "captcha_blocked",
                    "authenticated": False,
                    "auth_step": state.get("step"),
                    "message": "X requested a security/CAPTCHA challenge. Complete it manually in the browser or use Web Intent.",
                }
            if state["challenge"] == "verification_required":
                return {
                    "ok": True,
                    "status": "verification_required",
                    "authenticated": False,
                    "auth_step": state.get("step"),
                    "message": "X requires additional account verification. Complete verification in the open browser.",
                }
            if state["challenge"] == "rate_limited":
                return {
                    "ok": False,
                    "status": "rate_limited",
                    "authenticated": False,
                    "auth_step": state.get("step"),
                    "message": "X temporarily limited login attempts on this account/network. Wait a while before retrying.",
                }
            sub = profile_dir_for(company_id, user_id) / (browser or "chrome")
            has_prior_data = _profile_has_session_data(sub)
            if not state["authenticated"]:
                return {
                    "ok": True,
                    "status": "login_required",
                    "authenticated": False,
                    "session_expired": has_prior_data,
                    "auth_step": state.get("step"),
                    "message": (
                        "Your saved X session expired or requires sign-in. Sign in inside the opened browser window, then click Check Authentication."
                        if has_prior_data
                        else "Log in and complete any X verification in the opened browser window, then click Check Authentication again."
                    ),
                }
            return {
                "ok": True,
                "status": "authenticated",
                "authenticated": True,
                "session_expired": False,
                "auth_step": state.get("step"),
                "account_handle": state.get("handle") or "Authenticated X Account",
                "message": "X browser session is active.",
            }

    def get_session_diagnostics(
        self,
        company_id: int,
        user_id: int | None = None,
        *,
        browser: str = "chrome",
        account_key: str | None = None,
    ) -> dict[str, Any]:
        """Return safe, non-secret diagnostics for the persistent X browser profile."""
        pdir = profile_dir_for(company_id, user_id, account_key=account_key)
        sub = pdir / (browser or "chrome")
        key = (int(company_id), int(user_id or 0))
        drv = self._drivers.get(key)
        running = False
        cur_url = ""
        chrome_ver = None
        driver_ver = None
        state: dict[str, Any] = {"authenticated": False, "challenge": None, "step": "not_started", "handle": None}
        if drv is not None:
            try:
                raw_url = str(getattr(drv, "current_url", "") or "")
                parsed = urllib.parse.urlparse(raw_url)
                cur_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}" if parsed.netloc else raw_url
                running = True
                caps = getattr(drv, "capabilities", None) or {}
                if isinstance(caps, dict):
                    chrome_ver = caps.get("browserVersion")
                    driver_ver = (caps.get("chrome") or {}).get("chromedriverVersion")
                state = self._detect_auth_state(drv)
            except Exception:
                running = False
        has_data = _profile_has_session_data(sub)
        locked = _is_profile_locked_by_os(sub) or (sub / "lockfile").exists()
        expired = bool(has_data and running and not state["authenticated"] and state.get("challenge") == "login_required")
        auth_state = (
            "authenticated"
            if state["authenticated"]
            else (
                "expired"
                if expired
                else (state.get("challenge") or ("not_started" if not running else "login_required"))
            )
        )
        return {
            "ok": True,
            "profile_path": str(sub),
            "profile_exists": sub.is_dir(),
            "profile_has_session_data": has_data,
            "browser_running": running,
            "profile_locked": bool(locked),
            "session_persistence": "persistent_profile",
            "current_url": cur_url,
            "authenticated": bool(state["authenticated"]),
            "auth_state": auth_state,
            "challenge_state": None if state["authenticated"] else state.get("step"),
            "session_expired": expired,
            "chrome_version": chrome_ver,
            "chromedriver_version": driver_ver,
        }

    @staticmethod
    def _check_idempotency(company_id: int, idempotency_key: str | None) -> None:
        if not idempotency_key:
            return
        existing = db.get_bg_job(f"xsel:{idempotency_key}", company_id=int(company_id))
        if existing:
            st = str(existing.get("status") or "").lower()
            if st in ("published", "unconfirmed_timeout"):
                raise XSeleniumError(
                    f"Duplicate submission blocked (previous attempt status: {st}). Check X before retrying.",
                    code="duplicate_prevented",
                )

    def prepare_post(
        self,
        company_id: int,
        user_id: int | None,
        *,
        caption: str,
        media_path: str | Path | None = None,
        idempotency_key: str | None = None,
        browser: str = "chrome",
    ) -> dict[str, Any]:
        clean_caption = (caption or "").strip()
        if not clean_caption:
            raise XSeleniumError("Caption cannot be empty.", code="invalid_caption")
        self._check_idempotency(company_id, idempotency_key)
        media_info = validate_media_attachment(media_path)
        fallback = web_intent_fallback_url(clean_caption)

        lock = self._lock_for(company_id, user_id)
        with lock:
            drv = self._get_or_start_driver(company_id, user_id, browser)
            try:
                from selenium.webdriver.common.by import By
                from selenium.webdriver.support import expected_conditions as EC
                from selenium.webdriver.support.ui import WebDriverWait

                cur_url = str(getattr(drv, "current_url", "") or "")
                # If user is actively in X login/challenge flow (even at https://x.com/), don't navigate away and wipe their progress.
                if self._is_on_x_domain(cur_url):
                    pre_state = self._detect_auth_state(drv)
                    if pre_state["challenge"] == "captcha_blocked":
                        raise XSeleniumError(
                            "X security/CAPTCHA challenge detected. Complete it manually or use Web Intent.",
                            code="captcha_blocked",
                            web_intent_url=fallback,
                        )
                    if pre_state["challenge"] == "verification_required":
                        raise XSeleniumError(
                            "X requires additional account verification. Complete verification in the open browser.",
                            code="verification_required",
                            web_intent_url=fallback,
                        )
                    if pre_state["challenge"] == "rate_limited":
                        raise XSeleniumError(
                            "X temporarily limited login attempts on this account/network. Wait before retrying.",
                            code="rate_limited",
                            web_intent_url=fallback,
                        )
                    if not pre_state["authenticated"] and pre_state.get("step") != "unknown":
                        raise XSeleniumError(
                            "X login required. Finish signing in inside the open browser window first.",
                            code="login_required",
                            web_intent_url=fallback,
                        )

                drv.get("https://x.com/compose/post")
                self._wait_for_auth_surface(drv, timeout=8.0)
                state = self._detect_auth_state(drv)
                if state["challenge"] == "captcha_blocked":
                    raise XSeleniumError(
                        "X security/CAPTCHA challenge detected. Complete it manually or use Web Intent.",
                        code="captcha_blocked",
                        web_intent_url=fallback,
                    )
                if state["challenge"] == "verification_required":
                    raise XSeleniumError(
                        "X requires additional account verification. Complete verification in the open browser.",
                        code="verification_required",
                        web_intent_url=fallback,
                    )
                if state["challenge"] == "rate_limited":
                    raise XSeleniumError(
                        "X temporarily limited login attempts on this account/network. Wait before retrying.",
                        code="rate_limited",
                        web_intent_url=fallback,
                    )
                if not state["authenticated"]:
                    raise XSeleniumError(
                        "X login required. Sign in inside the browser window first.",
                        code="login_required",
                        web_intent_url=fallback,
                    )

                box = WebDriverWait(drv, self._composer_timeout_seconds).until(
                    EC.element_to_be_clickable((By.CSS_SELECTOR, '[data-testid="tweetTextarea_0"]'))
                )
                box.click()
                box.send_keys(clean_caption)

                media_attached = False
                upload_complete = False
                if media_info:
                    try:
                        file_inp = drv.find_element(By.CSS_SELECTOR, 'input[data-testid="fileInput"]')
                        file_inp.send_keys(media_info["path"])
                        media_attached = True
                        upload_complete = self._wait_for_media_processing(
                            drv, media_info["kind"], fallback=fallback
                        )
                    except XSeleniumError:
                        raise
                    except Exception as exc:
                        raise XSeleniumError(
                            f"Could not attach media in X composer: {exc}",
                            code="media_upload_failed",
                            web_intent_url=fallback,
                        ) from exc

                session_id = uuid.uuid4().hex
                idem = idempotency_key or uuid.uuid4().hex[:24]
                self._meta[session_id] = {
                    "company_id": int(company_id),
                    "user_id": int(user_id or 0),
                    "caption": clean_caption,
                    "media": media_info,
                    "idempotency_key": idem,
                    "account_handle": state.get("handle") or "Authenticated X Account",
                }
                return {
                    "ok": True,
                    "status": "ready_for_review",
                    "session_id": session_id,
                    "idempotency_key": idem,
                    "account_handle": self._meta[session_id]["account_handle"],
                    "caption": clean_caption,
                    "media_attached": media_attached,
                    "upload_complete": upload_complete,
                    "message": "Post loaded into X composer. Review it and click Confirm & Publish.",
                }
            except XSeleniumError:
                raise
            except Exception as exc:
                self.close_session(company_id, user_id)
                raise XSeleniumError(
                    f"Failed to prepare post in X composer (UI may have changed or timed out): {exc}",
                    code="prepare_failed",
                    web_intent_url=fallback,
                ) from exc

    def _wait_for_media_processing(self, drv: Any, kind: str, *, fallback: str) -> bool:
        """Wait for X media upload/video processing and detect processing errors."""
        from selenium.webdriver.common.by import By

        deadline = time.monotonic() + min(30.0, self._confirmation_timeout_seconds)
        while time.monotonic() < deadline:
            alerts = drv.find_elements(By.CSS_SELECTOR, '[role="alert"], [data-testid="toast"]')
            for al in alerts:
                txt = str(getattr(al, "text", "") or "").lower()
                if any(w in txt for w in ("error", "failed", "unsupported", "too long", "could not process")):
                    raise XSeleniumError(
                        f"X media processing error: {getattr(al, 'text', '')}",
                        code="video_processing_failed" if kind == "video" else "media_processing_failed",
                        web_intent_url=fallback,
                    )
            previews = drv.find_elements(
                By.CSS_SELECTOR,
                '[data-testid="attachments"], [aria-label*="Remove media"], video',
            )
            if previews:
                return True
            time.sleep(0.2)
        return True

    def confirm_and_publish(
        self,
        company_id: int,
        user_id: int | None,
        *,
        session_id: str,
        confirmed: bool = False,
        content_item_id: int | None = None,
    ) -> dict[str, Any]:
        if not confirmed:
            raise XSeleniumError("Explicit user confirmation is required before submitting.", code="confirmation_required")
        meta = self._meta.get(session_id)
        if not meta or meta["company_id"] != int(company_id) or meta["user_id"] != int(user_id or 0):
            raise XSeleniumError("Prepared X session not found or belongs to another user.", code="session_not_found")

        idem = meta["idempotency_key"]
        caption = meta["caption"]
        fallback = web_intent_fallback_url(caption)
        self._check_idempotency(company_id, idem)

        lock = self._lock_for(company_id, user_id)
        with lock:
            drv = self._drivers.get((int(company_id), int(user_id or 0)))
            if drv is None:
                raise XSeleniumError("Browser session closed or crashed before confirmation.", code="browser_crashed", web_intent_url=fallback)
            try:
                from selenium.webdriver.common.by import By
                from selenium.webdriver.support import expected_conditions as EC
                from selenium.webdriver.support.ui import WebDriverWait

                btn = WebDriverWait(drv, min(10.0, self._composer_timeout_seconds)).until(
                    EC.element_to_be_clickable((By.CSS_SELECTOR, '[data-testid="tweetButton"]'))
                )
                btn.click()

                # Never claim success on button click alone: verify confirmation toast or /status/<id> URL
                post_url: str | None = None
                post_id: str | None = None
                confirmed_by_x = False
                deadline = time.monotonic() + self._confirmation_timeout_seconds
                while time.monotonic() < deadline:
                    cur_url = str(getattr(drv, "current_url", "") or "")
                    m = _STATUS_URL_RE.search(cur_url)
                    if m:
                        post_url = cur_url
                        post_id = m.group(1)
                        confirmed_by_x = True
                        break
                    toasts = drv.find_elements(By.CSS_SELECTOR, '[data-testid="toast"]')
                    if toasts:
                        t_txt = " ".join(str(getattr(t, "text", "") or "") for t in toasts).lower()
                        if "your post was sent" in t_txt or "sent" in t_txt or "posted" in t_txt:
                            confirmed_by_x = True
                            links = drv.find_elements(By.CSS_SELECTOR, '[data-testid="toast"] a[href*="/status/"]')
                            if links:
                                href = str(links[0].get_attribute("href") or "")
                                m2 = _STATUS_URL_RE.search(href)
                                if m2:
                                    post_url = href
                                    post_id = m2.group(1)
                            break
                    time.sleep(0.25)

                if not confirmed_by_x:
                    db.create_or_update_bg_job(
                        f"xsel:{idem}",
                        int(company_id),
                        job_type="x_selenium_publish",
                        status="unconfirmed_timeout",
                        error_message="Submitted but X did not return a confirmation toast or post URL in time.",
                    )
                    self._record_sql_result(
                        company_id,
                        content_item_id=content_item_id,
                        caption=caption,
                        status="unconfirmed",
                        error_message="Timed out waiting for X confirmation; check X before retrying.",
                    )
                    raise XSeleniumError(
                        "X did not confirm the post in time. Check your X profile before retrying to avoid duplicates.",
                        code="unconfirmed_timeout",
                        web_intent_url=fallback,
                    )

                db.create_or_update_bg_job(
                    f"xsel:{idem}",
                    int(company_id),
                    job_type="x_selenium_publish",
                    status="published",
                    result_json=json.dumps({"post_url": post_url, "post_id": post_id}),
                )
                pub_id = self._record_sql_result(
                    company_id,
                    content_item_id=content_item_id,
                    caption=caption,
                    status="published",
                    external_post_id=post_id,
                    external_url=post_url,
                )
                self._meta.pop(session_id, None)
                return {
                    "ok": True,
                    "status": "published",
                    "publication_id": pub_id,
                    "platform_post_id": post_id,
                    "platform_post_url": post_url,
                    "account_handle": meta["account_handle"],
                    "message": "Published to X and verified.",
                }
            except XSeleniumError:
                raise
            except Exception as exc:
                self._record_sql_result(
                    company_id,
                    content_item_id=content_item_id,
                    caption=caption,
                    status="failed",
                    error_message=str(exc),
                )
                self.close_session(company_id, user_id)
                raise XSeleniumError(
                    f"X publishing failed: {exc}",
                    code="publish_failed",
                    web_intent_url=fallback,
                ) from exc

    @staticmethod
    def _record_sql_result(
        company_id: int,
        *,
        content_item_id: int | None,
        caption: str,
        status: str,
        external_post_id: str | None = None,
        external_url: str | None = None,
        error_message: str | None = None,
    ) -> int:
        ci_id = content_item_id
        if not ci_id:
            ci_id = db.create_content_item(
                int(company_id),
                kind="post",
                title=(caption or "X Selenium Post")[:500],
                caption=caption,
                status="published" if status == "published" else "failed",
            )
        elif status == "published":
            db.update_content_item(int(ci_id), int(company_id), status="published")
        pub_at = datetime.now(timezone.utc).isoformat(timespec="seconds") if status == "published" else None
        return db.record_publication(
            int(company_id),
            int(ci_id),
            platform="twitter_x_selenium",
            status=status,
            external_post_id=external_post_id,
            external_url=external_url,
            error_message=error_message,
            published_at=pub_at,
        )


_default_manager = XSeleniumPublisher()


def get_x_selenium_publisher() -> XSeleniumPublisher:
    return _default_manager

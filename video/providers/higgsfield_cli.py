"""Higgsfield CLI bridge: spend the higgsfield.ai plan credits (Plus, Ultra) from this server.

The official Higgsfield CLI (npm package @higgsfield/cli, command `higgsfield`) signs in with a normal
higgsfield.ai account in the browser and charges every generation to that account's plan credits. This module runs
it as a subprocess, so the realistic and animated clips of a Taslim video can come out of the same credits the web
plan shows. Turn it on with HIGGSFIELD_MODE=cli.

One-time setup on the server, as the SAME Windows user that runs Taslim (the CLI keeps its sign-in in that
user's profile):
    npm install -g @higgsfield/cli
    higgsfield auth login          (a browser opens; sign in with the plan's account)
    higgsfield account status      (shows the plan and the credits left)

Notes
- Higgsfield describes the CLI for terminals, scripts and coding agents, and the dollar-billed API for apps; the
  plan is the account holder's, who answers for its use. Credits reset with the plan each month.
- Plan concurrency applies (Plus: 6 jobs at once). Unlimited and free generations do not apply to the CLI.
- Any failure (signed out, no credits, a refused prompt) sends the clip to the dollar API or fal, so a video is
  never lost; the reason is written on the job (engine_notes).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("postroom.video.higgsfield_cli")

PREFIX = "hfcli:"
DEFAULT_T2V = "wan2_7"          # Recommended: 7.5 credits per 5 s at 720p
DEFAULT_I2V = "wan2_7"
DEFAULT_CINEMATIC = "seedance_2_5"  # Cinematic / Premium: 35 credits per 5 s at 720p, best people and motion


def _model(kind: str, cinematic: bool) -> str:
    if cinematic:
        return os.getenv("HIGGSFIELD_CLI_CINEMATIC_MODEL", DEFAULT_CINEMATIC).strip() or DEFAULT_CINEMATIC
    env, default = ("HIGGSFIELD_CLI_T2V_MODEL", DEFAULT_T2V) if kind == "t2v" else ("HIGGSFIELD_CLI_I2V_MODEL", DEFAULT_I2V)
    return os.getenv(env, default).strip() or default


def binary() -> str | None:
    custom = os.getenv("HIGGSFIELD_CLI", "").strip()
    if custom and Path(custom).exists():
        return custom
    for name in ("higgsfield", "higgsfield.cmd", "higgs", "hf"):
        found = shutil.which(name)
        if found:
            return found
    if os.name == "nt":  # npm global folder of the current user
        appdata = os.getenv("APPDATA", "")
        for name in ("higgsfield.cmd", "higgsfield.exe"):
            cand = Path(appdata) / "npm" / name
            if cand.exists():
                return str(cand)
    return None


def enabled() -> bool:
    return os.getenv("HIGGSFIELD_MODE", "api").strip().lower() == "cli" and binary() is not None


def why_off() -> str:
    """Plain reason the plan-credit path is not used in this process (shown on the job)."""
    mode = os.getenv("HIGGSFIELD_MODE", "api").strip().lower()
    if mode != "cli":
        return f"HIGGSFIELD_MODE is '{mode}' in this server's .env (needs cli)"
    if binary() is None:
        user = os.getenv("USERNAME") or os.getenv("USER") or "?"
        return f"the Higgsfield CLI is not found for Windows user {user} (npm install -g @higgsfield/cli as that user)"
    return ""


def _cli_env() -> dict[str, str]:
    """Run the CLI with the profile of the Windows user who signed in (higgsfield auth login), even when Taslim
    itself runs as another account such as SYSTEM. HIGGSFIELD_CLI_HOME=C:\\Users\\<user>, or taken from the
    HIGGSFIELD_CLI path (C:\\Users\\<user>\\AppData\\Roaming\\npm\\higgsfield.cmd)."""
    env = dict(os.environ)
    home = os.getenv("HIGGSFIELD_CLI_HOME", "").strip()
    if not home:
        exe = os.getenv("HIGGSFIELD_CLI", "").strip()
        parts = Path(exe).parts if exe else ()
        low = [p.lower() for p in parts]
        if "users" in low and len(parts) > low.index("users") + 1:
            home = str(Path(*parts[: low.index("users") + 2]))
    if home and os.name == "nt":
        h = Path(home)
        env.update({"USERPROFILE": str(h), "HOMEDRIVE": h.drive or "C:", "HOMEPATH": str(h)[len(h.drive):],
                    "HOME": str(h), "APPDATA": str(h / "AppData" / "Roaming"),
                    "LOCALAPPDATA": str(h / "AppData" / "Local")})
        npm = str(h / "AppData" / "Roaming" / "npm")
        node_dirs = [r"C:\Program Files\nodejs", r"C:\Program Files (x86)\nodejs"]
        env["PATH"] = os.pathsep.join([npm, *node_dirs, env.get("PATH", "")])
    return env


def _run(args: list[str], timeout: float = 120.0) -> Any:
    exe = binary()
    if not exe:
        raise RuntimeError("Higgsfield CLI is not installed (npm install -g @higgsfield/cli)")
    proc = subprocess.run([exe, *args], capture_output=True, text=True, timeout=timeout, check=False,
                          encoding="utf-8", errors="replace", env=_cli_env())
    out = (proc.stdout or "").strip()
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or out or f"exit {proc.returncode}").strip()[:400])
    try:
        return json.loads(out) if out else {}
    except ValueError:
        # Some versions print a line of text before the JSON.
        start = min([i for i in (out.find("{"), out.find("[")) if i >= 0] or [-1])
        if start >= 0:
            return json.loads(out[start:])
        raise RuntimeError(f"Higgsfield CLI answer was not JSON: {out[:200]}")


def _duration(model: str, value: int | float | None) -> int:
    d = int(round(float(value or 5)))
    if model.startswith("kling"):
        return 10 if d > 7 else 5
    return max(4, min(15, d))


def submit_text(prompt: str, *, duration: int | float | None, resolution: str | None, aspect: str | None,
                cinematic: bool = False, model: str | None = None) -> str:
    """Recommended quality uses the low-credit model; Cinematic/Premium the best one. If the low-credit model
    refuses the request (nothing is charged), the clip goes to the best model instead of leaving Higgsfield."""
    model = model or _model("t2v", cinematic)
    try:
        return _submit_text_with(model, prompt, duration=duration, resolution=resolution, aspect=aspect)
    except RuntimeError:
        best = _model("t2v", True)
        if model == best:
            raise
        logger.warning("Higgsfield %s refused the clip; using %s", model, best)
        return _submit_text_with(best, prompt, duration=duration, resolution=resolution, aspect=aspect)


def _submit_text_with(model: str, prompt: str, *, duration: int | float | None, resolution: str | None,
                      aspect: str | None) -> str:
    res = "1080p" if str(resolution or "").startswith("1080") else "720p"
    args = ["generate", "create", model, "--prompt", prompt[:2500], "--duration", str(_duration(model, duration)),
            "--resolution", res, "--json"]
    if aspect:
        try:
            return _create([*args, "--aspect_ratio", str(aspect)])
        except RuntimeError as exc:  # a model without that option: send it without
            if "aspect" not in str(exc).lower():
                raise
    return _create(args)


def submit_image(image: Path, prompt: str, *, duration: int | float | None, resolution: str | None,
                 cinematic: bool = False, model: str | None = None) -> str:
    model = model or _model("i2v", cinematic)
    try:
        return _submit_image_with(model, image, prompt, duration=duration, resolution=resolution)
    except RuntimeError:
        best = _model("i2v", True)
        if model == best:
            raise
        logger.warning("Higgsfield %s refused the start image; using %s", model, best)
        return _submit_image_with(best, image, prompt, duration=duration, resolution=resolution)


def _submit_image_with(model: str, image: Path, prompt: str, *, duration: int | float | None,
                       resolution: str | None) -> str:
    res = "1080p" if str(resolution or "").startswith("1080") else "720p"
    args = ["generate", "create", model, "--prompt", (prompt or "Natural, realistic motion.")[:2500],
            "--start-image", str(image), "--duration", str(_duration(model, duration)), "--resolution", res, "--json"]
    if model.startswith("seedance"):
        args[3:3] = ["--mode", "omni_reference"]
    return _create(args, timeout=240)


def submit_image_bytes(data: bytes, suffix: str, prompt: str, *, duration: int | float | None,
                       resolution: str | None, cinematic: bool = False, model: str | None = None) -> str:
    folder = Path(tempfile.gettempdir()) / "taslim_hf_cli"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"start_{int(time.time() * 1000)}{suffix}"
    path.write_bytes(data)
    try:
        return submit_image(path, prompt, duration=duration, resolution=resolution, cinematic=cinematic, model=model)
    finally:
        try:
            path.unlink()
        except OSError:
            pass


DEFAULT_DIALOGUE = "veo3_1"  # clips where the people speak their own lines (Premium), sound included


def submit_dialogue(prompt: str, *, duration: int | float | None, aspect: str | None) -> str:
    """A clip whose people say their lines themselves, with the model's own sound (HIGGSFIELD_CLI_DIALOGUE_MODEL,
    default veo3_1: 4, 6 or 8 s; 16:9 or 9:16)."""
    model = os.getenv("HIGGSFIELD_CLI_DIALOGUE_MODEL", DEFAULT_DIALOGUE).strip() or DEFAULT_DIALOGUE
    d = int(round(float(duration or 6)))
    if model.startswith("veo"):
        d = 4 if d <= 4 else 6 if d <= 6 else 8
    else:
        d = max(4, min(15, d))
    args = ["generate", "create", model, "--prompt", prompt[:2500], "--duration", str(d), "--json"]
    a = str(aspect or "16:9")
    if model.startswith("veo") and a not in ("16:9", "9:16"):
        a = "9:16" if a in ("3:4", "4:5") else "16:9"
    if model.startswith("seedance"):
        args += ["--generate_audio", "true", "--resolution", "720p"]
    try:
        return _create([*args, "--aspect_ratio", a])
    except RuntimeError as exc:
        if "aspect" not in str(exc).lower():
            raise
        return _create(args)


DEFAULT_AVATAR = "seedance_2_0"  # takes a start picture plus the voiceover as --audio (speech-driven clip)


def submit_avatar(image: bytes | None, image_url: str | None, image_suffix: str, audio: bytes, prompt: str, *,
                  duration: int | float | None, resolution: str | None) -> str:
    """Talking presenter from the plan credits: the presenter picture as the start frame and our voiceover as the
    audio the clip follows. Model: HIGGSFIELD_CLI_AVATAR_MODEL (default seedance_2_0; wan2_7 also takes one
    --audio)."""
    model = os.getenv("HIGGSFIELD_CLI_AVATAR_MODEL", DEFAULT_AVATAR).strip() or DEFAULT_AVATAR
    folder = Path(tempfile.gettempdir()) / "taslim_hf_cli"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = int(time.time() * 1000)
    img_path = folder / f"presenter_{stamp}{image_suffix}"
    aud_path = folder / f"voice_{stamp}.mp3"
    if image is None and image_url:
        import httpx

        r = httpx.get(image_url, timeout=60, follow_redirects=True)
        r.raise_for_status()
        image = r.content
    if not image:
        raise RuntimeError("No presenter picture")
    img_path.write_bytes(image)
    aud_path.write_bytes(audio)
    res = "1080p" if str(resolution or "").lower().startswith("1080") else "720p"
    d = max(4, min(15, int(round(float(duration or 5)))))
    if model.startswith("wan2_6"):
        d = 5 if d <= 5 else 10 if d <= 10 else 15
    speak = ("The person in the picture talks straight to the camera, saying exactly the words of the audio, with "
             "lips matching the speech, natural blinking, small head and hand movement. Same person, same place, "
             "steady camera, no cuts, no text. " + (prompt or ""))[:2500]
    image_flag = "--image" if model.startswith("wan2_6") else "--start-image"
    args = ["generate", "create", model, "--prompt", speak, image_flag, str(img_path), "--audio", str(aud_path),
            "--duration", str(d), "--json"]
    if model.startswith("wan2_6"):
        args += ["--quality", res]
    else:
        args += ["--resolution", res]
    if model.startswith("seedance"):
        args += ["--generate_audio", "false"]
    try:
        try:
            return _create(args, timeout=300)
        except RuntimeError as exc:  # an option this model does not take: retry without it
            if "generate_audio" in str(exc):
                return _create([a for a in args if a not in ("--generate_audio", "false")], timeout=300)
            raise
    finally:
        for p in (img_path, aud_path):
            try:
                p.unlink()
            except OSError:
                pass


# Credits each plan job used, by job id (for the job's cost line and client billing).
CREDITS: dict[str, float] = {}
# Credits per second at 720p, measured on the account (generate cost / account transactions). 1080p is about 3x.
_RATE_720 = {"wan2_7": 1.5, "seedance_2_5": 7.0, "seedance_2_0": 4.5}


def credit_usd() -> float:
    """What one plan credit costs (Plus: $59 / 1,200). HIGGSFIELD_CREDIT_USD overrides."""
    try:
        return float(os.getenv("HIGGSFIELD_CREDIT_USD", "0.049") or 0.049)
    except ValueError:
        return 0.049


def _arg(args: list[str], flag: str) -> str:
    return args[args.index(flag) + 1] if flag in args and args.index(flag) + 1 < len(args) else ""


def _credits_of(args: list[str]) -> float:
    model = args[2] if len(args) > 2 else ""
    has_files = any(f in args for f in ("--start-image", "--image", "--audio"))
    if not has_files:  # exact price from Higgsfield, no uploads needed
        try:
            import re as _re

            out = _run(["generate", "cost", *[a for a in args[2:] if a != "--json"]], timeout=40)
            m = _re.search(r"(\d+(?:\.\d+)?)", json.dumps(out) if not isinstance(out, str) else out)
            if m:
                return float(m.group(1))
        except Exception:  # noqa: BLE001
            pass
    try:
        secs = float(_arg(args, "--duration") or 5)
    except ValueError:
        secs = 5.0
    res = (_arg(args, "--resolution") or _arg(args, "--quality") or "720p").lower()
    rate = next((v for k, v in _RATE_720.items() if model.startswith(k)), 7.0)
    return round(secs * rate * (3.0 if res.startswith("1080") else 1.0), 1)


def _create(args: list[str], timeout: float = 120.0) -> str:
    jid = _job_id(_run(args, timeout=timeout))
    try:
        CREDITS[jid] = _credits_of(args)
    except Exception:  # noqa: BLE001
        pass
    return jid


def plan_cost(jid: str) -> tuple[float, float]:
    """(credits, dollars) for a plan job submitted from this process."""
    cr = float(CREDITS.get(jid) or 0.0)
    return cr, round(cr * credit_usd(), 4)


def _job_id(data: Any) -> str:
    if isinstance(data, list) and data:
        first = data[0]
        return str(first.get("id") if isinstance(first, dict) else first)
    if isinstance(data, dict) and data.get("id"):
        return str(data["id"])
    raise RuntimeError(f"Higgsfield CLI did not return a job id: {str(data)[:200]}")


def job(job_id: str) -> dict[str, Any]:
    data = _run(["generate", "get", job_id, "--json"], timeout=60)
    if isinstance(data, list):
        data = data[0] if data else {}
    return data if isinstance(data, dict) else {}


def state_of(data: dict[str, Any]) -> str:
    raw = str(data.get("status") or "").lower()
    if raw in ("completed", "complete", "succeeded", "success", "done"):
        return "completed"
    if raw in ("failed", "error", "nsfw", "rejected"):
        return "failed"
    if raw in ("canceled", "cancelled"):
        return "cancelled"
    if raw in ("in_progress", "processing", "running", "generating"):
        return "generating"
    return "queued"


def result_url(data: dict[str, Any]) -> str:
    for key in ("result_url", "url", "video_url"):
        if data.get(key):
            return str(data[key])
    video = data.get("video") if isinstance(data.get("video"), dict) else {}
    return str(video.get("url") or "")


def wait_for(job_id: str, timeout: float = 600.0) -> str:
    deadline = time.monotonic() + timeout
    pause = 5.0
    while time.monotonic() < deadline:
        time.sleep(pause)
        pause = min(15.0, pause + 2.0)
        data = job(job_id)
        st = state_of(data)
        if st == "completed":
            url = result_url(data)
            if not url:
                raise RuntimeError("Higgsfield CLI job finished without a link")
            return url
        if st in ("failed", "cancelled"):
            raise RuntimeError(f"Higgsfield CLI job ended as {data.get('status')}")
    raise RuntimeError("Higgsfield CLI job took too long")


def account_status() -> dict[str, Any]:
    data = _run(["account", "status", "--json"], timeout=60)
    return data if isinstance(data, dict) else {"raw": data}


__all__ = ["PREFIX", "account_status", "submit_avatar", "submit_dialogue", "binary", "enabled", "job", "result_url", "state_of", "submit_image",
           "submit_image_bytes", "submit_text", "wait_for"]

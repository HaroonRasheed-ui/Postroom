"""Which code is running: lets the web app tell when a video worker (embedded or a separate process) runs
older code than the app, which is the classic "my fixes never show up in the video" problem.

``CODE_VERSION`` is a short fingerprint of the files that decide how a video looks; ``GIT_COMMIT`` is the checked-out
commit when a ``.git`` folder is present (read from files, no git binary needed).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent

# Bump to stop older workers from claiming new jobs (see video.jobs.fence_ts). Workers only claim jobs of their
# own generation or older, and workers from before generations existed claim none of them.
WORKER_GENERATION = 3  # 3: post angles, cast lock, sliding cards; also stale workers stop claiming (29 Dec 2026)
# 2: business-aware footage, vision checks, scene scripts (28 Dec 2026)

_RENDER_FILES = (
    "video/worker.py",
    "video/jobs.py",
    "video/reel.py",
    "video/composer.py",
    "video/animated/studio3d.py",
    "video_engine/pipeline.py",
    "video_engine/timeline.py",
    "video_engine/renderers/realistic.py",
    "video_engine/renderers/choreography.py",
    "video_engine/occupancy.py",
    "video_engine/detectors.py",
    "video_engine/framing.py",
    "video_engine/business_profile.py",
    "video_engine/brand_learning.py",
    "video_engine/motion.py",
    "video_engine/post_link.py",
    "video_engine/client_footage.py",
    "video_engine/ai_clients.py",
    "assets/3d/scene.js",
)


def _fingerprint() -> str:
    h = hashlib.sha256()
    for rel in _RENDER_FILES:
        p = _ROOT / rel
        try:
            h.update(rel.encode())
            h.update(p.read_bytes())
        except OSError:
            h.update(b"missing")
    return h.hexdigest()[:8]


def _git_commit() -> str:
    try:
        git = _ROOT / ".git"
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.split(" ", 1)[1].strip()
            ref_file = git / ref
            if ref_file.is_file():
                return ref_file.read_text(encoding="utf-8").strip()[:7]
            packed = git / "packed-refs"
            if packed.is_file():
                for line in packed.read_text(encoding="utf-8").splitlines():
                    if line.endswith(" " + ref):
                        return line.split(" ", 1)[0][:7]
            return ""
        return head[:7]
    except OSError:
        return ""


CODE_VERSION = _fingerprint()
GIT_COMMIT = _git_commit()


def describe() -> str:
    return f"{CODE_VERSION}" + (f" (commit {GIT_COMMIT})" if GIT_COMMIT else "") + f" gen {WORKER_GENERATION}"

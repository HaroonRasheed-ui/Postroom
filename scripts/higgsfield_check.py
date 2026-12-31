"""Check the Higgsfield API keys without spending anything.

    venv\\Scripts\\python scripts\\higgsfield_check.py

Reads HF_API_KEY_ID / HF_API_KEY_SECRET from .env and asks Higgsfield for the status of a request id that does
not exist. "Keys work" = Higgsfield accepted the keys (it answers "not found"); 401/403 = wrong keys.
Add --clip <public image link> to make one real 5 s Seedance 2.5 clip (about $0.37) and print its link.
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

import httpx  # noqa: E402

from video.providers import higgsfield_provider as hf  # noqa: E402


def main() -> int:
    if not hf.credentials():
        print("FAIL: HF_API_KEY_ID and HF_API_KEY_SECRET are not set in .env")
        return 1
    r = httpx.get(f"{hf.BASE_URL}/requests/{uuid.uuid4()}/status", headers=hf._headers(), timeout=30)
    if r.status_code in (401, 403):
        print(f"FAIL: Higgsfield refused the keys ({r.status_code}): {r.text[:200]}")
        return 1
    print(f"Keys work (Higgsfield answered {r.status_code} for a made-up request, as expected).")
    print("Models:", "T2V =", hf.os.getenv("HIGGSFIELD_T2V_MODEL", hf.DEFAULT_T2V), "| I2V =",
          hf.os.getenv("HIGGSFIELD_I2V_MODEL", hf.DEFAULT_I2V))
    if "--clip" in sys.argv:
        url = sys.argv[sys.argv.index("--clip") + 1]
        print("Making one 5 s clip, this takes 1 to 4 minutes...")
        print("Clip:", hf.animate_still(url, "Natural, realistic motion, slow camera push-in.", duration=5))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

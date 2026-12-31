"""Check the Higgsfield API keys without spending anything.

    venv\\Scripts\\python scripts\\higgsfield_check.py

Reads HF_API_KEY_ID / HF_API_KEY_SECRET from .env and asks Higgsfield for the status of a request id that does
not exist. "Keys work" = Higgsfield accepted the keys (it answers "not found"); 401/403 = wrong keys.
Add --test to send one real, tiny request (4 s, 480p Seedance 2.5, about $0.30 from the API balance) and print
Higgsfield's exact answer: this shows at once whether the API balance can pay (the web plan's credits cannot).
Add --cli to check the Higgsfield CLI instead (plan credits): installed, signed in, credits left; with --cli --test
it makes one 4 s clip from the plan's credits.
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


def cli_check() -> int:
    from video.providers import higgsfield_cli as cli

    exe = cli.binary()
    if not exe:
        print("FAIL: Higgsfield CLI not found. Run: npm install -g @higgsfield/cli   then: higgsfield auth login")
        return 1
    print("CLI found:", exe)
    try:
        print("Account:", cli.account_status())
    except Exception as exc:  # noqa: BLE001
        print("FAIL: the CLI is not signed in for this Windows user, or the account answer failed:", exc)
        print("Run as the user that runs Taslim: higgsfield auth login")
        return 1
    mode = cli.os.getenv("HIGGSFIELD_MODE", "api")
    print("HIGGSFIELD_MODE =", mode, "(set HIGGSFIELD_MODE=cli in .env to use the plan credits)" if mode != "cli" else "")
    if "--test" in sys.argv:
        print("Making one 4 s 720p clip from the plan credits, 1 to 4 minutes...")
        jid = cli.submit_text("A calm sunrise over Riyadh, slow camera pan.", duration=4, resolution="720p",
                              aspect="16:9")
        print("Job:", jid)
        print("Clip:", cli.wait_for(jid))
    return 0


def main() -> int:
    if "--cli" in sys.argv:
        return cli_check()
    if not hf.credentials():
        print("FAIL: no Higgsfield key in .env (HF_KEY=id:secret)")
        return 1
    r = httpx.get(f"{hf.BASE_URL}/requests/{uuid.uuid4()}/status", headers=hf._headers(), timeout=30)
    if r.status_code in (401, 403):
        print(f"FAIL: Higgsfield refused the keys ({r.status_code}): {r.text[:200]}")
        return 1
    print(f"Keys work (Higgsfield answered {r.status_code} for a made-up request, as expected).")
    print("Models:", "T2V =", hf.os.getenv("HIGGSFIELD_T2V_MODEL", hf.DEFAULT_T2V), "| I2V =",
          hf.os.getenv("HIGGSFIELD_I2V_MODEL", hf.DEFAULT_I2V))
    if "--test" in sys.argv:
        print("Sending one tiny real request (4 s, 480p)...")
        r = httpx.post(f"{hf.BASE_URL}/bytedance/seedance-2.5/text-to-video", headers=hf._headers(), timeout=60,
                       json={"prompt": "A calm sunrise over Riyadh, slow camera pan.", "duration": 4,
                             "resolution": "480p", "aspect_ratio": "16:9", "generate_audio": False})
        print(f"Higgsfield answered {r.status_code}: {r.text[:500]}")
        if r.status_code < 300:
            print("OK: the API balance can pay. Videos will use Higgsfield once the server is restarted with this key.")
        else:
            print("NOT OK: this is the reason videos fall back to fal. If it mentions balance, credits or payment, "
                  "add US dollars to the API balance at console.higgsfield.ai (Billing); web plan credits do not count.")
    if "--clip" in sys.argv:
        url = sys.argv[sys.argv.index("--clip") + 1]
        print("Making one 5 s clip, this takes 1 to 4 minutes...")
        print("Clip:", hf.animate_still(url, "Natural, realistic motion, slow camera push-in.", duration=5))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

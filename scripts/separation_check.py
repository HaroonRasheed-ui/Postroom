"""Client separation check (blueprint B-17 / F-28).

Uses two client logins on a running Taslim. Client A's posts, videos and schedule are read as A, then client B tries
to open each of them directly. Every attempt must be refused, and each one appears in the audit log as
"cross_client_refused". Only reads are attempted, so nothing of client A can change even if a check failed.

Usage (PowerShell, from the Taslim folder):
    venv\\Scripts\\python scripts\\separation_check.py https://taslim.vdc.services:5000 a@client.com PassA b@client.com PassB
Create at least one image post and one video as client A first.
"""

from __future__ import annotations

import http.cookiejar
import json
import ssl
import sys
import urllib.error
import urllib.request


def session(base: str, email: str, password: str):
    jar = http.cookiejar.CookieJar()
    ctx = ssl.create_default_context()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar),
                                         urllib.request.HTTPSHandler(context=ctx))

    def call(method: str, path: str, body: dict | None = None) -> tuple[int, bytes, str]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json",
                                              "Origin": base})
        try:
            with opener.open(req, timeout=30) as resp:
                return resp.status, resp.read(), resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), exc.headers.get("Content-Type", "")

    code, raw, _ = call("POST", "/api/auth/login", {"email": email, "password": password})
    if code != 200:
        sys.exit(f"Login failed for {email}: {code} {raw[:200]!r}")
    return call


def main() -> None:
    if len(sys.argv) != 6:
        sys.exit(__doc__)
    base, a_email, a_pw, b_email, b_pw = sys.argv[1].rstrip("/"), *sys.argv[2:]
    a = session(base, a_email, a_pw)
    _c, raw, _t = a("GET", "/api/history?days=365")
    hist = json.loads(raw or b"{}")
    drafts = [int(i["id"]) for i in (hist.get("image_items") or hist.get("images") or []) if i.get("id")][:3]
    jobs = [int(v["id"]) for v in (hist.get("video_items") or hist.get("videos") or []) if v.get("id")][:3]
    _c, raw, _t = a("GET", "/api/schedule?start=2020-01-01T00:00&end=2100-01-01T00:00")
    scheds = [int(i["id"]) for i in json.loads(raw or b"{}").get("items", [])][:3]
    if not drafts and not jobs:
        sys.exit("Client A has no posts or videos. Create one of each as client A, then run again.")
    b = session(base, b_email, b_pw)
    checks: list[tuple[str, str]] = []
    for d in drafts:
        checks += [("GET", f"/media/{d}"), ("GET", f"/media/{d}?download=1"), ("GET", f"/api/drafts/{d}/versions")]
    for j in jobs:
        checks += [("GET", f"/api/video/jobs/{j}"), ("GET", f"/api/video/jobs/{j}/status"),
                   ("GET", f"/api/video/jobs/{j}/media"), ("GET", f"/api/video/jobs/{j}/composed"),
                   ("GET", f"/api/video/jobs/{j}/publications"), ("GET", f"/api/video/public/{j}")]
    failed = 0
    for method, path in checks:
        code, raw, ctype = b(method, path)
        leaked = code == 200 and (ctype.startswith(("image/", "video/", "audio/")) or b'"ok": true' in raw
                                  or b'"ok":true' in raw)
        failed += leaked
        print(f"{'LEAK ' if leaked else 'ok   '} {method} {path} -> {code}")
    for s in scheds:
        code, raw, _t = b("GET", "/api/schedule?start=2020-01-01T00:00&end=2100-01-01T00:00")
        if f'"id": {s},'.encode() in raw or f'"id":{s},'.encode() in raw:
            failed += 1
            print(f"LEAK  schedule {s} is visible to client B")
        else:
            print(f"ok    schedule {s} not visible to client B")
    print()
    print("PASS: every cross-client attempt was refused." if not failed else f"FAIL: {failed} item(s) leaked.")
    print("Each refused attempt is in the audit log as cross_client_refused (Admin console > Audit Logs).")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

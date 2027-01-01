"""Permissions and publishing safety check (blueprint section 11).

Part 1 (always, read-only or refused writes): an ordinary client tries administrator pages and actions, and tries
to publish a post that is not approved. Every attempt must be refused.

Part 2 (only with --publish-test): double-click, refresh and retry test on ONE approved post and ONE test channel.
It sends three publish requests at the same moment, then one more. Exactly one real post must go out; the others
must say "already live" or "being published". Use a test account: this really posts once.

Usage (PowerShell, from the Taslim folder):
    venv\\Scripts\\python scripts\\permission_check.py https://taslim.vdc.services:5000 client@test.com Pass
    venv\\Scripts\\python scripts\\permission_check.py https://taslim.vdc.services:5000 client@test.com Pass --publish-test 42 facebook_page
"""

from __future__ import annotations

import concurrent.futures
import http.cookiejar
import json
import sys
import urllib.error
import urllib.request


def session(base: str, email: str, password: str):
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json",
                                              "Origin": base})
        try:
            with opener.open(req, timeout=120) as resp:
                raw = resp.read()
                code = resp.status
        except urllib.error.HTTPError as exc:
            raw, code = exc.read(), exc.code
        try:
            return code, json.loads(raw or b"{}")
        except ValueError:
            return code, {}

    code, _ = call("POST", "/api/auth/login", {"email": email, "password": password})
    if code != 200:
        sys.exit(f"Login failed for {email}: {code}")
    return call


def main() -> None:
    args = sys.argv[1:]
    if len(args) < 3:
        sys.exit(__doc__)
    base, email, pw = args[0].rstrip("/"), args[1], args[2]
    c = session(base, email, pw)
    failed = 0
    print("Part 1: an ordinary client tries administrator pages and actions")
    for method, path, body in (
        ("GET", "/api/admin/clients", None), ("GET", "/api/admin/licenses", None),
        ("GET", "/api/admin/credits", None), ("GET", "/api/admin/costs", None),
        ("GET", "/api/admin/approvals", None), ("GET", "/api/admin/inbox", None),
        ("PUT", "/api/admin/clients/1/cost-limit", {"limit_usd": 1}),
    ):
        code, _ = c(method, path, body)
        ok = code in (401, 403, 404)
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {method} {path} -> {code}")

    _code, hist = c("GET", "/api/history?days=365")
    unapproved = [i for i in (hist.get("image_items") or hist.get("images") or []) if isinstance(i.get("id"), int) and not i.get("approval_valid")
                  and not i.get("published")]
    if unapproved:
        d = unapproved[0]
        code, data = c("POST", "/api/social/publish", {"draft_id": d["id"], "platforms": [d.get("platform") or "facebook_page"]})
        ok = code in (400, 409) and not data.get("ok")
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} publishing unapproved post {d['id']} -> {code} {data.get('message', '')}")
    else:
        print("skip publishing an unapproved post (make one post and leave it unapproved to include this test)")

    if "--publish-test" in args:
        i = args.index("--publish-test")
        draft_id, platform = int(args[i + 1]), args[i + 2]
        print(f"\nPart 2: double-click, refresh and retry on post {draft_id} to {platform} (posts once for real)")
        body = {"draft_id": draft_id, "platforms": [platform]}
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda _n: c("POST", "/api/social/publish", body), range(3)))
        results.append(c("POST", "/api/social/publish", body))
        real = 0
        for n, (code, data) in enumerate(results, 1):
            r = (data.get("results") or [{}])[0]
            dup = r.get("duplicate_prevented") or data.get("code") == "busy"
            real += bool(r.get("ok") and not r.get("duplicate_prevented"))
            print(f"  request {n}: {code} {'already live / busy' if dup else r.get('message') or data.get('message')} "
                  f"{r.get('platform_post_url') or ''}")
        ok = real == 1
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} exactly one real post went out ({real})")

    print()
    print("PASS" if not failed else f"FAIL: {failed} check(s) failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

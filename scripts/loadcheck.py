#!/usr/bin/env python3
"""A simple load check: several people using the system at once, and how fast it answers.

    LOADCHECK_PASSWORD='...' python scripts/loadcheck.py --user viewer1 --people 10 --seconds 30

Use a Viewer or Property Manager test account (Admin and Accountant need the authenticator code,
which a script cannot give). It only reads pages; it never changes data. Run it on a quiet
system, not while staff are working, and point --base-url at the real address to test the real
set-up.

Rule of thumb for a small office: with 10 people at once, the slowest 5% of pages (p95) should
still answer in under 2 seconds and there should be no errors.
"""

import argparse
import http.cookiejar
import os
import re
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

PAGES = ["/admin/", "/dashboard/", "/admin/tenants/tenant/", "/admin/billing/payment/", "/reports/"]


def session(base: str) -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def sign_in(opener, base: str, user: str, password: str) -> None:
    login = f"{base}/admin/login/?next=/admin/"
    html = opener.open(login, timeout=30).read().decode()
    token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html)
    if not token:
        raise SystemExit("Could not find the sign-in form. Is --base-url right?")
    data = urllib.parse.urlencode(
        {
            "username": user,
            "password": password,
            "csrfmiddlewaretoken": token.group(1),
            "next": "/admin/",
        }
    ).encode()
    request = urllib.request.Request(login, data=data, headers={"Referer": login})
    response = opener.open(request, timeout=30)
    if "/admin/login" in response.geturl():
        raise SystemExit("Sign-in failed: wrong user or password (or the account is locked).")
    if "/security/two-factor" in response.geturl():
        raise SystemExit(
            "That account needs the authenticator code. Use a Viewer or Manager account."
        )


def worker(base, user, password, stop_at, results, lock):
    opener = session(base)
    sign_in(opener, base, user, password)
    i = 0
    while time.time() < stop_at:
        path = PAGES[i % len(PAGES)]
        i += 1
        started = time.perf_counter()
        status = 0
        try:
            status = opener.open(base + path, timeout=60).status
        except urllib.error.HTTPError as exc:
            status = exc.code
        except Exception:  # noqa: BLE001 - a timeout or refused connection counts as an error
            status = 0
        elapsed = time.perf_counter() - started
        with lock:
            results.setdefault(path, []).append((elapsed, status))


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--user", required=True)
    parser.add_argument("--people", type=int, default=10, help="people using it at once")
    parser.add_argument("--seconds", type=int, default=30)
    args = parser.parse_args()
    password = os.environ.get("LOADCHECK_PASSWORD", "")
    if not password:
        print("Set the password in the LOADCHECK_PASSWORD environment variable.")
        return 2
    base = args.base_url.rstrip("/")

    results: dict[str, list[tuple[float, int]]] = {}
    lock = threading.Lock()
    stop_at = time.time() + args.seconds
    threads = [
        threading.Thread(target=worker, args=(base, args.user, password, stop_at, results, lock))
        for _ in range(args.people)
    ]
    print(f"{args.people} people, {args.seconds} seconds, {base}")
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    total = errors = 0
    worst_p95 = 0.0
    print(f"\n{'page':32} {'count':>6} {'errors':>6} {'median':>8} {'p95':>8} {'slowest':>8}")
    for path in PAGES:
        rows = results.get(path, [])
        if not rows:
            continue
        times = sorted(t for t, _ in rows)
        bad = sum(1 for _, s in rows if s != 200)
        p95 = times[min(len(times) - 1, int(len(times) * 0.95))]
        worst_p95 = max(worst_p95, p95)
        total += len(rows)
        errors += bad
        median = statistics.median(times)
        print(f"{path:32} {len(rows):6} {bad:6} {median:7.2f}s {p95:7.2f}s {times[-1]:7.2f}s")
    print(f"\n{total} pages in {args.seconds}s = {total / args.seconds:.1f} pages per second")
    verdict = "PASS" if errors == 0 and worst_p95 < 2.0 else "CHECK"
    print(
        f"{verdict}: {errors} errors, slowest page p95 {worst_p95:.2f}s (aim: no errors, under 2s)"
    )
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())

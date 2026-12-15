"""Read-only checks of production after a deploy. No login, no writes, no paid model calls."""
import json
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

SITE = "https://tymultiverse.cc"


def fetch(path, body=None):
    request = Request(SITE + path, data=body, headers={"User-Agent": "tymultiverse-smoke", "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=30) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def has(*keys):
    return lambda data: all(key in json.loads(data) for key in keys)


CHECKS = [
    ("home page", "/", 200, None, None),
    ("backend health", "/maya-sawa/healthz", 200, None, None),
    ("market status", "/maya-sawa/market/dashboard/status", 200, has("items", "asOf"), None),
    ("quotes", "/maya-sawa/market/dashboard", 200, has("fixed", "automatic", "custom"), None),
    ("quotes through the frontend", "/api/market/dashboard", 200, has("automatic"), None),
    ("login server", "/sso/realms/PeopleSystem/.well-known/openid-configuration", 200, has("token_endpoint"), None),
    ("gateway refuses anonymous", "/tymg/auth/user", 401, None, None),
    # An empty question is rejected before any model is called, so this only proves the chat route is alive.
    ("chat route", "/maya-sawa/qa/query", 422, None, b"{}"),
]


# What a maya-sawa deploy can break. Other services being down must not roll back a good release.
DEPLOY_CHECKS = {"backend health", "market status", "quotes", "chat route"}


def run(fetch=fetch, sleep=time.sleep, attempts=5, scope="all", force_fail=False):
    failures = ["rollback drill"] if force_fail else []
    if force_fail:
        print("FAIL rollback drill (forced)", flush=True)
        return failures
    for name, path, status, check, body in CHECKS:
        if scope == "deploy" and name not in DEPLOY_CHECKS:
            continue
        for attempt in range(attempts):
            try:
                got, data = fetch(path, body)
                problem = None if got == status and (check is None or check(data)) else f"HTTP {got}, expected {status}"
            except Exception as error:  # network trouble or unreadable JSON
                problem = str(error)
            if problem is None:
                break
            if attempt + 1 < attempts:
                sleep(15)
        print(("ok  " if problem is None else "FAIL"), name, "" if problem is None else f"{path}: {problem}", flush=True)
        if problem:
            failures.append(name)
    return failures


if __name__ == "__main__":
    args = sys.argv[1:]
    scope = args[args.index("--scope") + 1] if "--scope" in args else "all"
    sys.exit(1 if run(scope=scope, force_fail="--force-fail" in args) else 0)

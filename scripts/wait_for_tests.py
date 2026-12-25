"""Block the Jenkins deploy until GitHub Actions has passed the tests for this commit."""
import json
import os
import sys
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = "https://api.github.com/repos/Vinskao/maya-sawa/actions/workflows/test.yml/runs?event=push&branch=main&per_page=30"


def fetch_runs():
    request = Request(API, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
        "User-Agent": "maya-sawa-jenkins-deploy",
    })
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def ask(read):
    """GitHub's answer, or None when the connection failed this time. A refusal (wrong token or address) stops the deploy."""
    try:
        return read()
    except (OSError, HTTPException, ValueError) as error:
        if isinstance(error, HTTPError) and error.code < 500 and error.code != 429:
            raise
        print("GitHub did not answer, asking again:", type(error).__name__, flush=True)
        return None


def wait_for(commit, runs=fetch_runs, sleep=time.sleep, now=time.monotonic, limit=2400):
    deadline = now() + limit
    while now() < deadline:
        found = ask(runs) or {"workflow_runs": []}
        run = next((r for r in found["workflow_runs"] if r.get("head_sha") == commit), None)
        if run and run.get("status") == "completed":
            if run.get("conclusion") == "success":
                print("Tests passed for", commit[:12], flush=True)
                return
            raise RuntimeError(f"Tests did not pass ({run.get('conclusion')}); not deploying {commit[:12]}")
        print("Waiting for tests of", commit[:12], flush=True)
        sleep(20)
    raise TimeoutError("No finished test run for this commit; not deploying")


if __name__ == "__main__":
    sys.exit(wait_for(os.environ["GIT_COMMIT"]))

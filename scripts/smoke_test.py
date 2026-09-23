"""Post-deploy smoke test.  Usage: python -m scripts.smoke_test https://<api-id>.execute-api...

Exits non-zero on the first failed check. Creates ONE activity in the target environment."""

from __future__ import annotations

import json
import sys
import time

from scripts.httpclient import call
from scripts.sample_activity import make_points


def check(cond: bool, label: str, detail: object = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {label}")
    if not cond:
        print(f"      detail: {detail}")
        sys.exit(1)


def main(base: str) -> None:
    base = base.rstrip("/")
    status: int = 0
    body: object = None
    for attempt in range(1, 11):  # API Gateway / Lambda can take a few seconds to settle
        try:
            status, body = call("GET", f"{base}/health")
        except OSError as exc:
            status, body = 0, str(exc)
        if status == 200:
            break
        print(f"...health not ready (attempt {attempt}: {status}), retrying in 3s")
        time.sleep(3)
    check(
        status == 200 and isinstance(body, dict) and body.get("status") == "ok", "GET /health", body
    )

    payload = json.dumps({"name": "smoke-test", "points": make_points(300, seed=1)}).encode()
    status, created = call(
        "POST", f"{base}/activities", payload, {"Content-Type": "application/json"}
    )
    check(status == 201 and "id" in created, "POST /activities -> 201", created)
    analysis = created["analysis"]
    check(
        analysis["distance_m"] > 500 and len(analysis["splits"]) >= 1,
        "analysis has metrics",
        analysis,
    )
    check(analysis["heart_rate"] is not None, "analysis has heart-rate zones")

    status, fetched = call("GET", f"{base}/activities/{created['id']}")
    check(
        status == 200 and fetched["analysis"] == analysis,
        "GET /activities/{id} round-trips",
        fetched,
    )

    status, page = call("GET", f"{base}/activities?limit=1")
    check(status == 200 and len(page["items"]) == 1, "GET /activities?limit=1", page)

    status, err = call("POST", f"{base}/activities", b"nope", {"Content-Type": "application/json"})
    check(
        status == 400 and "error" in err and "Traceback" not in json.dumps(err),
        "bad input -> 400",
        err,
    )

    print("SMOKE TEST PASSED")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m scripts.smoke_test <base-url>")
    main(sys.argv[1])

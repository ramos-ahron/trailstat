"""Exercise a Lambda container through the Runtime Interface Emulator.

Usage: python -m scripts.rie_check [--url http://localhost:9000/2015-03-31/functions/function/invocations]
Sends API Gateway proxy events (POST, GET, list, health) and asserts on the responses."""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

from scripts.httpclient import call
from scripts.sample_activity import make_points

DEFAULT_URL = "http://localhost:9000/2015-03-31/functions/function/invocations"


def invoke(url: str, event: dict[str, Any]) -> dict[str, Any]:
    status, resp = call("POST", url, json.dumps(event).encode())
    if status != 200 or not isinstance(resp, dict) or "statusCode" not in resp:
        raise SystemExit(f"FAIL  RIE returned {status}: {resp!r}")
    return resp


def event(method: str, resource: str, **kw: Any) -> dict[str, Any]:
    return {
        "httpMethod": method,
        "resource": resource,
        "path": resource,
        "headers": {"Content-Type": "application/json"} if kw.get("body") else {},
        "queryStringParameters": kw.get("query"),
        "pathParameters": kw.get("path_params"),
        "body": kw.get("body"),
        "isBase64Encoded": False,
    }


def expect(resp: dict[str, Any], status: int, label: str) -> dict[str, Any]:
    ok = resp["statusCode"] == status
    print(f"{'PASS' if ok else 'FAIL'}  {label} -> {resp['statusCode']}")
    if not ok:
        raise SystemExit(f"      body: {resp['body']}")
    parsed: dict[str, Any] = json.loads(resp["body"])
    return parsed


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    url = ap.parse_args().url

    for attempt in range(1, 21):  # container may still be starting
        try:
            invoke(url, event("GET", "/health"))
            break
        except (OSError, SystemExit):
            if attempt == 20:
                sys.exit("FAIL  container never became ready")
            time.sleep(1)

    expect(invoke(url, event("GET", "/health")), 200, "GET /health")
    body = json.dumps({"name": "rie", "points": make_points(200, seed=3)})
    created = expect(invoke(url, event("POST", "/activities", body=body)), 201, "POST /activities")
    got = expect(
        invoke(url, event("GET", "/activities/{id}", path_params={"id": created["id"]})),
        200,
        "GET /activities/{id}",
    )
    assert got["analysis"] == created["analysis"], "stored analysis differs from POST response"
    page = expect(
        invoke(url, event("GET", "/activities", query={"limit": "5"})), 200, "GET /activities"
    )
    assert any(i["id"] == created["id"] for i in page["items"]), "new activity missing from list"
    expect(invoke(url, event("POST", "/activities", body="nope")), 400, "POST invalid JSON")
    print("RIE CHECK PASSED")


if __name__ == "__main__":
    main()

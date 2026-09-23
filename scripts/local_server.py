"""Run the API locally with in-memory mocked AWS (moto). No Docker, no AWS credentials.

    python -m scripts.local_server [--port 8000]

Serves the same routes as the deployed API (without the /prod stage prefix) and also emulates the
Lambda Runtime Interface Emulator invocation endpoint, so `scripts.rie_check` can run against it.
Data lives in memory and is lost when the process exits."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from moto import mock_aws
from tests.support import FakeContext, create_resources

RIE_PATH = "/2015-03-31/functions/function/invocations"
_ID_ROUTE = re.compile(r"^/activities/([^/]+)$")


def to_event(method: str, raw_path: str, headers: dict[str, str], body: bytes) -> dict[str, Any]:
    parsed = urlparse(raw_path)
    path = parsed.path.rstrip("/") or "/"
    match = _ID_ROUTE.match(path)
    return {
        "httpMethod": method,
        "resource": "/activities/{id}" if match else path,
        "path": path,
        "headers": headers,
        "queryStringParameters": dict(parse_qsl(parsed.query)) or None,
        "pathParameters": {"id": match.group(1)} if match else None,
        "body": body.decode() if body else None,
        "isBase64Encoded": False,
    }


class Handler(BaseHTTPRequestHandler):
    def _serve(self) -> None:
        from trailstat.handler import lambda_handler

        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.command == "POST" and self.path == RIE_PATH:
            result = lambda_handler(json.loads(body), FakeContext())
            out, status, headers = json.dumps(result).encode(), 200, {}
        else:
            event = to_event(self.command, self.path, dict(self.headers.items()), body)
            result = lambda_handler(event, FakeContext())
            out, status, headers = result["body"].encode(), result["statusCode"], result["headers"]
        self.send_response(status)
        for k, v in {"Content-Type": "application/json", **headers}.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _serve

    def log_message(self, format: str, *args: Any) -> None:
        if os.environ.get("LOCAL_SERVER_VERBOSE"):
            super().log_message(format, *args)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    os.environ.update(
        AWS_ACCESS_KEY_ID="local",
        AWS_SECRET_ACCESS_KEY="local",
        AWS_DEFAULT_REGION="us-east-1",
        BUCKET_NAME="local-bucket",
        TABLE_NAME="local-activities",
    )
    with mock_aws():
        create_resources("local-bucket", "local-activities")
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
        print(f"trailstat local server (mocked AWS) on http://127.0.0.1:{args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nbye")


if __name__ == "__main__":
    main()

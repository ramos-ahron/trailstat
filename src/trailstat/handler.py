"""AWS Lambda entry point for API Gateway (REST API, Lambda proxy integration)."""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from trailstat import __version__, storage
from trailstat.analysis import DEFAULT_MAX_HR, analyze, clean_points
from trailstat.errors import ApiError
from trailstat.models import ParsedActivity
from trailstat.parsing import parse_gpx, parse_json

logger = logging.getLogger("trailstat")
logger.setLevel(logging.INFO)

MAX_BODY_BYTES = 5 * 1024 * 1024
DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE = 20, 100
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_JSON_TYPES = {"application/json"}
_GPX_TYPES = {"application/gpx+xml", "application/xml", "text/xml"}

Event = dict[str, Any]
Response = dict[str, Any]
_HEADERS = {"Content-Type": "application/json", "X-Content-Type-Options": "nosniff"}


def _response(status: int, body: Any, extra_headers: dict[str, str] | None = None) -> Response:
    return {
        "statusCode": status,
        "headers": {**_HEADERS, **(extra_headers or {})},
        "body": json.dumps(body, separators=(",", ":")),
    }


def _error(status: int, code: str, message: str, request_id: str | None) -> Response:
    err: dict[str, Any] = {"code": code, "message": message}
    if request_id:
        err["request_id"] = request_id
    return _response(status, {"error": err})


def _header(event: Event, name: str) -> str:
    for k, v in (event.get("headers") or {}).items():
        if k.lower() == name:
            return str(v)
    return ""


def _query_int(event: Event, name: str, default: int | None, lo: int, hi: int) -> int | None:
    raw = (event.get("queryStringParameters") or {}).get(name)
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        value = lo - 1
    if not lo <= value <= hi:
        raise ApiError(400, "invalid_query", f"{name} must be an integer between {lo} and {hi}")
    return value


def _read_body(event: Event) -> bytes:
    body = event.get("body")
    if not body:
        raise ApiError(400, "empty_body", "Request body is required")
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(body, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError(400, "invalid_body", "Body is not valid base64") from None
    else:
        raw = str(body).encode()
    if len(raw) > MAX_BODY_BYTES:
        raise ApiError(413, "payload_too_large", f"Body must be at most {MAX_BODY_BYTES} bytes")
    return raw


def _health(event: Event) -> Response:
    return _response(200, {"status": "ok", "version": __version__})


def _create_activity(event: Event) -> Response:
    content_type = _header(event, "content-type").split(";")[0].strip().lower()
    if content_type in _JSON_TYPES:
        fmt, ext, parse = "json", "json", parse_json
    elif content_type in _GPX_TYPES:
        fmt, ext, parse = "gpx", "gpx", parse_gpx
    else:
        raise ApiError(
            415,
            "unsupported_media_type",
            "Content-Type must be application/json or application/gpx+xml",
        )
    query_max_hr = _query_int(event, "max_hr", None, 100, 250)  # cheap checks before parsing
    raw = _read_body(event)
    parsed: ParsedActivity = parse(raw)
    max_hr = query_max_hr or parsed.max_hr or DEFAULT_MAX_HR

    points, dropped = clean_points(parsed.points)
    analysis = analyze(points, max_hr=max_hr, duplicates_dropped=dropped)

    activity_id = str(uuid.uuid4())
    raw_key = f"raw/{activity_id}.{ext}"
    item = {
        "id": activity_id,
        "created_at": datetime.now(UTC).isoformat(timespec="microseconds"),
        "name": parsed.name,
        "source_format": fmt,
        "raw_key": raw_key,
        "analysis": analysis,
    }
    storage.put_raw(raw_key, raw, content_type)
    storage.save_activity(item)
    return _response(
        201,
        {
            "id": activity_id,
            "created_at": item["created_at"],
            "name": parsed.name,
            "source_format": fmt,
            "raw_object_key": raw_key,
            "analysis": analysis,
        },
    )


def _get_activity(event: Event) -> Response:
    activity_id = (event.get("pathParameters") or {}).get("id", "")
    if not _UUID_RE.match(activity_id):
        raise ApiError(400, "invalid_id", "id must be a UUID")
    found = storage.get_activity(activity_id)
    if found is None:
        raise ApiError(404, "not_found", "Activity not found")
    return _response(200, found)


def _list_activities(event: Event) -> Response:
    limit = _query_int(event, "limit", DEFAULT_PAGE_SIZE, 1, MAX_PAGE_SIZE) or DEFAULT_PAGE_SIZE
    cursor = (event.get("queryStringParameters") or {}).get("cursor")
    items, next_cursor = storage.list_activities(limit, cursor)
    return _response(200, {"items": items, "next_cursor": next_cursor})


_ROUTES: dict[str, dict[str, Callable[[Event], Response]]] = {
    "/health": {"GET": _health},
    "/activities": {"POST": _create_activity, "GET": _list_activities},
    "/activities/{id}": {"GET": _get_activity},
}


def _route(event: Event) -> Response:
    resource = event.get("resource")
    if resource not in _ROUTES:  # fallback when `resource` is absent or a catch-all
        resource = (event.get("path") or "").rstrip("/") or "/"
        if resource.startswith("/activities/") and resource.count("/") == 2:
            event["pathParameters"] = {"id": resource.rsplit("/", 1)[1]}
            resource = "/activities/{id}"
    methods = _ROUTES.get(resource)
    if methods is None:
        raise ApiError(404, "not_found", "Route not found")
    method = str(event.get("httpMethod", "")).upper()
    handler = methods.get(method)
    if handler is None:
        raise ApiError(405, "method_not_allowed", f"{method} is not allowed on this route")
    return handler(event)


def lambda_handler(event: Event, context: Any) -> Response:
    started = time.perf_counter()
    request_id = getattr(context, "aws_request_id", None)
    try:
        response = _route(event)
    except ApiError as exc:
        response = _error(exc.status, exc.code, exc.message, request_id)
    except Exception:  # never leak internals; full traceback goes to CloudWatch only
        logger.exception("unhandled error")
        response = _error(500, "internal_error", "Internal server error", request_id)
    logger.info(
        json.dumps(
            {
                "msg": "request",
                "method": event.get("httpMethod"),
                "resource": event.get("resource") or event.get("path"),
                "status": response["statusCode"],
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                "request_id": request_id,
            }
        )
    )
    return response

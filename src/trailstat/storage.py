"""S3 / DynamoDB access. Clients are created lazily and cached across warm invocations."""

from __future__ import annotations

import base64
import binascii
import json
import os
from decimal import Decimal
from functools import lru_cache
from typing import Any

import boto3
from botocore.config import Config

from trailstat.errors import ApiError

GSI_NAME = "by-created-at"
GSI_PK_VALUE = "ACTIVITY"
_CONFIG = Config(connect_timeout=2, read_timeout=5, retries={"max_attempts": 2, "mode": "standard"})


@lru_cache(maxsize=1)
def _s3() -> Any:
    return boto3.client("s3", config=_CONFIG)


@lru_cache(maxsize=1)
def _table() -> Any:
    return boto3.resource("dynamodb", config=_CONFIG).Table(os.environ["TABLE_NAME"])


def reset_clients() -> None:
    """Drop cached clients (used by tests so each test binds to its own mocked AWS)."""
    _s3.cache_clear()
    _table.cache_clear()


def put_raw(key: str, body: bytes, content_type: str) -> None:
    _s3().put_object(Bucket=os.environ["BUCKET_NAME"], Key=key, Body=body, ContentType=content_type)


def save_activity(item: dict[str, Any]) -> None:
    """Write one analysis. `item` holds JSON-serialisable values; floats become Decimals."""
    row = {
        "id": item["id"],
        "gsi_pk": GSI_PK_VALUE,
        "created_at": item["created_at"],
        "source_format": item["source_format"],
        "raw_key": item["raw_key"],
        "distance_m": Decimal(str(item["analysis"]["distance_m"])),
        "moving_time_s": Decimal(str(item["analysis"]["moving_time_s"])),
        "analysis_json": json.dumps(item["analysis"], separators=(",", ":")),
    }
    if item.get("name"):
        row["name"] = item["name"]
    _table().put_item(Item=row, ConditionExpression="attribute_not_exists(id)")


def get_activity(activity_id: str) -> dict[str, Any] | None:
    row = _table().get_item(Key={"id": activity_id}).get("Item")
    if row is None:
        return None
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "name": row.get("name"),
        "source_format": row["source_format"],
        "raw_object_key": row["raw_key"],
        "analysis": json.loads(row["analysis_json"]),
    }


def encode_cursor(key: dict[str, Any]) -> str:
    raw = json.dumps(key, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> dict[str, str]:
    bad = ApiError(400, "invalid_cursor", "cursor is not valid")
    try:
        key = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (binascii.Error, ValueError):
        raise bad from None
    if (
        not isinstance(key, dict)
        or set(key) != {"id", "gsi_pk", "created_at"}
        or not all(isinstance(v, str) for v in key.values())
        or key["gsi_pk"] != GSI_PK_VALUE
    ):
        raise bad
    return {k: str(v) for k, v in key.items()}


def list_activities(limit: int, cursor: str | None) -> tuple[list[dict[str, Any]], str | None]:
    """Newest-first page of summaries plus an opaque cursor for the next page (or None)."""
    kwargs: dict[str, Any] = {
        "IndexName": GSI_NAME,
        "KeyConditionExpression": "gsi_pk = :pk",
        "ExpressionAttributeValues": {":pk": GSI_PK_VALUE},
        "ScanIndexForward": False,
        "Limit": limit,
    }
    if cursor:
        kwargs["ExclusiveStartKey"] = decode_cursor(cursor)
    resp = _table().query(**kwargs)
    items = [
        {
            "id": r["id"],
            "created_at": r["created_at"],
            "name": r.get("name"),
            "source_format": r["source_format"],
            "distance_m": float(r["distance_m"]),
            "moving_time_s": float(r["moving_time_s"]),
        }
        for r in resp.get("Items", [])
    ]
    last = resp.get("LastEvaluatedKey")
    return items, encode_cursor(last) if last else None

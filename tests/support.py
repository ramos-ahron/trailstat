"""Shared helpers: AWS resource creation (mirrors template.yaml) and API Gateway event builder."""

from __future__ import annotations

import base64
import json
from typing import Any

import boto3

from trailstat.storage import GSI_NAME

REGION = "us-east-1"


def create_resources(bucket: str, table: str) -> None:
    """Create the S3 bucket and DynamoDB table with the same schema as template.yaml."""
    boto3.client("s3", region_name=REGION).create_bucket(Bucket=bucket)
    boto3.client("dynamodb", region_name=REGION).create_table(
        TableName=table,
        BillingMode="PAY_PER_REQUEST",
        AttributeDefinitions=[
            {"AttributeName": "id", "AttributeType": "S"},
            {"AttributeName": "gsi_pk", "AttributeType": "S"},
            {"AttributeName": "created_at", "AttributeType": "S"},
        ],
        KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
        GlobalSecondaryIndexes=[
            {
                "IndexName": GSI_NAME,
                "KeySchema": [
                    {"AttributeName": "gsi_pk", "KeyType": "HASH"},
                    {"AttributeName": "created_at", "KeyType": "RANGE"},
                ],
                "Projection": {
                    "ProjectionType": "INCLUDE",
                    "NonKeyAttributes": ["name", "source_format", "distance_m", "moving_time_s"],
                },
            }
        ],
    )


class FakeContext:
    aws_request_id = "test-request-id"


def make_event(
    method: str,
    resource: str,
    *,
    body: bytes | str | None = None,
    content_type: str | None = None,
    query: dict[str, str] | None = None,
    path_params: dict[str, str] | None = None,
    base64_body: bool = False,
    path: str | None = None,
) -> dict[str, Any]:
    """Build an API Gateway REST (v1 proxy) event."""
    headers = {"Content-Type": content_type} if content_type else {}
    raw: bytes | str | None = body
    if body is not None and base64_body:
        raw = base64.b64encode(body if isinstance(body, bytes) else body.encode()).decode()
    elif isinstance(body, bytes):
        raw = body.decode()
    event: dict[str, Any] = {
        "httpMethod": method,
        "resource": resource,
        "path": path or resource,
        "headers": headers,
        "queryStringParameters": query,
        "pathParameters": path_params,
        "body": raw,
        "isBase64Encoded": base64_body,
    }
    return event


def parse_body(response: dict[str, Any]) -> Any:
    return json.loads(response["body"])

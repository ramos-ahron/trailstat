from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import boto3
import pytest
from moto import mock_aws

from tests.support import REGION, FakeContext, create_resources, make_event, parse_body
from trailstat import storage
from trailstat.handler import lambda_handler

BUCKET = "test-raw-bucket"
TABLE = "test-activities"


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Mocked S3 + DynamoDB with fake credentials. Nothing here can reach real AWS."""
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    monkeypatch.setenv("BUCKET_NAME", BUCKET)
    monkeypatch.setenv("TABLE_NAME", TABLE)
    monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
    with mock_aws():
        storage.reset_clients()
        create_resources(BUCKET, TABLE)
        yield
        storage.reset_clients()


Invoke = Callable[[dict[str, Any]], tuple[int, Any]]


@pytest.fixture
def invoke(aws: None) -> Invoke:
    def _invoke(event: dict[str, Any]) -> tuple[int, Any]:
        resp = lambda_handler(event, FakeContext())
        return resp["statusCode"], parse_body(resp)

    return _invoke


@pytest.fixture
def s3(aws: None) -> Any:
    return boto3.client("s3", region_name=REGION)


@pytest.fixture
def post_json(invoke: Invoke) -> Callable[[bytes], tuple[int, Any]]:
    def _post(body: bytes) -> tuple[int, Any]:
        return invoke(make_event("POST", "/activities", body=body, content_type="application/json"))

    return _post

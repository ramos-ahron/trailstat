"""Static checks on template.yaml: security/cost posture and agreement with the moto test schema."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import boto3
import pytest
import yaml

from tests.conftest import TABLE
from trailstat.storage import GSI_NAME

TEMPLATE = Path(__file__).resolve().parent.parent / "template.yaml"


class _CfnLoader(yaml.SafeLoader):
    """SafeLoader that turns CloudFormation short-form tags (!Ref, !Sub ...) into plain dicts."""


def _tag(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        assert isinstance(node, yaml.MappingNode)
        value = loader.construct_mapping(node, deep=True)
    return {suffix: value}


_CfnLoader.add_multi_constructor("!", _tag)


@pytest.fixture(scope="module")
def resources() -> dict[str, dict[str, Any]]:
    doc = yaml.load(TEMPLATE.read_text(), Loader=_CfnLoader)
    res: dict[str, dict[str, Any]] = doc["Resources"]
    return res


def _of_type(resources: dict[str, dict[str, Any]], rtype: str) -> list[dict[str, Any]]:
    return [r["Properties"] for r in resources.values() if r["Type"] == rtype]


def test_only_expected_resource_types(resources: dict[str, dict[str, Any]]) -> None:
    assert {r["Type"] for r in resources.values()} == {
        "AWS::S3::Bucket",
        "AWS::S3::BucketPolicy",
        "AWS::DynamoDB::Table",
        "AWS::Logs::LogGroup",
        "AWS::IAM::Role",
        "AWS::Serverless::Function",
        "AWS::Serverless::Api",
    }


def test_bucket_is_private_and_encrypted(resources: dict[str, dict[str, Any]]) -> None:
    (bucket,) = _of_type(resources, "AWS::S3::Bucket")
    assert all(bucket["PublicAccessBlockConfiguration"].values())
    rule = bucket["BucketEncryption"]["ServerSideEncryptionConfiguration"][0]
    assert rule["ServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"
    assert any(r["Status"] == "Enabled" for r in bucket["LifecycleConfiguration"]["Rules"])
    (policy,) = _of_type(resources, "AWS::S3::BucketPolicy")
    stmt = policy["PolicyDocument"]["Statement"][0]
    assert stmt["Effect"] == "Deny"
    assert stmt["Condition"]["Bool"]["aws:SecureTransport"] == "false"


def test_table_is_on_demand(resources: dict[str, dict[str, Any]]) -> None:
    (table,) = _of_type(resources, "AWS::DynamoDB::Table")
    assert table["BillingMode"] == "PAY_PER_REQUEST"
    assert "ProvisionedThroughput" not in table
    assert "ProvisionedThroughput" not in table["GlobalSecondaryIndexes"][0]


def test_log_retention_is_seven_days(resources: dict[str, dict[str, Any]]) -> None:
    (group,) = _of_type(resources, "AWS::Logs::LogGroup")
    assert group["RetentionInDays"] == 7


def test_function_is_a_container_image_with_its_own_role(
    resources: dict[str, dict[str, Any]],
) -> None:
    (fn,) = _of_type(resources, "AWS::Serverless::Function")
    assert fn["PackageType"] == "Image"
    assert "Role" in fn  # SAM would otherwise attach the broad AWSLambdaBasicExecutionRole
    assert set(fn["Environment"]["Variables"]) == {"BUCKET_NAME", "TABLE_NAME"}
    routes = {(e["Properties"]["Method"], e["Properties"]["Path"]) for e in fn["Events"].values()}
    assert routes == {
        ("GET", "/health"),
        ("POST", "/activities"),
        ("GET", "/activities"),
        ("GET", "/activities/{id}"),
    }


def test_iam_policy_has_no_wildcards(resources: dict[str, dict[str, Any]]) -> None:
    (role,) = _of_type(resources, "AWS::IAM::Role")
    statements = role["Policies"][0]["PolicyDocument"]["Statement"]
    assert statements
    for s in statements:
        actions = s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
        assert all("*" not in a for a in actions), s
        assert s["Resource"] != "*", s
        assert s["Effect"] == "Allow"


def test_api_is_throttled(resources: dict[str, dict[str, Any]]) -> None:
    """Throttling is always on, and no allowed parameter value can raise it past the cost cap."""
    doc = yaml.load(TEMPLATE.read_text(), Loader=_CfnLoader)
    (api,) = _of_type(resources, "AWS::Serverless::Api")
    settings = api["MethodSettings"][0]
    for setting, cap in (("ThrottlingRateLimit", 100), ("ThrottlingBurstLimit", 200)):
        param = doc["Parameters"][settings[setting]["Ref"]]
        assert param["Type"] == "Number"
        assert 0 < param["MinValue"] <= param["Default"] <= param["MaxValue"] <= cap


def test_moto_test_schema_matches_template(aws: None, resources: dict[str, dict[str, Any]]) -> None:
    """The table the other tests run against must be the table the template deploys."""
    (table,) = _of_type(resources, "AWS::DynamoDB::Table")
    desc = boto3.client("dynamodb", region_name="us-east-1").describe_table(TableName=TABLE)[
        "Table"
    ]
    tmpl_gsi = table["GlobalSecondaryIndexes"][0]
    assert tmpl_gsi["IndexName"] == GSI_NAME
    assert desc["KeySchema"] == table["KeySchema"]
    gsi = desc["GlobalSecondaryIndexes"][0]
    assert gsi["KeySchema"] == tmpl_gsi["KeySchema"]
    assert gsi["Projection"]["ProjectionType"] == tmpl_gsi["Projection"]["ProjectionType"]
    assert sorted(gsi["Projection"]["NonKeyAttributes"]) == sorted(
        tmpl_gsi["Projection"]["NonKeyAttributes"]
    )
    key = lambda d: d["AttributeName"]  # noqa: E731
    assert sorted(desc["AttributeDefinitions"], key=key) == sorted(
        table["AttributeDefinitions"], key=key
    )

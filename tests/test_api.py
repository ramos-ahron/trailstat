"""API-level tests. S3 and DynamoDB are mocked with moto; every endpoint is exercised."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Any

import pytest

from tests.conftest import BUCKET, Invoke
from tests.factories import gpx_body, json_body, json_points
from tests.support import FakeContext, make_event
from trailstat import storage
from trailstat.handler import lambda_handler

PostJson = Callable[[bytes], tuple[int, Any]]


# ---- GET /health ------------------------------------------------------------------------


def test_health(invoke: Invoke) -> None:
    status, body = invoke(make_event("GET", "/health"))
    assert status == 200
    assert body["status"] == "ok"


def test_response_headers() -> None:
    resp = lambda_handler(make_event("GET", "/health"), FakeContext())
    assert resp["headers"]["Content-Type"] == "application/json"
    assert resp["headers"]["X-Content-Type-Options"] == "nosniff"


# ---- POST /activities -------------------------------------------------------------------


def test_post_json_stores_raw_file_and_result_and_returns_analysis(
    post_json: PostJson, s3: Any, invoke: Invoke
) -> None:
    payload = json_body(with_hr=[150, 155, 160], with_ele=True)
    status, body = post_json(payload)
    assert status == 201
    assert body["source_format"] == "json"
    assert body["name"] == "Morning run"
    a = body["analysis"]
    assert a["distance_m"] == pytest.approx(2500.0, abs=0.01)
    assert a["moving_time_s"] == 500.0
    assert a["avg_pace_s_per_km"] == pytest.approx(200.0)
    assert [s["km"] for s in a["splits"]] == [1, 2, 3]
    # ele 100..105 (+1 m per point), 2 m threshold: +2 at 102, +2 at 104, trailing +1 ignored
    assert a["elevation"] == {"gain_m": 4.0, "loss_m": 0.0}
    assert a["heart_rate"]["max_bpm"] == 160

    # raw upload is in S3, byte-for-byte
    obj = s3.get_object(Bucket=BUCKET, Key=body["raw_object_key"])
    assert obj["Body"].read() == payload
    assert body["raw_object_key"] == f"raw/{body['id']}.json"

    # the stored result is what GET returns
    status, fetched = invoke(make_event("GET", "/activities/{id}", path_params={"id": body["id"]}))
    assert status == 200
    assert fetched["analysis"] == a


def test_post_gpx_with_heart_rate(invoke: Invoke, s3: Any) -> None:
    status, body = invoke(
        make_event("POST", "/activities", body=gpx_body(), content_type="application/gpx+xml")
    )
    assert status == 201
    assert body["source_format"] == "gpx"
    assert body["name"] == "GPX ride"
    assert body["analysis"]["heart_rate"]["avg_bpm"] == 142.5
    assert s3.get_object(Bucket=BUCKET, Key=body["raw_object_key"])["Body"].read() == gpx_body()


def test_post_content_type_with_charset_and_base64_body(invoke: Invoke) -> None:
    status, body = invoke(
        make_event(
            "POST",
            "/activities",
            body=json_body(),
            content_type="Application/JSON; charset=utf-8",
            base64_body=True,
        )
    )
    assert status == 201
    assert body["analysis"]["point_count"] == 6


def test_post_max_hr_query_parameter_changes_zones(invoke: Invoke) -> None:
    body = json_body(with_hr=[150])  # constant 150 bpm
    zone_of: dict[int, int] = {}
    for max_hr in (200, 160):
        _, resp = invoke(
            make_event(
                "POST",
                "/activities",
                body=body,
                content_type="application/json",
                query={"max_hr": str(max_hr)},
            )
        )
        hr = resp["analysis"]["heart_rate"]
        assert hr["max_hr_used"] == max_hr
        zone_of[max_hr] = next(z["zone"] for z in hr["zones"] if z["seconds"] > 0)
    assert zone_of == {200: 3, 160: 5}  # 75 % -> Z3, 93.75 % -> Z5


def test_post_edge_duplicate_timestamps_returns_201_and_reports_drops(post_json: PostJson) -> None:
    pts = json_points(4)
    pts.insert(2, dict(pts[1]))  # exact duplicate of points[1]
    status, body = post_json(json.dumps(pts).encode())
    assert status == 201
    assert body["analysis"]["duplicate_points_dropped"] == 1
    assert body["analysis"]["point_count"] == 4


def test_post_edge_missing_hr_returns_null_heart_rate(post_json: PostJson) -> None:
    status, body = post_json(json_body())
    assert status == 201
    assert body["analysis"]["heart_rate"] is None


def test_post_edge_empty_track_is_422_and_nothing_is_stored(
    post_json: PostJson, s3: Any, invoke: Invoke
) -> None:
    status, body = post_json(json.dumps({"points": []}).encode())
    assert status == 422
    assert body["error"]["code"] == "empty_track"
    assert s3.list_objects_v2(Bucket=BUCKET).get("KeyCount", 0) == 0
    assert invoke(make_event("GET", "/activities"))[1]["items"] == []


@pytest.mark.parametrize(
    ("event_kwargs", "status", "code"),
    [
        ({"body": b"nope", "content_type": "application/json"}, 400, "invalid_json"),
        ({"body": b"<gpx", "content_type": "application/gpx+xml"}, 400, "invalid_gpx"),
        ({"body": None, "content_type": "application/json"}, 400, "empty_body"),
        ({"body": "{}", "content_type": "text/plain"}, 415, "unsupported_media_type"),
        ({"body": "{}", "content_type": None}, 415, "unsupported_media_type"),
        (
            {
                "body": b"@@@",
                "content_type": "application/json",
                "base64_body": False,
                "query": {"max_hr": "abc"},
            },
            400,
            "invalid_query",
        ),
        (
            {"body": b"@@@", "content_type": "application/json", "base64_body": True},
            400,
            "invalid_json",
        ),
        (
            {"body": json_body(), "content_type": "application/json", "query": {"max_hr": "999"}},
            400,
            "invalid_query",
        ),
    ],
)
def test_post_client_errors(
    invoke: Invoke, event_kwargs: dict[str, Any], status: int, code: str
) -> None:
    got_status, body = invoke(make_event("POST", "/activities", **event_kwargs))
    assert (got_status, body["error"]["code"]) == (status, code)


def test_post_invalid_base64_is_400(invoke: Invoke) -> None:
    event = make_event("POST", "/activities", body="!!!", content_type="application/json")
    event["isBase64Encoded"] = True
    assert invoke(event)[0] == 400


def test_post_validation_errors_are_422_with_field_names(post_json: PostJson) -> None:
    pts = json_points(3)
    pts[1]["lat"] = 123
    status, body = post_json(json.dumps(pts).encode())
    assert status == 422
    assert "points[1].lat" in body["error"]["message"]


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        (b'[{"time": 1' + b"0" * 400 + b', "lat": 0, "lon": 0}]', "points[0].time"),
        (b'[{"time": 0, "lat": 1' + b"0" * 400 + b', "lon": 0}]', "points[0].lat"),
        (b'[{"time": 1e15, "lat": 0, "lon": 0}]', "points[0].time"),
    ],
    ids=["huge-int-time", "huge-int-lat", "epoch-past-year-9999"],
)
def test_post_out_of_range_numbers_are_422_not_500(
    post_json: PostJson, body: bytes, fragment: str
) -> None:
    status, resp = post_json(body)
    assert (status, resp["error"]["code"]) == (422, "invalid_activity")
    assert fragment in resp["error"]["message"]


def test_post_out_of_order_is_422(post_json: PostJson) -> None:
    pts = json_points(4)
    pts[2], pts[3] = pts[3], pts[2]
    status, body = post_json(json.dumps(pts).encode())
    assert (status, body["error"]["code"]) == (422, "points_out_of_order")


def test_post_oversized_body_is_413(invoke: Invoke, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("trailstat.handler.MAX_BODY_BYTES", 100)
    status, body = invoke(
        make_event("POST", "/activities", body=json_body(), content_type="application/json")
    )
    assert (status, body["error"]["code"]) == (413, "payload_too_large")


# ---- GET /activities/{id} ---------------------------------------------------------------


def test_get_unknown_id_is_404(invoke: Invoke) -> None:
    status, body = invoke(
        make_event(
            "GET", "/activities/{id}", path_params={"id": "6f1c1b0e-1111-4222-8333-444455556666"}
        )
    )
    assert (status, body["error"]["code"]) == (404, "not_found")


@pytest.mark.parametrize(
    "bad_id", ["abc", "../etc/passwd", "6F1C1B0E-1111-4222-8333-444455556666", ""]
)
def test_get_malformed_id_is_400(invoke: Invoke, bad_id: str) -> None:
    status, body = invoke(make_event("GET", "/activities/{id}", path_params={"id": bad_id}))
    assert (status, body["error"]["code"]) == (400, "invalid_id")


def test_path_fallback_when_resource_missing(post_json: PostJson, invoke: Invoke) -> None:
    _, created = post_json(json_body())
    event = make_event("GET", "/unknown", path=f"/activities/{created['id']}/")
    event["resource"] = None
    status, body = invoke(event)
    assert status == 200
    assert body["id"] == created["id"]


# ---- GET /activities --------------------------------------------------------------------


def test_list_is_newest_first_and_paginates_without_gaps_or_repeats(
    post_json: PostJson, invoke: Invoke
) -> None:
    created = [post_json(json_body())[1]["id"] for _ in range(5)]

    seen: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        query = {"limit": "2", **({"cursor": cursor} if cursor else {})}
        status, page = invoke(make_event("GET", "/activities", query=query))
        assert status == 200
        assert len(page["items"]) <= 2
        seen += [i["id"] for i in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert pages == 3
    assert seen == list(reversed(created))
    item = page["items"][0]
    assert set(item) == {"id", "created_at", "name", "source_format", "distance_m", "moving_time_s"}
    assert item["distance_m"] == pytest.approx(2500.0, abs=0.01)


def test_list_default_page_and_empty(invoke: Invoke) -> None:
    status, body = invoke(make_event("GET", "/activities"))
    assert (status, body) == (200, {"items": [], "next_cursor": None})


@pytest.mark.parametrize("limit", ["0", "101", "abc", "-1"])
def test_list_invalid_limit_is_400(invoke: Invoke, limit: str) -> None:
    status, body = invoke(make_event("GET", "/activities", query={"limit": limit}))
    assert (status, body["error"]["code"]) == (400, "invalid_query")


@pytest.mark.parametrize(
    "cursor",
    [
        "%%%",
        base64.urlsafe_b64encode(b'{"id":"x"}').decode(),
        base64.urlsafe_b64encode(b'{"id":"x","gsi_pk":"OTHER","created_at":"y"}').decode(),
        base64.urlsafe_b64encode(b"[1,2]").decode(),
    ],
)
def test_list_tampered_cursor_is_400(invoke: Invoke, cursor: str) -> None:
    status, body = invoke(make_event("GET", "/activities", query={"cursor": cursor}))
    assert (status, body["error"]["code"]) == (400, "invalid_cursor")


# ---- routing & failure handling ---------------------------------------------------------


def test_unknown_route_404_and_wrong_method_405(invoke: Invoke) -> None:
    assert invoke(make_event("GET", "/nope"))[0] == 404
    status, body = invoke(make_event("DELETE", "/activities"))
    assert (status, body["error"]["code"]) == (405, "method_not_allowed")
    assert invoke(make_event("POST", "/health"))[0] == 405


def test_internal_errors_do_not_leak_details(
    post_json: PostJson, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_: Any, **__: Any) -> None:
        raise RuntimeError("secret-internal-detail /var/task/handler.py")

    monkeypatch.setattr(storage, "put_raw", boom)
    resp = lambda_handler(
        make_event("POST", "/activities", body=json_body(), content_type="application/json"),
        FakeContext(),
    )
    assert resp["statusCode"] == 500
    text = resp["body"]
    assert "secret-internal-detail" not in text
    assert "Traceback" not in text
    err = json.loads(text)["error"]
    assert err == {
        "code": "internal_error",
        "message": "Internal server error",
        "request_id": "test-request-id",
    }


def test_aws_failure_is_a_generic_500(post_json: PostJson, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BUCKET_NAME", "bucket-that-does-not-exist")
    status, body = post_json(json_body())
    assert status == 500
    assert "NoSuchBucket" not in json.dumps(body)

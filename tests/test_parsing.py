import json
from typing import Any

import pytest

from tests.factories import T0, gpx_body, json_body, json_points
from trailstat import parsing
from trailstat.errors import ApiError
from trailstat.parsing import parse_gpx, parse_json


def _err(fn: Any, body: bytes) -> ApiError:
    with pytest.raises(ApiError) as e:
        fn(body)
    return e.value


def test_json_object_form_with_name_and_max_hr() -> None:
    body = json.dumps({"name": " Run ", "max_hr": 185, "points": json_points(3)}).encode()
    parsed = parse_json(body)
    assert (parsed.name, parsed.max_hr, len(parsed.points)) == ("Run", 185, 3)
    assert parsed.points[0].t == T0


def test_json_bare_array_and_epoch_times() -> None:
    body = json.dumps([{"time": T0, "lat": 1, "lon": 2}, {"time": T0 + 5, "lat": 1, "lon": 2.1}])
    parsed = parse_json(body.encode())
    assert parsed.name is None
    assert [p.t for p in parsed.points] == [T0, T0 + 5]


def test_json_naive_timestamp_is_utc() -> None:
    body = json.dumps([{"time": "2023-11-14T22:13:20", "lat": 0, "lon": 0}]).encode()
    assert parse_json(body).points[0].t == T0


def test_json_hr_and_elevation_are_read() -> None:
    parsed = parse_json(json_body(n=2, with_hr=[150, 151], with_ele=True))
    assert [p.hr for p in parsed.points] == [150, 151]
    assert [p.ele for p in parsed.points] == [100.0, 101.0]


@pytest.mark.parametrize(
    ("mutation", "fragment"),
    [
        ({"lat": 91}, "points[0].lat"),
        ({"lat": "1"}, "points[0].lat"),
        ({"lon": -181}, "points[0].lon"),
        ({"lat": True}, "points[0].lat"),
        ({"lat": float("nan")}, "points[0].lat"),
        ({"time": "yesterday"}, "points[0].time"),
        ({"time": None}, "points[0].time"),
        ({"time": -5}, "points[0].time"),
        ({"hr": 10}, "points[0].hr"),
        ({"hr": 300}, "points[0].hr"),
        ({"hr": 140.5}, "points[0].hr"),
        ({"ele": "high"}, "points[0].ele"),
        # Values that used to crash later (OverflowError) instead of failing validation.
        ({"lat": 10**400}, "points[0].lat"),
        ({"time": 10**400}, "points[0].time"),
        ({"time": 1e15}, "points[0].time"),
        ({"time": "1969-12-31T23:59:59Z"}, "points[0].time"),
    ],
)
def test_json_invalid_point_fields_give_422_naming_the_field(
    mutation: dict[str, Any], fragment: str
) -> None:
    pts = json_points(2)
    pts[0].update(mutation)
    err = _err(parse_json, json.dumps(pts).encode())
    assert err.status == 422
    assert fragment in err.message


@pytest.mark.parametrize(
    "body",
    [b"", b"not json", b"123", b'"text"', b"{"],
)
def test_json_malformed_bodies_give_400(body: bytes) -> None:
    assert _err(parse_json, body).status == 400


@pytest.mark.parametrize(
    "doc",
    [
        {"points": "nope"},
        {},
        {"points": [1]},
        {"points": [], "name": 5},
        {"points": [], "max_hr": 50},
    ],
)
def test_json_structural_errors_give_422(doc: Any) -> None:
    assert _err(parse_json, json.dumps(doc).encode()).status == 422


def test_json_too_many_points(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parsing, "MAX_POINTS", 2)
    err = _err(parse_json, json_body(n=3))
    assert (err.status, err.code) == (422, "too_many_points")


def test_gpx_with_heart_rate_extension() -> None:
    parsed = parse_gpx(gpx_body(n=3))
    assert parsed.name == "GPX ride"
    assert [p.hr for p in parsed.points] == [140, 141, 142]
    assert [p.ele for p in parsed.points] == [100.0, 101.0, 102.0]
    assert parsed.points[1].t == T0 + 100
    assert parsed.points[0].lat == 0.0


def test_gpx_without_hr() -> None:
    assert all(p.hr is None for p in parse_gpx(gpx_body(n=3, hr=False)).points)


def test_gpx_point_without_time_is_rejected() -> None:
    body = b'<gpx><trk><trkseg><trkpt lat="1" lon="2"><ele>3</ele></trkpt></trkseg></trk></gpx>'
    err = _err(parse_gpx, body)
    assert err.status == 422
    assert "points[0].time" in err.message


def test_gpx_bad_numbers_and_hr() -> None:
    assert (
        "lat"
        in _err(
            parse_gpx,
            b'<gpx><trkpt lat="abc" lon="2"><time>2023-01-01T00:00:00Z</time></trkpt></gpx>',
        ).message
    )
    assert (
        "hr"
        in _err(
            parse_gpx,
            b'<gpx><trkpt lat="1" lon="2"><time>2023-01-01T00:00:00Z</time>'
            b"<extensions><hr>fast</hr></extensions></trkpt></gpx>",
        ).message
    )


def test_gpx_not_xml_or_wrong_root() -> None:
    assert _err(parse_gpx, b"<gpx").status == 400
    assert _err(parse_gpx, b"<kml></kml>").code == "invalid_gpx"


def test_gpx_entity_expansion_is_rejected() -> None:
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY a "aaaaaaaaaa">'
        b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]><gpx><trk><name>&b;</name></trk></gpx>'
    )
    err = _err(parse_gpx, bomb)
    assert (err.status, err.code) == (400, "invalid_gpx")


def test_gpx_name_too_long() -> None:
    body = f"<gpx><trk><name>{'x' * 101}</name></trk></gpx>".encode()
    assert _err(parse_gpx, body).status == 422

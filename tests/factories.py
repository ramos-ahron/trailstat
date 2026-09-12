"""Test data builders. All fixtures are built on the equator so that distances are exact:
on the equator the haversine distance equals R * delta_longitude (radians)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from trailstat.models import Point

# Metres per degree of longitude on the equator = R * pi / 180 = 6371008.8 * 0.0174532925199...
M_PER_DEG = 111_195.0802335329
T0 = 1_700_000_000.0  # 2023-11-14T22:13:20Z


def eq_point(t: float, metres: float, ele: float | None = None, hr: int | None = None) -> Point:
    """A point `metres` east of lon=0 on the equator, `t` seconds after T0."""
    return Point(t=T0 + t, lat=0.0, lon=metres / M_PER_DEG, ele=ele, hr=hr)


def steady_track(
    n: int = 6, step_m: float = 500.0, step_s: float = 100.0, **kw: Any
) -> list[Point]:
    return [eq_point(i * step_s, i * step_m, **kw) for i in range(n)]


def iso(t: float) -> str:
    return datetime.fromtimestamp(T0 + t, tz=UTC).isoformat().replace("+00:00", "Z")


def json_points(
    n: int = 6,
    step_m: float = 500.0,
    step_s: float = 100.0,
    with_hr: Sequence[int] | None = None,
    with_ele: bool = False,
) -> list[dict[str, Any]]:
    out = []
    for i in range(n):
        p: dict[str, Any] = {
            "time": iso(i * step_s),
            "lat": 0.0,
            "lon": i * step_m / M_PER_DEG,
        }
        if with_ele:
            p["ele"] = 100.0 + i
        if with_hr is not None:
            p["hr"] = with_hr[i % len(with_hr)]
        out.append(p)
    return out


def json_body(**kw: Any) -> bytes:
    return json.dumps({"name": "Morning run", "points": json_points(**kw)}).encode()


def gpx_body(n: int = 6, step_m: float = 500.0, step_s: float = 100.0, hr: bool = True) -> bytes:
    pts = []
    for i in range(n):
        ext = (
            f"<extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>{140 + i}</gpxtpx:hr>"
            "</gpxtpx:TrackPointExtension></extensions>"
            if hr
            else ""
        )
        pts.append(
            f'<trkpt lat="0.0" lon="{i * step_m / M_PER_DEG:.8f}"><ele>{100 + i}</ele>'
            f"<time>{iso(i * step_s)}</time>{ext}</trkpt>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1" '
        'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">'
        f"<trk><name>GPX ride</name><trkseg>{''.join(pts)}</trkseg></trk></gpx>"
    ).encode()

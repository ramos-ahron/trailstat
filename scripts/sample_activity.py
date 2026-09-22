"""Deterministic synthetic activities (stdlib only) for smoke tests, RIE checks and load tests."""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta
from typing import Any

M_PER_DEG = 111_195.0802  # metres per degree of latitude (mean Earth radius)
_START = datetime(2024, 6, 1, 7, 0, 0, tzinfo=UTC)


def make_points(
    n: int = 1200, seed: int = 0, with_hr: bool = True, with_ele: bool = True
) -> list[dict[str, Any]]:
    """A wandering ~3 m/s run sampled at 1 Hz, with a slow HR ramp and an elevation random walk."""
    rng = random.Random(seed)
    lat = 51.05 + rng.uniform(-0.02, 0.02)
    lon = -114.07 + rng.uniform(-0.02, 0.02)
    heading = rng.uniform(0, 2 * math.pi)
    ele = 1045.0
    points: list[dict[str, Any]] = []
    for i in range(n):
        speed = 3.0 + 0.5 * math.sin(i / 90) + rng.gauss(0, 0.1)
        heading += rng.gauss(0, 0.04)
        lat += speed * math.cos(heading) / M_PER_DEG
        lon += speed * math.sin(heading) / (M_PER_DEG * math.cos(math.radians(lat)))
        ele += rng.gauss(0, 0.4)
        p: dict[str, Any] = {
            "time": (_START + timedelta(seconds=i)).isoformat().replace("+00:00", "Z"),
            "lat": round(lat, 6),
            "lon": round(lon, 6),
        }
        if with_ele:
            p["ele"] = round(ele, 1)
        if with_hr:
            p["hr"] = int(min(190, 120 + 50 * i / max(n, 1) + rng.gauss(0, 2)))
        points.append(p)
    return points


def make_gpx(n: int = 1200, seed: int = 0) -> str:
    rows = []
    for p in make_points(n, seed):
        rows.append(
            f'<trkpt lat="{p["lat"]}" lon="{p["lon"]}"><ele>{p["ele"]}</ele>'
            f"<time>{p['time']}</time>"
            f"<extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>{p['hr']}</gpxtpx:hr>"
            "</gpxtpx:TrackPointExtension></extensions></trkpt>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1" creator="trailstat-sample" xmlns="http://www.topografix.com/GPX/1/1" '
        'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">'
        f"<trk><name>Sample ride {seed}</name><trkseg>{''.join(rows)}</trkseg></trk></gpx>"
    )

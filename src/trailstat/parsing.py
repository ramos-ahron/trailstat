"""Parse uploaded activities (JSON or GPX) into `Point`s, validating every field."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeET

from trailstat.errors import ApiError
from trailstat.models import ParsedActivity, Point

MAX_POINTS = 50_000
MIN_HR, MAX_HR_SAMPLE = 30, 250
MAX_NAME_LEN = 100
# Accepted timestamp range: the Unix epoch up to the last second datetime can represent.
MAX_EPOCH_S = datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC).timestamp()


def _invalid(message: str) -> ApiError:
    return ApiError(422, "invalid_activity", message)


def _parse_time(value: Any, where: str) -> float:
    if isinstance(value, bool):
        raise _invalid(f"{where}.time must be an ISO-8601 string or epoch seconds")
    if isinstance(value, int | float):
        t = _as_float(value)
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.strip())
        except ValueError:
            raise _invalid(f"{where}.time is not a valid ISO-8601 timestamp") from None
        if dt.tzinfo is None:  # naive timestamps are interpreted as UTC
            dt = dt.replace(tzinfo=UTC)
        t = dt.timestamp()
    else:
        raise _invalid(f"{where}.time is required (ISO-8601 string or epoch seconds)")
    if not 0 <= t <= MAX_EPOCH_S:
        raise _invalid(f"{where}.time must be between 1970-01-01 and 9999-12-31 (UTC)")
    return t


def _as_float(value: int | float) -> float:
    """float(value), mapping integers too large for a float to inf (rejected by range checks)."""
    try:
        return float(value)
    except OverflowError:
        return math.inf


def _number(value: Any, where: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _invalid(f"{where} must be a number between {lo:g} and {hi:g}")
    number = _as_float(value)
    if not math.isfinite(number) or not lo <= number <= hi:
        raise _invalid(f"{where} must be a number between {lo:g} and {hi:g}")
    return number


def build_point(index: int, time: Any, lat: Any, lon: Any, ele: Any, hr: Any) -> Point:
    """Validate raw field values for one sample and build a Point."""
    where = f"points[{index}]"
    t = _parse_time(time, where)
    lat_v = _number(lat, f"{where}.lat", -90, 90)
    lon_v = _number(lon, f"{where}.lon", -180, 180)
    ele_v = None if ele is None else _number(ele, f"{where}.ele", -1000, 20000)
    hr_v: int | None = None
    if hr is not None:
        if isinstance(hr, bool) or not isinstance(hr, int) or not MIN_HR <= hr <= MAX_HR_SAMPLE:
            raise _invalid(f"{where}.hr must be an integer between {MIN_HR} and {MAX_HR_SAMPLE}")
        hr_v = hr
    return Point(t=t, lat=lat_v, lon=lon_v, ele=ele_v, hr=hr_v)


def _clean_name(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _invalid("name must be a string")
    value = value.strip()
    if len(value) > MAX_NAME_LEN:
        raise _invalid(f"name must be at most {MAX_NAME_LEN} characters")
    return value or None


def _clean_max_hr(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 100 <= value <= 250:
        raise _invalid("max_hr must be an integer between 100 and 250")
    return value


def parse_json(body: bytes) -> ParsedActivity:
    """Parse a JSON array of points, or an object ``{"points": [...], "name", "max_hr"}``."""
    try:
        doc = json.loads(body)
    except (ValueError, RecursionError):
        raise ApiError(400, "invalid_json", "Request body is not valid JSON") from None

    name: str | None = None
    max_hr: int | None = None
    if isinstance(doc, list):
        raw_points: Any = doc
    elif isinstance(doc, dict):
        raw_points = doc.get("points")
        name = _clean_name(doc.get("name"))
        max_hr = _clean_max_hr(doc.get("max_hr"))
    else:
        raise ApiError(400, "invalid_json", "Body must be a JSON array or an object with 'points'")

    if not isinstance(raw_points, list):
        raise _invalid("'points' must be an array of {time, lat, lon, ele?, hr?} objects")
    if len(raw_points) > MAX_POINTS:
        raise ApiError(422, "too_many_points", f"At most {MAX_POINTS} points are allowed")

    points: list[Point] = []
    for i, raw in enumerate(raw_points):
        if not isinstance(raw, dict):
            raise _invalid(f"points[{i}] must be an object")
        points.append(
            build_point(
                i, raw.get("time"), raw.get("lat"), raw.get("lon"), raw.get("ele"), raw.get("hr")
            )
        )
    return ParsedActivity(points=points, name=name, max_hr=max_hr)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(el: Element, name: str) -> str | None:
    for child in el:
        if _local(child.tag) == name:
            return (child.text or "").strip() or None
    return None


def _to_float(text: str | None, where: str) -> float | None:
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        raise _invalid(f"{where} is not a number") from None


def parse_gpx(body: bytes) -> ParsedActivity:
    """Parse GPX 1.0/1.1. Heart rate is read from any `<*:hr>` extension element."""
    try:
        root = SafeET.fromstring(body)
    except (ParseError, DefusedXmlException):
        raise ApiError(400, "invalid_gpx", "Request body is not valid GPX/XML") from None
    if _local(root.tag) != "gpx":
        raise ApiError(400, "invalid_gpx", "Root element must be <gpx>")

    name: str | None = None
    points: list[Point] = []
    for el in root.iter():
        tag = _local(el.tag)
        if tag == "trk" and name is None:
            name = _clean_name(_child_text(el, "name"))
        elif tag == "trkpt":
            if len(points) >= MAX_POINTS:
                raise ApiError(422, "too_many_points", f"At most {MAX_POINTS} points are allowed")
            i = len(points)
            where = f"points[{i}]"
            hr_text = next((h.text for h in el.iter() if _local(h.tag) == "hr"), None)
            hr: Any = None
            if hr_text is not None and hr_text.strip():
                try:
                    hr = int(hr_text.strip())
                except ValueError:
                    raise _invalid(f"{where}.hr is not an integer") from None
            points.append(
                build_point(
                    i,
                    _child_text(el, "time"),
                    _to_float(el.get("lat"), f"{where}.lat"),
                    _to_float(el.get("lon"), f"{where}.lon"),
                    _to_float(_child_text(el, "ele"), f"{where}.ele"),
                    hr,
                )
            )
    return ParsedActivity(points=points, name=name)

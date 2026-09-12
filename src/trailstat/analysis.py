"""Activity analysis: pure functions, no I/O.

Definitions (also documented in the README):
* distance        sum of haversine distances between consecutive points (all segments).
* elapsed time    last timestamp - first timestamp.
* moving time     sum of segment durations whose speed is >= MOVING_SPEED_MPS.
* avg speed/pace  total distance / moving time (None when moving time is zero).
* elevation       gain/loss with a hysteresis threshold; None if < 2 points carry elevation.
* splits          per full kilometre of distance; split time is the *moving* time spent in it.
                  A trailing partial split (> 1 m) is included and flagged ``partial``.
* HR zones        time-weighted: each segment is assigned to the zone of the mean of its end
                  HRs (or the one available HR). Segments with no HR are not counted.
"""

from __future__ import annotations

from bisect import bisect_left
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any, NamedTuple

from trailstat.errors import ApiError
from trailstat.geo import haversine_m
from trailstat.models import Point

MOVING_SPEED_MPS = 0.5
ELEVATION_THRESHOLD_M = 2.0
SPLIT_M = 1000.0
MIN_PARTIAL_SPLIT_M = 1.0
DEFAULT_MAX_HR = 190
# Lower bounds of zones 2..5 as a fraction of max HR; zone 1 starts at 50 %.
_ZONE_LOWER_PCT = (50, 60, 70, 80, 90)
ZONE_NAMES = ("Recovery", "Endurance", "Tempo", "Threshold", "VO2max")


class Segment(NamedTuple):
    distance_m: float
    duration_s: float
    moving: bool


def clean_points(points: list[Point]) -> tuple[list[Point], int]:
    """Validate ordering, drop duplicate timestamps, require >= 2 points.

    Returns (cleaned_points, duplicates_dropped). Raises ApiError(422) otherwise.
    """
    if not points:
        raise ApiError(422, "empty_track", "The track contains no points")
    cleaned: list[Point] = [points[0]]
    dropped = 0
    for i, p in enumerate(points[1:], start=1):
        prev = cleaned[-1]
        if p.t < prev.t:
            raise ApiError(
                422,
                "points_out_of_order",
                f"points must be in chronological order (points[{i}] is earlier than the "
                "previous point)",
            )
        if p.t == prev.t:
            dropped += 1  # keep the first sample for a repeated timestamp
            continue
        cleaned.append(p)
    if len(cleaned) < 2:
        raise ApiError(
            422,
            "insufficient_points",
            f"At least 2 points with distinct timestamps are required (got {len(cleaned)})",
        )
    return cleaned, dropped


def build_segments(points: list[Point]) -> list[Segment]:
    segments: list[Segment] = []
    for a, b in pairwise(points):
        dist = haversine_m(a.lat, a.lon, b.lat, b.lon)
        dt = b.t - a.t
        segments.append(Segment(dist, dt, dist / dt >= MOVING_SPEED_MPS))
    return segments


def elevation_gain_loss(
    points: list[Point], threshold_m: float = ELEVATION_THRESHOLD_M
) -> tuple[float, float] | None:
    """Hysteresis gain/loss: a change counts once it departs `threshold_m` from the last
    counted reference elevation. Residual movement below the threshold at the end is ignored."""
    elevations = [p.ele for p in points if p.ele is not None]
    if len(elevations) < 2:
        return None
    ref = elevations[0]
    gain = loss = 0.0
    for e in elevations[1:]:
        delta = e - ref
        if delta >= threshold_m:
            gain += delta
            ref = e
        elif delta <= -threshold_m:
            loss -= delta
            ref = e
    return gain, loss


def compute_splits(segments: list[Segment]) -> list[dict[str, Any]]:
    cum_d = [0.0]
    cum_m = [0.0]
    for s in segments:
        cum_d.append(cum_d[-1] + s.distance_m)
        cum_m.append(cum_m[-1] + (s.duration_s if s.moving else 0.0))
    total = cum_d[-1]

    def moving_time_at(distance: float) -> float:
        if distance <= 0:
            return 0.0
        if distance >= total:
            return cum_m[-1]
        i = bisect_left(cum_d, distance)  # first index with cum_d[i] >= distance, i >= 1
        frac = (distance - cum_d[i - 1]) / (cum_d[i] - cum_d[i - 1])
        return cum_m[i - 1] + frac * (cum_m[i] - cum_m[i - 1])

    full = int(total // SPLIT_M)
    bounds = [k * SPLIT_M for k in range(full + 1)]
    if total - full * SPLIT_M > MIN_PARTIAL_SPLIT_M:
        bounds.append(total)

    splits: list[dict[str, Any]] = []
    for k, (start, end) in enumerate(pairwise(bounds), start=1):
        dist = end - start
        t = moving_time_at(end) - moving_time_at(start)
        splits.append(
            {
                "km": k,
                "distance_m": round(dist, 2),
                "time_s": round(t, 2),
                "pace_s_per_km": round(t / dist * 1000, 2) if t > 0 else None,
                "partial": dist < SPLIT_M,
            }
        )
    return splits


def _zone_index(ratio: float) -> int:
    """0 = below zone 1, 1..5 = zones 1..5 (zone 5 is open-ended above 90 %)."""
    return sum(ratio * 100 >= lower for lower in _ZONE_LOWER_PCT)


def heart_rate_summary(points: list[Point], max_hr: int) -> dict[str, Any] | None:
    samples = [p.hr for p in points if p.hr is not None]
    if not samples:
        return None
    seconds = [0.0] * 6
    covered = total = 0.0
    for a, b in pairwise(points):
        dt = b.t - a.t
        total += dt
        values = [h for h in (a.hr, b.hr) if h is not None]
        if not values:
            continue
        covered += dt
        seconds[_zone_index(sum(values) / len(values) / max_hr)] += dt
    zones = []
    for z in range(1, 6):
        upper = _ZONE_LOWER_PCT[z] if z < 5 else None
        zones.append(
            {
                "zone": z,
                "name": ZONE_NAMES[z - 1],
                "min_pct": _ZONE_LOWER_PCT[z - 1],
                "max_pct": upper,
                "seconds": round(seconds[z], 2),
            }
        )
    return {
        "avg_bpm": round(sum(samples) / len(samples), 1),
        "max_bpm": max(samples),
        "max_hr_used": max_hr,
        "coverage": round(covered / total, 3) if total > 0 else 0.0,
        "below_zone_1_seconds": round(seconds[0], 2),
        "zones": zones,
    }


def analyze(
    points: list[Point], max_hr: int = DEFAULT_MAX_HR, duplicates_dropped: int = 0
) -> dict[str, Any]:
    """Compute all metrics for already-cleaned points (see `clean_points`)."""
    segments = build_segments(points)
    distance = sum(s.distance_m for s in segments)
    elapsed = points[-1].t - points[0].t
    moving = sum(s.duration_s for s in segments if s.moving)

    elevation = elevation_gain_loss(points)
    return {
        "started_at": datetime.fromtimestamp(points[0].t, tz=UTC).isoformat(),
        "point_count": len(points),
        "duplicate_points_dropped": duplicates_dropped,
        "distance_m": round(distance, 2),
        "elapsed_time_s": round(elapsed, 2),
        "moving_time_s": round(moving, 2),
        "avg_speed_mps": round(distance / moving, 3) if moving > 0 else 0.0,
        "avg_speed_kmh": round(distance / moving * 3.6, 2) if moving > 0 else 0.0,
        "avg_pace_s_per_km": round(moving / (distance / 1000), 2)
        if moving > 0 and distance > 0
        else None,
        "elevation": None
        if elevation is None
        else {"gain_m": round(elevation[0], 2), "loss_m": round(elevation[1], 2)},
        "splits": compute_splits(segments),
        "heart_rate": heart_rate_summary(points, max_hr),
    }

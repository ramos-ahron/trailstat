"""Analysis math against hand-checked expected values.

Most fixtures use 500 m steps every 100 s (5 m/s = 18 km/h = 200 s/km) on the equator.
"""

import pytest

from tests.factories import eq_point, steady_track
from trailstat.analysis import (
    analyze,
    build_segments,
    clean_points,
    compute_splits,
    elevation_gain_loss,
    heart_rate_summary,
)
from trailstat.errors import ApiError
from trailstat.models import Point


def test_steady_run_headline_metrics() -> None:
    # 6 points, 5 segments x 500 m = 2500 m; 5 x 100 s = 500 s; 2500 m / 500 s = 5 m/s
    r = analyze(steady_track())
    assert r["distance_m"] == pytest.approx(2500.0, abs=0.01)
    assert r["elapsed_time_s"] == 500.0
    assert r["moving_time_s"] == 500.0
    assert r["avg_speed_mps"] == pytest.approx(5.0)
    assert r["avg_speed_kmh"] == pytest.approx(18.0)
    assert r["avg_pace_s_per_km"] == pytest.approx(200.0)  # 500 s / 2.5 km
    assert r["point_count"] == 6
    assert r["started_at"] == "2023-11-14T22:13:20+00:00"


def test_steady_run_splits() -> None:
    # 2.5 km at 200 s/km: two full km of 200 s plus a 500 m partial of 100 s
    splits = analyze(steady_track())["splits"]
    assert [s["km"] for s in splits] == [1, 2, 3]
    assert [s["partial"] for s in splits] == [False, False, True]
    assert [s["distance_m"] for s in splits] == pytest.approx([1000.0, 1000.0, 500.0], abs=0.01)
    assert [s["time_s"] for s in splits] == pytest.approx([200.0, 200.0, 100.0], abs=0.01)
    assert [s["pace_s_per_km"] for s in splits] == pytest.approx([200.0] * 3, abs=0.01)


def test_split_crossing_inside_a_faster_segment_is_interpolated() -> None:
    # seg1: 600 m in 120 s (5 m/s); seg2: 800 m in 80 s (10 m/s). Total 1400 m, 200 s.
    # The 1000 m mark is 400 m into seg2 => 40 s into it => split 1 = 120 + 40 = 160 s.
    # Remainder: 400 m in 40 s => pace 100 s/km.
    pts = [eq_point(0, 0), eq_point(120, 600), eq_point(200, 1400)]
    splits = compute_splits(build_segments(pts))
    assert len(splits) == 2
    assert splits[0]["time_s"] == pytest.approx(160.0, abs=0.01)
    assert splits[0]["pace_s_per_km"] == pytest.approx(160.0, abs=0.01)
    assert splits[1]["partial"] is True
    assert splits[1]["distance_m"] == pytest.approx(400.0, abs=0.01)
    assert splits[1]["time_s"] == pytest.approx(40.0, abs=0.01)
    assert splits[1]["pace_s_per_km"] == pytest.approx(100.0, abs=0.01)


def test_split_times_sum_to_moving_time() -> None:
    r = analyze([eq_point(0, 0), eq_point(120, 600), eq_point(200, 1400), eq_point(260, 1900)])
    assert sum(s["time_s"] for s in r["splits"]) == pytest.approx(r["moving_time_s"], abs=0.05)


def test_single_long_segment_spanning_several_km() -> None:
    # A GPS gap: 3.5 km in 700 s (5 m/s) as ONE segment -> 3 x 200 s + 100 s partial
    splits = analyze([eq_point(0, 0), eq_point(700, 3500)])["splits"]
    assert [s["time_s"] for s in splits] == pytest.approx([200, 200, 200, 100], abs=0.01)


def test_pause_is_excluded_from_moving_time_but_not_elapsed() -> None:
    # 0->500 m in 100 s, stand still for 100 s, 500->1000 m in 100 s
    r = analyze([eq_point(0, 0), eq_point(100, 500), eq_point(200, 500), eq_point(300, 1000)])
    assert r["elapsed_time_s"] == 300.0
    assert r["moving_time_s"] == 200.0
    assert r["distance_m"] == pytest.approx(1000.0, abs=0.01)
    assert r["avg_pace_s_per_km"] == pytest.approx(200.0)  # moving pace, not 300 s/km
    assert r["splits"][0]["time_s"] == pytest.approx(200.0, abs=0.01)


def test_elevation_gain_loss_with_hysteresis() -> None:
    # threshold 2 m. ref=100: 101 (+1) ignore; 103 (+3) gain 3, ref=103; 102 (-1) ignore;
    # 100 (-3) loss 3, ref=100; 100.5 (+0.5) ignore; 105 (+5) gain 5.  => gain 8, loss 3
    pts = [
        eq_point(i * 10, i * 10, ele=e) for i, e in enumerate([100, 101, 103, 102, 100, 100.5, 105])
    ]
    assert elevation_gain_loss(pts) == (8.0, 3.0)


def test_elevation_ignores_points_without_elevation_and_none_if_unavailable() -> None:
    pts = [
        eq_point(0, 0, ele=100),
        eq_point(10, 10),  # no elevation
        eq_point(20, 20, ele=110),
    ]
    assert elevation_gain_loss(pts) == (10.0, 0.0)
    assert elevation_gain_loss([eq_point(0, 0, ele=5), eq_point(10, 10)]) is None
    assert analyze(steady_track())["elevation"] is None


def test_heart_rate_zones() -> None:
    # max HR 200, 60 s segments. Segment mean HR -> zone:
    # 95 (47.5 %) below Z1 | 115 (57.5 %) Z1 | 145 (72.5 %) Z3
    # 175 (87.5 %) Z4 | 192.5 (96.25 %) Z5
    hrs = [90, 100, 130, 160, 190, 195]
    pts = [eq_point(i * 60, i * 200, hr=h) for i, h in enumerate(hrs)]
    hr = heart_rate_summary(pts, max_hr=200)
    assert hr is not None
    zones = {z["zone"]: z["seconds"] for z in hr["zones"]}
    assert zones == {1: 60.0, 2: 0.0, 3: 60.0, 4: 60.0, 5: 60.0}
    assert hr["below_zone_1_seconds"] == 60.0
    assert hr["coverage"] == 1.0
    assert hr["max_bpm"] == 195
    assert hr["avg_bpm"] == pytest.approx(144.2)  # 865 / 6 = 144.17
    assert hr["max_hr_used"] == 200
    assert hr["zones"][4]["max_pct"] is None  # zone 5 is open ended


# ---- edge cases -------------------------------------------------------------------------


def test_edge_empty_track_is_rejected() -> None:
    with pytest.raises(ApiError) as e:
        clean_points([])
    assert (e.value.status, e.value.code) == (422, "empty_track")


def test_edge_single_point_is_rejected() -> None:
    with pytest.raises(ApiError) as e:
        clean_points([eq_point(0, 0)])
    assert e.value.code == "insufficient_points"


def test_edge_duplicate_timestamps_are_dropped_and_counted() -> None:
    pts = [
        eq_point(0, 0),
        eq_point(0, 3),
        eq_point(100, 500),
        eq_point(100, 500),
        eq_point(200, 1000),
    ]
    cleaned, dropped = clean_points(pts)
    assert dropped == 2
    assert [p.t for p in cleaned] == [pts[0].t, pts[2].t, pts[4].t]
    r = analyze(cleaned, duplicates_dropped=dropped)
    assert r["duplicate_points_dropped"] == 2
    assert r["distance_m"] == pytest.approx(1000.0, abs=0.01)  # first sample of each timestamp kept
    assert r["moving_time_s"] == 200.0


def test_edge_only_duplicate_timestamps_means_insufficient_points() -> None:
    with pytest.raises(ApiError) as e:
        clean_points([eq_point(5, 0), eq_point(5, 10)])
    assert e.value.code == "insufficient_points"


def test_edge_out_of_order_timestamps_are_rejected() -> None:
    with pytest.raises(ApiError) as e:
        clean_points([eq_point(0, 0), eq_point(100, 500), eq_point(50, 700)])
    assert (e.value.status, e.value.code) == (422, "points_out_of_order")


def test_edge_missing_hr_yields_null_heart_rate() -> None:
    assert analyze(steady_track())["heart_rate"] is None


def test_edge_partially_missing_hr_uses_available_end_and_reports_coverage() -> None:
    # 4 segments of 60 s. HR present on points 0 and 1 only:
    # seg0 (100,100) -> 50 % = Z1; seg1 (100, None) -> Z1; seg2/seg3 have no HR -> uncounted.
    pts = [
        eq_point(0, 0, hr=100),
        eq_point(60, 100, hr=100),
        eq_point(120, 200),
        eq_point(180, 300),
        eq_point(240, 400),
    ]
    hr = heart_rate_summary(pts, max_hr=200)
    assert hr is not None
    assert hr["zones"][0]["seconds"] == 120.0
    assert hr["coverage"] == 0.5
    assert hr["avg_bpm"] == 100.0


def test_edge_stationary_track_has_no_pace_and_no_splits() -> None:
    p = [Point(t=1000.0 + i * 10, lat=45.0, lon=-75.0) for i in range(4)]
    r = analyze(p)
    assert r["distance_m"] == 0.0
    assert r["moving_time_s"] == 0.0
    assert r["avg_speed_mps"] == 0.0
    assert r["avg_pace_s_per_km"] is None
    assert r["splits"] == []


def test_tiny_remainder_does_not_create_a_partial_split() -> None:
    # Exactly 1000.5 m => one full km and a 0.5 m remainder (<= 1 m) which is not reported
    splits = analyze([eq_point(0, 0), eq_point(200, 1000.5)])["splits"]
    assert len(splits) == 1
    assert splits[0]["partial"] is False


def test_moving_speed_threshold_is_half_a_metre_per_second() -> None:
    # 100 s segments: 40 m = 0.4 m/s (below 0.5, not moving); 60 m = 0.6 m/s (moving)
    slow = analyze([eq_point(0, 0), eq_point(100, 40)])
    fast = analyze([eq_point(0, 0), eq_point(100, 60)])
    assert slow["moving_time_s"] == 0.0
    assert slow["avg_pace_s_per_km"] is None
    assert fast["moving_time_s"] == 100.0
    assert fast["avg_speed_mps"] == pytest.approx(0.6)

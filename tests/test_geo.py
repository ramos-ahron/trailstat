import math

import pytest

from tests.factories import M_PER_DEG
from trailstat.geo import EARTH_RADIUS_M, haversine_m


def test_one_degree_on_equator_matches_closed_form() -> None:
    # Hand calculation: 6_371_008.8 m * pi / 180 = 111_195.0802 m
    assert haversine_m(0, 0, 0, 1) == pytest.approx(111_195.0802, abs=1e-3)
    assert pytest.approx(EARTH_RADIUS_M * math.pi / 180) == M_PER_DEG


def test_one_degree_of_latitude_equals_one_degree_of_equatorial_longitude() -> None:
    assert haversine_m(10, 20, 11, 20) == pytest.approx(111_195.0802, abs=1e-3)


def test_quarter_and_half_circumference() -> None:
    assert haversine_m(0, 0, 90, 0) == pytest.approx(EARTH_RADIUS_M * math.pi / 2, rel=1e-12)
    assert haversine_m(0, 0, 0, 180) == pytest.approx(EARTH_RADIUS_M * math.pi, rel=1e-12)


def test_longitude_shrinks_with_cos_latitude() -> None:
    # At 60 N, cos(60 deg) = 0.5, so 0.001 deg of longitude ~ 111.195 m / 2 = 55.5975 m
    assert haversine_m(60, 10, 60, 10.001) == pytest.approx(55.5975, rel=1e-5)


def test_zero_and_symmetry() -> None:
    assert haversine_m(45.5, -73.6, 45.5, -73.6) == 0.0
    assert haversine_m(51.5, -0.1, 48.85, 2.35) == pytest.approx(
        haversine_m(48.85, 2.35, 51.5, -0.1)
    )

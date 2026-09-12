"""Plain data types shared by parsing and analysis."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Point:
    """One GPS sample. `t` is Unix epoch seconds (UTC)."""

    t: float
    lat: float
    lon: float
    ele: float | None = None
    hr: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedActivity:
    """Result of parsing an upload, before validation of ordering/duplicates."""

    points: list[Point]
    name: str | None = None
    max_hr: int | None = None

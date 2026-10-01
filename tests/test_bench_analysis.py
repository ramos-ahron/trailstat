import pytest
from scripts import bench_analysis


def test_bench_times_each_format_and_skips_bodies_the_api_would_reject(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(bench_analysis, "SIZES", (20, 400))
    # 400 GPX points are ~80 kB and 400 JSON points ~40 kB; a 60 kB limit splits them.
    monkeypatch.setattr(bench_analysis, "MAX_BODY_BYTES", 60_000)
    result = bench_analysis.run(repeats=1)
    timed = {(r["format"], r["points"]) for r in result["rows"]}
    skipped = {(r["format"], r["points"]) for r in result["skipped_over_body_limit"]}
    assert timed == {("json", 20), ("gpx", 20), ("json", 400)}
    assert skipped == {("gpx", 400)}
    assert all(r["median_ms"] > 0 and r["body_bytes"] <= 60_000 for r in result["rows"])

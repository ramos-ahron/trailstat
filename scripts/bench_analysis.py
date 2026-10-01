"""Benchmark the in-process analysis path (parse -> clean -> analyse), with no AWS and no network.

    python -m scripts.bench_analysis [--out docs/results/bench_local.json] [--repeats 15]

Measures what the Lambda spends CPU on for one upload, so it is a lower bound on API latency:
it excludes API Gateway, Lambda start-up, S3/DynamoDB writes and the network.
Each size is timed `--repeats` times after one warm-up run; the median is reported."""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from scripts.sample_activity import make_gpx, make_points
from trailstat.analysis import analyze, clean_points
from trailstat.handler import MAX_BODY_BYTES
from trailstat.models import ParsedActivity
from trailstat.parsing import parse_gpx, parse_json

# 20 min at 1 Hz, ~2.8 h, ~7 h, and the API's point limit. Bodies over the API's 5 MB limit are
# skipped (the API answers 413 before analysis), so every row is a request the API would accept.
SIZES = (1_200, 10_000, 25_000, 50_000)


def _time_ms(fn: Callable[[], object], repeats: int) -> float:
    fn()  # warm-up
    samples = []
    for _ in range(repeats):
        start = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - start) * 1000)
    return statistics.median(samples)


def _pipeline(parse: Callable[[bytes], ParsedActivity], body: bytes) -> Callable[[], object]:
    def run() -> object:
        parsed = parse(body)
        points, dropped = clean_points(parsed.points)
        return analyze(points, duplicates_dropped=dropped)

    return run


def run(repeats: int) -> dict[str, Any]:
    rows = []
    skipped = []
    for n in SIZES:
        json_body = json.dumps({"points": make_points(n)}).encode()
        gpx_body = make_gpx(n).encode()
        for fmt, parse, body in (("json", parse_json, json_body), ("gpx", parse_gpx, gpx_body)):
            if len(body) > MAX_BODY_BYTES:
                skipped.append({"format": fmt, "points": n, "body_bytes": len(body)})
                continue
            rows.append(
                {
                    "format": fmt,
                    "points": n,
                    "body_bytes": len(body),
                    "median_ms": round(_time_ms(_pipeline(parse, body), repeats), 2),
                }
            )
    return {
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "machine": f"{platform.system()} {platform.machine()}, {platform.processor() or 'cpu'}",
        "repeats": repeats,
        "statistic": "median of repeats, after one warm-up run",
        "rows": rows,
        "skipped_over_body_limit": skipped,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path("docs/results/bench_local.json"))
    ap.add_argument("--repeats", type=int, default=15)
    args = ap.parse_args()
    result = run(args.repeats)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    for r in result["rows"]:
        print(f"{r['format']:4} {r['points']:>6} points  {r['median_ms']:>8.2f} ms")
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()

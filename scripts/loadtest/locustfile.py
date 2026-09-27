"""Load test: sends a fixed number of REAL analysis requests (POST /activities) and prints a
copy-paste-ready summary with exact p50/p95/p99 latency.

Run via scripts/loadtest/run.sh (recommended) or:
    PYTHONPATH=. LT_TOTAL=500 LT_USERS=5 LT_RPS=20 \
      locust -f scripts/loadtest/locustfile.py --headless --host https://<api>/prod \
      -u 5 -r 5 --only-summary

Environment variables:
    LT_TOTAL   total requests to send                          (default 500)
    LT_USERS   concurrent simulated users; must equal -u       (default 5)
    LT_RPS     target aggregate requests/second; keep < 50     (default 20)
    LT_POINTS  GPS points per activity                         (default 1200 = 20 min at 1 Hz)
    LT_FORMAT  json | gpx | mixed                              (default mixed)
    LT_WARMUP  first N completed requests excluded from latency percentiles (default 0).
               They are still counted in requests/errors. Report this number if you change it.

Definitions: "served" = HTTP 201. "errors" = any other status or a connection failure.
Percentiles use the nearest-rank method over served requests, in client-observed milliseconds
(includes network time from the machine running the test, and any Lambda cold starts)."""

from __future__ import annotations

import json
import math
import os
import time
from typing import Any

import gevent
from locust import HttpUser, constant_throughput, events, task

from scripts.sample_activity import make_gpx, make_points

TOTAL = int(os.environ.get("LT_TOTAL", "500"))
USERS = int(os.environ.get("LT_USERS", "5"))
RPS = float(os.environ.get("LT_RPS", "20"))
POINTS = int(os.environ.get("LT_POINTS", "1200"))
FORMAT = os.environ.get("LT_FORMAT", "mixed")
WARMUP = int(os.environ.get("LT_WARMUP", "0"))

_sent = 0
_completed = 0
_served_latencies: list[float] = []
_errors = 0
_first_ts = 0.0
_last_ts = 0.0
_host = ""


def percentile(sorted_values: list[float], p: float) -> float:
    """Nearest-rank percentile of an ascending list."""
    if not sorted_values:
        return float("nan")
    rank = max(1, math.ceil(p / 100 * len(sorted_values)))
    return sorted_values[rank - 1]


def build_summary() -> str:
    lat = sorted(_served_latencies)
    duration = _last_ts - _first_ts
    throughput = f"{_completed / duration:.1f}" if duration > 0 else "n/a"
    worst = f"{lat[-1]:.0f}" if lat else "n/a"
    return "\n".join(
        [
            "================ TRAILSTAT LOAD TEST SUMMARY ================",
            f"target:               {_host}",
            f"payload:              {FORMAT}, {POINTS} GPS points per activity",
            f"requests_sent:        {_completed}",
            f"requests_served:      {_completed - _errors}  (HTTP 201)",
            f"errors:               {_errors}  (non-201 or connection failure)",
            f"latency_ms:           p50={percentile(lat, 50):.0f}  p95={percentile(lat, 95):.0f}"
            f"  p99={percentile(lat, 99):.0f}  max={worst}",
            f"latency_sample:       {len(lat)} served requests (warm-up excluded: {WARMUP})",
            f"duration_s:           {duration:.1f}",
            f"throughput_rps:       {throughput}",
            "=============================================================",
        ]
    )


@events.request.add_listener
def _on_request(response_time: float, exception: Exception | None, response: Any, **_: Any) -> None:
    global _completed, _errors, _first_ts, _last_ts
    now = time.time()
    if _completed == 0:
        _first_ts = now - response_time / 1000
    _last_ts = now
    _completed += 1
    failed = exception is not None or response is None or response.status_code != 201
    if failed:
        _errors += 1
    elif _completed > WARMUP:
        _served_latencies.append(response_time)
    if _completed >= TOTAL:
        runner = _env.runner if _env else None
        if runner is not None:
            gevent.spawn_later(0.2, runner.quit)  # let the last responses finish recording


_env: Any = None


@events.init.add_listener
def _on_init(environment: Any, **_: Any) -> None:
    global _env, _host
    _env = environment
    _host = environment.host or ""


@events.quitting.add_listener
def _on_quitting(environment: Any, **_: Any) -> None:
    text = build_summary()
    print("\n" + text, flush=True)
    out = os.environ.get("LT_OUT")
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    environment.process_exit_code = 0 if _errors == 0 and _completed >= TOTAL else 1


class Analyst(HttpUser):
    wait_time = constant_throughput(RPS / max(USERS, 1))

    @task
    def analyze_activity(self) -> None:
        global _sent
        if _sent >= TOTAL:
            gevent.sleep(0.1)  # all tickets issued; wait for in-flight requests to finish
            return
        _sent += 1
        n = _sent
        use_gpx = FORMAT == "gpx" or (FORMAT == "mixed" and n % 2 == 0)
        if use_gpx:
            body = make_gpx(POINTS, seed=n).encode()
            ctype = "application/gpx+xml"
        else:
            body = json.dumps({"name": f"load-{n}", "points": make_points(POINTS, seed=n)}).encode()
            ctype = "application/json"
        with self.client.post(
            "/activities",
            data=body,
            headers={"Content-Type": ctype},
            name="POST /activities",
            catch_response=True,
        ) as resp:
            if resp.status_code != 201:
                resp.failure(f"HTTP {resp.status_code}")

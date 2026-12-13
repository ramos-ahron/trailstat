<div align="center">

# trailstat

A serverless REST API that turns a GPX or JSON track of a run or ride into distance, pace, splits, elevation and heart-rate zones.

[![CI](https://github.com/ramos-ahron/trailstat/actions/workflows/ci.yml/badge.svg)](https://github.com/ramos-ahron/trailstat/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab)
![Tests](https://img.shields.io/badge/tests-115%20passing-2ea44f)
![Coverage](https://img.shields.io/badge/coverage-98.6%25-2ea44f)
![mypy strict](https://img.shields.io/badge/mypy-strict-1f5082)
![AWS SAM](https://img.shields.io/badge/deploy-AWS%20SAM-ff9900)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

[Architecture](#architecture) ·
[API](#api-reference) ·
[Results](#results) ·
[Run it locally](#run-it-locally) ·
[Deploy](#deploy) ·
[Design notes](docs/ARCHITECTURE.md)

<br>

<img src="docs/diagrams/architecture.svg" width="860" alt="Architecture: a client calls API Gateway, which invokes one Lambda container image; the Lambda writes the raw upload to a private S3 bucket and the analysis to DynamoDB, and logs to CloudWatch. GitHub Actions pushes the image to ECR, which Lambda runs.">

</div>

## Highlights

One Lambda container behind API Gateway parses an upload, validates every field, analyses it with pure functions and stores both the raw file (S3) and the result (DynamoDB).
Every invalid upload gets a 4xx answer that names the offending field, and nothing reaches S3 until the upload is valid.
On a laptop, the analysis of a 20-minute run (1,200 points) takes 13 ms from JSON and 35 ms from GPX, median of 15 runs.
115 tests run against in-process mocked AWS and cover 98.6% of the application code, enforced by an 85% floor in CI.
Every merge to `main` is tested, built, pushed to ECR, deployed with SAM and smoke-tested against the live API, with no stored AWS keys.

## Contents

- [trailstat](#trailstat)
  - [Highlights](#highlights)
  - [Contents](#contents)
  - [Why](#why)
  - [Architecture](#architecture)
    - [How a request is processed](#how-a-request-is-processed)
  - [API reference](#api-reference)
    - [`POST /activities`](#post-activities)
  - [Results](#results)
    - [What the API returns](#what-the-api-returns)
    - [Analysis speed](#analysis-speed)
    - [Test suite](#test-suite)
  - [CI and deployment](#ci-and-deployment)
  - [Cost](#cost)
  - [Limitations](#limitations)
  - [Run it locally](#run-it-locally)
  - [Deploy](#deploy)
  - [Repository layout](#repository-layout)
  - [Future work](#future-work)
  - [References](#references)
  - [License](#license)

## Why

Fitness apps export tracks as GPX or JSON, and most of what people want from them is a handful of well-defined numbers.
trailstat computes those numbers behind a small HTTP API, with each metric defined precisely enough to test against hand-checked fixtures.
It is also a compact, complete example of a production-shaped serverless service: input validation, least-privilege IAM, cost guards, typed Python, and a CI/CD pipeline that gates deploys on the same checks as pull requests.

| Question                               | Answer                                                                                |
| -------------------------------------- | ------------------------------------------------------------------------------------- |
| How far, how fast, how much climbing?  | Haversine distance, moving time and pace, hysteresis-filtered elevation gain and loss |
| How did pace change over the activity? | Per-kilometre splits with interpolated boundaries and a flagged partial split         |
| How hard was it?                       | Time in five heart-rate zones, weighted by segment duration                           |
| Can I get it back later?               | `GET /activities/{id}` and a newest-first paginated list                              |

## Architecture

The diagram at the top shows the deployed system.
One Lambda function serves all four routes through an internal router, because four small routes do not justify four functions.
The only always-on cost is storage, since every service is billed per request.

| Resource           | Configuration                                                                                      | Why                                                                           |
| ------------------ | -------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| API Gateway (REST) | Lambda proxy, throttled to 50 req/s and burst 100 by default                                       | Caps the worst-case bill of an unauthenticated API                            |
| Lambda             | Container image, Python 3.12, 512 MB, 10 s timeout                                                 | The same image runs in CI, in the local Runtime Interface Emulator and in AWS |
| S3                 | Private, SSE-S3, TLS-only bucket policy, raw uploads expire after 30 days                          | Keeps the original file for debugging without keeping it forever              |
| DynamoDB           | On-demand, one item per analysis, GSI on `created_at`                                              | Newest-first listing with a `Query` instead of a `Scan`                       |
| IAM                | Function may only `PutObject` under `raw/`, `PutItem`/`GetItem` on the table, `Query` on the index | Least privilege; a test fails on any wildcard action or resource              |
| CloudWatch Logs    | One JSON line per request, 7-day retention                                                         | Status, route and duration per request; tracebacks never leave the logs       |

### How a request is processed

<p align="center">
<img src="docs/diagrams/request-pipeline.svg" width="860" alt="POST /activities pipeline: route, read body, parse, clean, analyse, store, 201 Created. Every step before analysis can stop the request with a 4xx status; analysis does no I/O; a storage failure returns 500.">
</p>

Validation happens before any write, so an invalid upload never reaches S3.
Analysis is a set of pure functions in `src/trailstat/analysis.py` with no AWS imports, which is what makes the metrics testable with hand-computed fixtures.
If the DynamoDB write fails after the S3 write, the raw object is orphaned until the 30-day lifecycle rule removes it.

<details><summary><b>Design decisions</b></summary><br>

The full table, with the reasoning for each choice, is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
The short version:

| Decision                | Choice                                                                                                     |
| ----------------------- | ---------------------------------------------------------------------------------------------------------- |
| Out-of-order timestamps | Rejected with 422, because silently re-sorting hides corrupt data                                          |
| Duplicate timestamps    | Later duplicates dropped and counted in `duplicate_points_dropped`                                         |
| XML parsing             | `defusedxml`, which blocks entity-expansion attacks                                                        |
| Result storage          | Full analysis as a JSON string, summary fields as native attributes, to avoid float and `Decimal` pitfalls |
| Pagination              | Opaque base64 cursor; a tampered cursor returns 400                                                        |
| Local development       | `moto` in process, so no Docker or AWS account is needed                                                   |

</details>

## API reference

Base URL: `https://<api-id>.execute-api.<region>.amazonaws.com/prod`, printed as the `ApiUrl` stack output after a deploy.
All responses are JSON.
Errors look like `{"error": {"code": "invalid_activity", "message": "points[3].lat must be ...", "request_id": "..."}}` and never contain a stack trace.

| Method and path                     | Purpose                                  | Success                                    |
| ----------------------------------- | ---------------------------------------- | ------------------------------------------ |
| `POST /activities`                  | Analyse and store an activity            | 201 with the analysis                      |
| `GET /activities/{id}`              | Fetch one stored analysis                | 200                                        |
| `GET /activities?limit=20&cursor=…` | Newest-first summaries, `limit` 1 to 100 | 200 with `items` and `next_cursor`         |
| `GET /health`                       | Liveness, does not touch AWS             | 200 `{"status": "ok", "version": "1.0.0"}` |

### `POST /activities`

`Content-Type` selects the format.

- `application/json`: an array of points, or `{"name"?, "max_hr"?, "points": [...]}`. A point is `{"time": ISO-8601 or epoch seconds, "lat", "lon", "ele"?, "hr"?}`, and naive timestamps are read as UTC.
- `application/gpx+xml` (also `application/xml` and `text/xml`): GPX 1.0 or 1.1. Heart rate is read from any `<…:hr>` extension element, such as Garmin's `gpxtpx:hr`.

The optional query parameter `max_hr` (100 to 250, default 190) sets the heart-rate zone basis and overrides the JSON `max_hr` field.
Limits: 5 MB body, 50,000 points, `hr` 30 to 250 bpm, timestamps between 1970-01-01 and 9999-12-31 UTC.

```bash
curl -X POST "$API/activities" -H 'Content-Type: application/json' -d '{
  "name": "Lunch run",
  "points": [
    {"time": "2024-06-01T12:00:00Z", "lat": 51.0500, "lon": -114.0700, "ele": 1045, "hr": 130},
    {"time": "2024-06-01T12:00:10Z", "lat": 51.0501, "lon": -114.0700, "ele": 1045, "hr": 134}
  ]}'
curl -X POST "$API/activities?max_hr=185" -H 'Content-Type: application/gpx+xml' --data-binary @ride.gpx
```

<details><summary><b>Example 201 response</b></summary><br>

```json
{
  "id": "0b6f…",
  "created_at": "2026-01-01T12:00:00.123456+00:00",
  "name": "Lunch run",
  "source_format": "json",
  "raw_object_key": "raw/0b6f….json",
  "analysis": {
    "started_at": "…",
    "point_count": 1200,
    "duplicate_points_dropped": 0,
    "distance_m": 3611.43,
    "elapsed_time_s": 1199.0,
    "moving_time_s": 1199.0,
    "avg_speed_mps": 3.012,
    "avg_speed_kmh": 10.84,
    "avg_pace_s_per_km": 332.0,
    "elevation": { "gain_m": 54.7, "loss_m": 25.5 },
    "splits": [
      {
        "km": 1,
        "distance_m": 1000.0,
        "time_s": 303.14,
        "pace_s_per_km": 303.14,
        "partial": false
      }
    ],
    "heart_rate": {
      "avg_bpm": 144.5,
      "max_bpm": 168,
      "max_hr_used": 190,
      "coverage": 1.0,
      "below_zone_1_seconds": 0.0,
      "zones": [
        {
          "zone": 1,
          "name": "Recovery",
          "min_pct": 50,
          "max_pct": 60,
          "seconds": 0.0
        }
      ]
    }
  }
}
```

`GET /activities/{id}` returns the same shape.
`GET /activities` items are `{id, created_at, name, source_format, distance_m, moving_time_s}`; pass `next_cursor` back as `cursor` for the next page.

</details>

<details><summary><b>Error codes</b></summary><br>

| Status | `code`                                                                                                       | When                                           |
| ------ | ------------------------------------------------------------------------------------------------------------ | ---------------------------------------------- |
| 400    | `invalid_json`, `invalid_gpx`, `empty_body`, `invalid_body`, `invalid_query`, `invalid_cursor`, `invalid_id` | Malformed request                              |
| 404    | `not_found`                                                                                                  | Unknown activity or route                      |
| 405    | `method_not_allowed`                                                                                         | Wrong HTTP method                              |
| 413    | `payload_too_large`                                                                                          | Body over 5 MB                                 |
| 415    | `unsupported_media_type`                                                                                     | Unsupported `Content-Type`                     |
| 422    | `invalid_activity`, `empty_track`, `insufficient_points`, `points_out_of_order`, `too_many_points`           | Well-formed but invalid data                   |
| 500    | `internal_error`                                                                                             | Unexpected failure, details only in CloudWatch |

</details>

<details><summary><b>Metric definitions</b></summary><br>

| Metric                             | Definition                                                                                                                                                                                                           |
| ---------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `distance_m`                       | Sum of haversine distances [[1]](#references) between consecutive points, with the IUGG mean Earth radius R = 6,371,008.8 m [[2]](#references)                                                                       |
| `moving_time_s`                    | Sum of segment durations with speed of at least 0.5 m/s                                                                                                                                                              |
| `avg_speed_*`, `avg_pace_s_per_km` | `distance_m` divided by `moving_time_s`; pace is `null` when not moving                                                                                                                                              |
| `elevation`                        | Gain and loss with a 2 m hysteresis threshold; `null` if fewer than 2 points carry elevation                                                                                                                         |
| `splits`                           | One per full kilometre; `time_s` is moving time inside the split, with boundaries interpolated within a segment; a trailing remainder over 1 m is a `partial` split                                                  |
| `heart_rate.zones`                 | Seconds per zone (Z1 50 to 60% of max HR, up to Z5 at 90% and above); each segment is assigned by the mean of its end-point HRs; `coverage` is the fraction of elapsed time that had HR; `null` when no point has HR |

Distance is computed as

$$d = 2R \arcsin\left(\sqrt{\sin^2\frac{\Delta\varphi}{2} + \cos\varphi_1 \cos\varphi_2 \sin^2\frac{\Delta\lambda}{2}}\right)$$

where $\varphi$ is latitude and $\lambda$ is longitude, in radians.

</details>

## Results

All numbers below are measured locally and rebuilt by scripts in this repository.
Latency of the deployed API has not been measured yet; [docs/RESULTS.md](docs/RESULTS.md) is the template for those numbers.

### What the API returns

<p align="center">
<img src="docs/diagrams/sample-analysis.svg" width="860" alt="Analysis of a synthetic 7.25 km run with 40.0 minutes of moving time: split paces vary between 5:03 and 5:59 per km with a 246 m partial split at 4:50, and most time falls in zones 3 (15.5 min) and 4 (14.1 min).">
</p>

This is the output of `analyze()` for a generated 2,400-point run sampled at 1 Hz (`scripts/sample_activity.py`, seed 7).
The run covers 7.25 km in 40.0 minutes of moving time, an average pace of 5:31 per km, with 91.7 m of climbing.
The input is synthetic, so the chart shows the shape of the output, not the behaviour of a real athlete.

### Analysis speed

<p align="center">
<img src="docs/diagrams/bench.svg" width="860" alt="Median time to parse, clean and analyse one upload: JSON 13.4 ms at 1,200 points, 122.9 ms at 10,000, 327.9 ms at 25,000 and 568.6 ms at 50,000; GPX 35.0, 333.4 and 902.1 ms at 1,200, 10,000 and 25,000 points. A 50,000-point GPX file is over the 5 MB body limit.">
</p>

Time grows roughly linearly with points, at about 11 to 13 µs per point for JSON and 29 to 36 µs per point for GPX.
GPX costs 2.6 to 2.8 times as much as JSON at the same size, mostly in XML parsing.
A 50,000-point GPX file is about 10 MB, so the API rejects it with 413 before any analysis.

<details><summary><b>Benchmark table and conditions</b></summary><br>

| Format | Points |    Body |    Median |
| ------ | -----: | ------: | --------: |
| JSON   |  1,200 | 115 KiB |  13.42 ms |
| GPX    |  1,200 | 243 KiB |  35.03 ms |
| JSON   | 10,000 | 955 KiB | 122.90 ms |
| GPX    | 10,000 | 2.0 MiB | 333.39 ms |
| JSON   | 25,000 | 2.3 MiB | 327.88 ms |
| GPX    | 25,000 | 4.9 MiB | 902.10 ms |
| JSON   | 50,000 | 4.7 MiB | 568.63 ms |

Measured in process with Python 3.12.10 on a Windows laptop (Intel Family 6 Model 142), median of 15 runs after one warm-up, by `python -m scripts.bench_analysis`.
Raw data: [docs/results/bench_local.json](docs/results/bench_local.json).
This is a lower bound on API latency: it excludes API Gateway, Lambda start-up, the S3 and DynamoDB writes and the network.
A 512 MB Lambda gets a fraction of one vCPU, so the same work will take longer there; that has not been measured.

</details>

### Test suite

<p align="center">
<img src="docs/diagrams/tests.svg" width="860" alt="115 pytest tests by file: 43 API tests, 38 parsing, 19 analysis, 8 template, 5 geodesy, 1 benchmark and 1 regression-counting test.">
</p>

API tests drive `lambda_handler` with API Gateway events against `moto`'s in-memory S3 and DynamoDB, so they exercise routing, validation, storage and error handling together.
Analysis tests use tracks whose distances, splits and zones were computed by hand.
Template tests parse `template.yaml` and check the security and cost posture: private encrypted bucket, least-privilege IAM, throttling that no allowed parameter can raise past the cap, and a DynamoDB schema identical to the one the tests run against.
[docs/REGRESSION_DEMO.md](docs/REGRESSION_DEMO.md) lists five realistic bugs and the tests that catch each one.

## CI and deployment

<p align="center">
<img src="docs/diagrams/cicd.svg" width="860" alt="Every push and pull request runs ruff, mypy, pytest with 115 tests and an 85% coverage floor, and a Docker build. A merge to main reruns the same workflow, then builds and pushes the image to ECR, runs sam deploy and smoke-tests the live API.">
</p>

The deploy workflow calls the CI workflow, so a deploy can never skip a check that pull requests run.
It authenticates with GitHub's OIDC provider and a scoped IAM role, so the repository stores no AWS keys.
Images are tagged with the commit SHA, and the smoke test runs against the URL the stack just output.

## Cost

Every resource is billed per request or per byte stored, so an idle stack costs close to nothing.
The estimates use US East list prices at the time of writing: API Gateway REST at $3.50 per million requests, and Lambda at $0.20 per million requests plus about $0.0000167 per GB-second.

| Activity                                                   | Approximate cost                                             |
| ---------------------------------------------------------- | ------------------------------------------------------------ |
| Idle stack                                                 | About $0; stored items and the ECR image add cents per month |
| One 500-request load test                                  | Under $0.01                                                  |
| 10,000 requests                                            | About $0.15                                                  |
| Worst case: a client holding the 50 req/s throttle all day | Tens of dollars per day                                      |

> [!IMPORTANT]
> The API is unauthenticated, so the worst case above is possible for anyone who finds the URL.
> AWS accounts created on or after 15 July 2025 get a credit-based Free plan instead of the old 12-month free tier; neither caps this.
> Set a billing alarm, keep the URL private, lower the `THROTTLE_RATE_LIMIT` repository variable to shrink the worst case, and run `sam delete` when the API is not in use.

## Limitations

| Limitation                                   | Effect                                                        | Mitigation                                                    |
| -------------------------------------------- | ------------------------------------------------------------- | ------------------------------------------------------------- |
| No authentication                            | Anyone with the URL can write data                            | Throttling, S3 expiry, billing alarm, `sam delete` when idle  |
| No delete endpoint                           | DynamoDB items persist until the stack is deleted             | Raw S3 objects expire after 30 days                           |
| One constant partition key on the list index | Fine at small scale, a hot partition at very high write rates | Shard the key if write volume grows                           |
| DynamoDB failure after the S3 write          | Leaves one orphaned raw object                                | Lifecycle rule removes it after 30 days                       |
| No API Gateway access logs                   | Only the Lambda's own request log exists                      | Needs an account-level CloudWatch role                        |
| Deployed latency not measured                | Only local analysis time is reported                          | Run the load test, fill in [docs/RESULTS.md](docs/RESULTS.md) |

## Run it locally

> [!IMPORTANT]
> Everything in this section runs without an AWS account.
> The repository does not contain a deployed stack's URL, load-test output or `regressions.csv`; those come from your own deployment.

```mermaid
flowchart LR
  A[uv venv + install] --> B[quality gates]
  B --> C[local server<br/>moto in memory]
  C --> D[smoke test]
  B --> E[benchmark<br/>bench_local.json]
  E --> F[diagrams<br/>docs/diagrams/*.svg]
```

```bash
uv venv -p 3.12 .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
uv pip install -r requirements-dev.txt

# quality gates, the same as CI
ruff check . && ruff format --check . && mypy
pytest --cov --cov-fail-under=85

# API on http://127.0.0.1:8000 with in-memory S3 and DynamoDB
python -m scripts.local_server
python -m scripts.smoke_test http://127.0.0.1:8000      # in a second terminal

# benchmark, then rebuild every chart and diagram from the code and data
python -m scripts.bench_analysis
python docs/diagrams/generate.py

# build the Lambda image and invoke it through the Runtime Interface Emulator (needs Docker)
./scripts/local_container_test.sh
```

The container test uses the Lambda Runtime Interface Emulator bundled in the AWS base image.

## Deploy

Everything happens in your own AWS account.

1. Create an ECR repository and apply [docs/aws/ecr-lifecycle-policy.json](docs/aws/ecr-lifecycle-policy.json).
2. Create the GitHub OIDC provider and a deploy role from [docs/aws/github-oidc-trust-policy.json](docs/aws/github-oidc-trust-policy.json) and [docs/aws/deploy-role-policy.json](docs/aws/deploy-role-policy.json), replacing the `<PLACEHOLDERS>`.
3. Set the repository variables `AWS_ROLE_ARN`, `AWS_REGION`, `ECR_REPOSITORY` and `STACK_NAME`, and optionally `THROTTLE_RATE_LIMIT` (default 50) and `THROTTLE_BURST_LIMIT` (default 100).
4. Push to `main`. `deploy.yml` tests, builds, pushes to ECR, runs `sam deploy`, then smoke-tests.

To make a failing CI run block the merge, require the `ci` status check on `main` in the branch protection settings.

## Repository layout

```text
trailstat/
├── .github/workflows/
│   ├── ci.yml                 lint, types, tests and Docker build on every push and PR
│   └── deploy.yml             reruns CI, then ECR push, sam deploy and smoke test on main
├── docs/
│   ├── ARCHITECTURE.md        design decisions and cost
│   ├── REGRESSION_DEMO.md     bugs CI catches, and how to count them honestly
│   ├── RESULTS.md             template for deployed measurements
│   ├── aws/                   IAM trust and deploy policies, ECR lifecycle policy
│   ├── diagrams/              SVG diagrams and generate.py, which rebuilds them
│   └── results/               bench_local.json, the benchmark data behind the charts
├── scripts/
│   ├── local_server.py        the API on localhost with in-memory AWS
│   ├── smoke_test.py          end-to-end checks for a local or deployed URL
│   ├── bench_analysis.py      local analysis benchmark
│   ├── sample_activity.py     deterministic synthetic runs for tests and benchmarks
│   ├── rie_check.py           invokes the container through the Runtime Interface Emulator
│   ├── local_container_test.sh  builds the image and runs rie_check against it
│   ├── count_regressions.py   lists PRs with failed CI for regression counting
│   ├── httpclient.py          small stdlib HTTP helper for the scripts above
│   └── loadtest/              locust load test with exact percentiles
├── src/trailstat/
│   ├── handler.py             Lambda entry point: routing, body handling, error responses
│   ├── parsing.py             JSON and GPX parsing with per-field validation
│   ├── analysis.py            pure metric functions: distance, splits, elevation, HR zones
│   ├── geo.py                 haversine distance
│   ├── storage.py             S3 and DynamoDB access, pagination cursors
│   ├── models.py              Point and ParsedActivity types
│   └── errors.py              ApiError, the only error shown to clients
├── tests/                     115 pytest tests against moto, plus fixtures and builders
├── Dockerfile                 Lambda container image
├── template.yaml              SAM template: API Gateway, Lambda, S3, DynamoDB, IAM, logs
├── pyproject.toml             ruff, mypy, pytest and coverage settings
├── requirements.txt           pinned runtime dependencies, baked into the image
├── requirements-dev.txt       pinned test and lint dependencies
├── .gitattributes             LF line endings for every checkout
└── LICENSE                    MIT
```

## Future work

- [ ] Measure deployed latency with the load test and publish it in [docs/RESULTS.md](docs/RESULTS.md).
- [ ] Optional API-key requirement, to bound cost without deleting the stack.
- [ ] A `DELETE /activities/{id}` endpoint.
- [ ] API Gateway access logging.

## References

1. R. W. Sinnott, "Virtues of the Haversine", _Sky and Telescope_ 68(2), p. 159, 1984.
2. H. Moritz, "Geodetic Reference System 1980", _Journal of Geodesy_ 74, pp. 128 to 133, 2000.

## License

[MIT](LICENSE)

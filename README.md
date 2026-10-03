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

- [Why](#why)
- [Architecture](#architecture)
- [API reference](#api-reference)
- [Results](#results)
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

| Question | Answer |
|---|---|
| How far, how fast, how much climbing? | Haversine distance, moving time and pace, hysteresis-filtered elevation gain and loss |
| How did pace change over the activity? | Per-kilometre splits with interpolated boundaries and a flagged partial split |
| How hard was it? | Time in five heart-rate zones, weighted by segment duration |
| Can I get it back later? | `GET /activities/{id}` and a newest-first paginated list |

## Architecture

The diagram at the top shows the deployed system.
One Lambda function serves all four routes through an internal router, because four small routes do not justify four functions.
The only always-on cost is storage, since every service is billed per request.

| Resource | Configuration | Why |
|---|---|---|
| API Gateway (REST) | Lambda proxy, throttled to 50 req/s and burst 100 by default | Caps the worst-case bill of an unauthenticated API |
| Lambda | Container image, Python 3.12, 512 MB, 10 s timeout | The same image runs in CI, in the local Runtime Interface Emulator and in AWS |
| S3 | Private, SSE-S3, TLS-only bucket policy, raw uploads expire after 30 days | Keeps the original file for debugging without keeping it forever |
| DynamoDB | On-demand, one item per analysis, GSI on `created_at` | Newest-first listing with a `Query` instead of a `Scan` |
| IAM | Function may only `PutObject` under `raw/`, `PutItem`/`GetItem` on the table, `Query` on the index | Least privilege; a test fails on any wildcard action or resource |
| CloudWatch Logs | One JSON line per request, 7-day retention | Status, route and duration per request; tracebacks never leave the logs |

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

| Decision | Choice |
|---|---|
| Out-of-order timestamps | Rejected with 422, because silently re-sorting hides corrupt data |
| Duplicate timestamps | Later duplicates dropped and counted in `duplicate_points_dropped` |
| XML parsing | `defusedxml`, which blocks entity-expansion attacks |
| Result storage | Full analysis as a JSON string, summary fields as native attributes, to avoid float and `Decimal` pitfalls |
| Pagination | Opaque base64 cursor; a tampered cursor returns 400 |
| Local development | `moto` in process, so no Docker or AWS account is needed |

</details>


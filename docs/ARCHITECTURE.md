# Architecture

**trailstat** is a serverless REST API that analyses fitness activities (runs/rides).

```
client ──HTTPS──▶ API Gateway (REST, Lambda proxy) ──▶ Lambda (container image, Python 3.12)
                                                          ├─▶ S3 (raw upload, private, SSE)
                                                          └─▶ DynamoDB (analysis result, on-demand)
```

## Decisions

| Decision | Choice | Why |
|---|---|---|
| API type | API Gateway **REST API** (not HTTP API) | Per-method throttling through `MethodSettings`, and the classic Lambda proxy event format. HTTP API would be cheaper per request. |
| Compute | One Lambda, container image, internal router | One image to build/ship; 4 routes do not justify 4 functions. Container images keep the build identical between CI, local RIE tests and Lambda. |
| Analysis code | Pure functions in `src/trailstat/analysis.py`, no AWS imports | Math is unit-testable with hand-checked fixtures, independent of I/O. |
| Storage order | Validate → analyse → write S3 raw → write DynamoDB | Invalid uploads never reach S3. A DynamoDB failure can orphan one raw object (S3 lifecycle expires raw objects after 30 days). |
| Result storage | One DynamoDB item per analysis; full result as a JSON string, summary fields as native attributes | Avoids float/Decimal pitfalls; keeps list queries small. |
| Listing | GSI (`gsi_pk="ACTIVITY"`, sort `created_at`) queried newest-first; opaque base64 cursor | Ordered, paginated `Query` instead of an unordered `Scan`. A single constant partition key is fine at portfolio scale (not at millions of writes/s). |
| Input formats | GPX 1.x XML (parsed with `defusedxml`) or JSON | The two formats fitness apps export; `defusedxml` blocks XML entity-expansion attacks. |
| Out-of-order timestamps | Rejected (422) | Silently re-sorting hides corrupt data. |
| Duplicate timestamps | Later duplicates dropped; count reported in `analysis.duplicate_points_dropped` | Zero-duration segments would make speed undefined. |
| Moving time | Segments with speed ≥ 0.5 m/s | Simple, documented, testable. |
| Elevation | Hysteresis threshold (2 m) | Raw GPS/barometer noise otherwise inflates gain. |
| Cost safety | On-demand DynamoDB, 7-day log retention, S3 lifecycle (30 d), API Gateway throttling (template parameters, default 50 rps / 100 burst), no provisioned/always-on resources | An idle stack costs close to nothing; see [Cost](#cost) for the worst case. |
| Deploy | GitHub Actions → OIDC role → `docker build/push` to ECR (tag = commit SHA) → `sam deploy --parameter-overrides ImageUri=…` | No long-lived AWS keys. |
| Local dev | `moto` in-process (`scripts/local_server.py`) | Runs without Docker or AWS credentials. |

## Cost

Everything is billed per request or per byte stored; nothing runs while the API is idle.
Approximate US East list prices (check the AWS pricing pages before relying on them): API Gateway REST at $3.50 per million requests, Lambda at $0.20 per million requests plus about $0.0000167 per GB-second.

| Activity | Approximate cost |
|---|---|
| Idle stack | About $0; stored items and the ECR image add cents per month |
| One 500-request load test | Under $0.01 |
| 10,000 requests | About $0.15 |
| Worst case: a client holding the 50 req/s throttle all day | Tens of dollars per day |

AWS accounts created on or after 15 July 2025 get a credit-based Free plan instead of the old 12-month free tier, and older accounts keep the legacy free tier.
Either covers normal use of this project, but neither caps the worst case above, because the API is unauthenticated.
To bound it: set a billing alarm (billing data lags by hours, so it is a tripwire), lower `THROTTLE_RATE_LIMIT` (dividing the rate divides the worst case), and run `sam delete` when the API is not in use.

## Non-goals
Authentication, a frontend, extra AWS services (WAF, Cognito, X-Ray, SQS …), multi-region.
The API is **unauthenticated** by design for this project; see README "Known limitations".

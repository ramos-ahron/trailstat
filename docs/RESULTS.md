# Deployed results (template)

Numbers in the main [README](../README.md) are measured locally.
This page is the template for numbers from a real deployment.
Nothing below has been measured yet: fill it in from your own stack before quoting any of it.

| Metric | Value | Where it comes from |
|---|---|---|
| Activity analyses served (N) | `<<N_REQUESTS_SERVED>>` | `requests_served` line of the load-test summary (HTTP 201 count) |
| p95 latency | `<<P95_MS>>` ms | `latency_ms … p95=` line of the same summary |
| p50 / p99 latency | `<<P50_MS>>` / `<<P99_MS>>` ms | same line |
| Error count | `<<ERRORS>>` | `errors:` line |
| Regressions caught pre-release (N) | `<<N_REGRESSIONS>>` | count of `y` rows in `regressions.csv`, see [REGRESSION_DEMO.md](REGRESSION_DEMO.md) |
| Automated deploys | `<<DEPLOYS_COUNT>>` | Actions, *Deploy* workflow, number of successful runs |

Record the test conditions, because they change the numbers:

| | |
|---|---|
| Date / commit SHA | `<<DATE>>` / `<<SHA>>` |
| AWS region, Lambda memory | `<<REGION>>`, 512 MB (from `template.yaml`) |
| Client location / network | `<<CLIENT_LOCATION>>` |
| Concurrency, target rps, payload | `<<USERS>>`, `<<RPS>>`, `<<POINTS>>` points, mixed JSON/GPX |
| Cold starts included? | `<<YES/NO>>` (default: yes, warm-up not excluded) |

Run the load test with:

```bash
pip install -r scripts/loadtest/requirements.txt
scripts/loadtest/run.sh "$API_URL" 500 5 20      # url, total requests, users, target req/s
```

Keep the target rate below the API throttle (`THROTTLE_RATE_LIMIT`, default 50 req/s).

# Regression demo: showing CI catch (and block) a bad change

CI cannot block a merge by itself; **branch protection must require the `ci` check** (README →
"Branch protection"). With that in place, each recipe below produces a red `ci` run and a PR whose
merge button is disabled.

Every code recipe was applied to a clean copy of this repository and run locally; the failing tests
listed are the ones that actually failed. (The GitHub-side behaviour, red check + blocked merge,
you will see on your own repo.)

## How to run one recipe

```bash
git switch main && git pull
git switch -c demo/regression-units           # any demo/* branch name
# --- apply the recipe's one-liner (below) ---
git commit -am "demo: <what you broke>"
git push -u origin demo/regression-units
gh pr create --base main --fill
gh pr checks --watch                          # expect: ci  fail
```

Expected: the `ci` check turns red; the PR page shows *"Required statuses must pass before
merging"* and the merge button is disabled.
Then repair it so the PR goes green (`git revert HEAD && git push`), confirm `ci` passes, and either
merge or close the PR (`gh pr close --delete-branch`).

## Recipes (each is a realistic bug, not a typo)

| # | Bug introduced | One-liner (run from repo root) | Tests that catch it |
|---|---|---|---|
| R1 | Earth radius in **miles**, not metres | `sed -i 's/^EARTH_RADIUS_M = 6371008.8/EARTH_RADIUS_M = 3958.8/' src/trailstat/geo.py` | `test_geo.py`, `test_steady_run_headline_metrics`, split and pause tests |
| R2 | Splits per **mile** instead of km | `sed -i 's/^SPLIT_M = 1000.0/SPLIT_M = 1609.344/' src/trailstat/analysis.py` | `test_steady_run_splits`, `test_split_crossing_inside_a_faster_segment_is_interpolated`, `test_single_long_segment_spanning_several_km`, `test_tiny_remainder_does_not_create_a_partial_split`, one API test |
| R3 | API contract change: POST returns **200** not 201 | `sed -i '/^    return _response($/{n;s/201,/200,/}' src/trailstat/handler.py` | `test_post_*` (5+ tests in `test_api.py`) |
| R4 | "Moving" threshold raised 0.5 → 5 m/s | `sed -i 's/^MOVING_SPEED_MPS = 0.5/MOVING_SPEED_MPS = 5.0/' src/trailstat/analysis.py` | `test_moving_speed_threshold_is_half_a_metre_per_second` |
| R5 | List returns **oldest first** | `sed -i 's/"ScanIndexForward": False/"ScanIndexForward": True/' src/trailstat/storage.py` | `test_list_is_newest_first_and_paginates_without_gaps_or_repeats` |

(R4 initially slipped through the suite; that gap is why the threshold test exists. This is exactly
the kind of thing the demo is for.)

### Gate demos (these show the other CI gates; they are *not* regressions)

| Gate | One-liner | Failing step |
|---|---|---|
| Lint | `printf 'import os\n' >> src/trailstat/geo.py` | `Lint (ruff)` |
| Types | `printf '\ndef _bad() -> int:\n    return "x"\n' >> src/trailstat/geo.py` | `Type check (mypy)` |
| Docker | `printf 'RUN exit 1\n' >> Dockerfile` | `Docker image builds` (not run locally; no Docker daemon was available) |

## What counts as a "regression caught"

A failing CI run counts **only if all four are true**:

1. **Behavioural:** a test that passes on `main` fails on the PR branch because of the *code change*
   (not lint, formatting, type-only or coverage-only failures).
2. **Reproducible:** re-running CI fails again. Flaky tests, network/PyPI/runner outages and broken
   workflow YAML do not count.
3. **Pre-release:** the bug was fixed or the PR was closed *before* it merged to `main`.
4. **Counted once per root cause**, not per failing commit or per re-run.

### Counting procedure

```bash
gh auth login                                  # once
python -m scripts.count_regressions            # writes regressions.csv (one row per PR with failed CI)
```

Open `regressions.csv`. For each row, read the failing log (`run_urls` column), apply the four rules,
write `y` or `n` in the `genuine (y/n)` column and a note. **Your number is the count of `y` rows**
(adjusted if one PR had several distinct root causes). Keep the CSV; it is your evidence.

### Be honest about seeded bugs

Bugs you plant with the recipes above are *demonstrations*. Mark them `seeded` in `notes`.
Choose one rule and apply it consistently:

* Count only regressions from real work (features/refactors you develop through PRs), or
* Count seeded ones too but say so, e.g. "caught 6 regressions (3 seeded in a CI demo)".

Presenting planted bugs as production incidents is misleading, and the CSV makes it checkable.

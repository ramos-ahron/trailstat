"""List CI failures on pull requests so you can count GENUINE regressions caught pre-release.

    gh auth login                      # once
    python -m scripts.count_regressions [--repo OWNER/REPO] [--out regressions.csv]

This does NOT decide what counts as a regression. It finds every pull request whose `ci`
workflow failed on at least one commit and writes a CSV with an empty `genuine` column that YOU
fill in using the rules in docs/REGRESSION_DEMO.md. Report only the rows you marked `y`."""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
from collections.abc import Callable
from typing import Any

Gh = Callable[[list[str]], Any]
FIELDS = [
    "pr",
    "title",
    "branch",
    "pr_state",
    "failing_commits",
    "failing_steps",
    "run_urls",
    "genuine (y/n)",
    "notes",
]


def run_gh(args: list[str], repo: str | None = None) -> Any:
    cmd = ["gh", *args] + (["--repo", repo] if repo else [])
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    return json.loads(out) if out.strip() else None


def collect(gh: Gh) -> list[dict[str, str]]:
    """One row per PR that had >= 1 failed `ci` run. Pure given the `gh` callable."""
    rows: list[dict[str, str]] = []
    prs = gh(
        ["pr", "list", "--state", "all", "--limit", "300",
         "--json", "number,title,headRefName,state"]
    )  # fmt: skip
    for pr in prs or []:
        runs = gh(
            ["run", "list", "--workflow", "ci.yml", "--branch", pr["headRefName"],
             "--event", "pull_request", "--limit", "100",
             "--json", "databaseId,conclusion,headSha,url"]
        )  # fmt: skip
        failed = [r for r in runs or [] if r["conclusion"] == "failure"]
        if not failed:
            continue
        steps: list[str] = []
        for run in failed:
            detail = gh(["run", "view", str(run["databaseId"]), "--json", "jobs"])
            for job in (detail or {}).get("jobs", []):
                steps += [
                    f"{s['name']}"
                    for s in job.get("steps", [])
                    if s.get("conclusion") == "failure" and s["name"] not in steps
                ]
        rows.append(
            {
                "pr": str(pr["number"]),
                "title": pr["title"],
                "branch": pr["headRefName"],
                "pr_state": pr["state"],
                "failing_commits": str(len({r["headSha"] for r in failed})),
                "failing_steps": "; ".join(steps),
                "run_urls": " ".join(r["url"] for r in failed),
                "genuine (y/n)": "",
                "notes": "",
            }
        )
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", help="OWNER/REPO (default: the current git repository)")
    ap.add_argument("--out", default="regressions.csv")
    args = ap.parse_args()

    rows = collect(lambda a: run_gh(a, args.repo))
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    total = sum(int(r["failing_commits"]) for r in rows)
    print(f"{len(rows)} PR(s) had failing CI ({total} failing commit(s) in total).")
    print(
        f"Review {args.out}: set 'genuine (y/n)' per docs/REGRESSION_DEMO.md, "
        "then count the 'y' rows."
    )


if __name__ == "__main__":
    main()

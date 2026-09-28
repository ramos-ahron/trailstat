from typing import Any

from scripts.count_regressions import collect


def fake_gh(args: list[str]) -> Any:
    if args[:2] == ["pr", "list"]:
        return [
            {"number": 1, "title": "feat: splits", "headRefName": "feat/splits", "state": "MERGED"},
            {"number": 2, "title": "docs", "headRefName": "docs/readme", "state": "MERGED"},
        ]
    if args[:2] == ["run", "list"]:
        if "feat/splits" in args:
            return [
                {"databaseId": 11, "conclusion": "failure", "headSha": "aaa", "url": "u11"},
                {"databaseId": 12, "conclusion": "failure", "headSha": "aaa", "url": "u12"},
                {"databaseId": 13, "conclusion": "success", "headSha": "bbb", "url": "u13"},
            ]
        return [{"databaseId": 21, "conclusion": "success", "headSha": "ccc", "url": "u21"}]
    if args[:2] == ["run", "view"]:
        return {
            "jobs": [
                {
                    "steps": [
                        {"name": "Lint (ruff)", "conclusion": "success"},
                        {"name": "Tests with 85% coverage floor", "conclusion": "failure"},
                    ]
                }
            ]
        }
    raise AssertionError(args)


def test_only_prs_with_failed_ci_are_listed_and_commits_are_deduplicated() -> None:
    rows = collect(fake_gh)
    assert len(rows) == 1
    row = rows[0]
    assert row["pr"] == "1"
    assert row["failing_commits"] == "1"  # two failed runs of the same commit count once
    assert row["failing_steps"] == "Tests with 85% coverage floor"
    assert row["genuine (y/n)"] == ""  # never pre-filled

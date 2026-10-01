"""Rebuild every SVG in docs/diagrams/ from the code and data in this repository.

    python docs/diagrams/generate.py

Charts read their numbers from source, never from hand-typed values:
* bench.svg            docs/results/bench_local.json (written by `python -m scripts.bench_analysis`)
* sample-analysis.svg  trailstat.analysis run on scripts.sample_activity's synthetic run
* tests.svg            `pytest --collect-only -q`
Standard library only. All diagrams share one dark palette so they read as a set."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from html import escape
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from scripts.sample_activity import make_points  # noqa: E402

from trailstat.analysis import analyze, clean_points  # noqa: E402
from trailstat.parsing import parse_json  # noqa: E402

BG, PANEL, INK, MUTED, RULE = "#0d1117", "#161b22", "#e6edf3", "#8b949e", "#30363d"
ACCENT, ACCENT_TINT, LIGHT = "#f0883e", "#2d1e12", "#c9d1d9"
SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, 'SF Mono', Consolas, 'Liberation Mono', monospace"


# ---------------------------------------------------------------- primitives
def svg(slug: str, w: int, h: int, title: str, desc: str, body: list[str]) -> str:
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" '
            f'height="{h}" role="img" aria-labelledby="{slug}-title {slug}-desc">',
            f'<title id="{slug}-title">{escape(title)}</title>',
            f'<desc id="{slug}-desc">{escape(desc)}</desc>',
            "<defs>",
            _marker("arrow", MUTED),
            _marker("arrow-accent", ACCENT),
            "</defs>",
            f'<rect x="0" y="0" width="{w}" height="{h}" fill="{BG}"/>',
            *body,
            "</svg>",
            "",
        ]
    )


def _marker(mid: str, color: str) -> str:
    return (
        f'<marker id="{mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
        f'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" '
        f'fill="{color}"/></marker>'
    )


def text(
    x: float,
    y: float,
    s: str,
    size: int = 13,
    fill: str = INK,
    anchor: str = "start",
    mono: bool = False,
    weight: int = 400,
) -> str:
    return (
        f'<text x="{x}" y="{y}" font-family="{MONO if mono else SANS}" font-size="{size}" '
        f'font-weight="{weight}" fill="{fill}" text-anchor="{anchor}">{escape(s)}</text>'
    )


def node(x: int, y: int, w: int, h: int, name: str, sub: str = "", focal: bool = False) -> str:
    stroke, fill = (ACCENT, ACCENT_TINT) if focal else (RULE, PANEL)
    cx = x + w / 2
    parts = [
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" '
        f'stroke="{stroke}" stroke-width="1.5"/>',
        text(cx, y + (h / 2 - 2 if sub else h / 2 + 5), name, 14, INK, "middle", weight=600),
    ]
    if sub:
        parts.append(text(cx, y + h / 2 + 16, sub, 11, MUTED, "middle", mono=True))
    return "\n".join(parts)


def path(points: list[tuple[float, float]], accent: bool = False, dashed: bool = False) -> str:
    """Orthogonal connector through `points`, corners rounded at r=8, arrowhead at the end."""
    r = 8.0
    d = [f"M{points[0][0]},{points[0][1]}"]
    for (ax, ay), (bx, by), (cx, cy) in zip(points, points[1:], points[2:], strict=False):
        dx1, dy1 = _unit(bx - ax, by - ay)
        dx2, dy2 = _unit(cx - bx, cy - by)
        d.append(f"L{bx - dx1 * r},{by - dy1 * r}")
        d.append(f"Q{bx},{by} {bx + dx2 * r},{by + dy2 * r}")
    d.append(f"L{points[-1][0]},{points[-1][1]}")
    color, marker = (ACCENT, "arrow-accent") if accent else (MUTED, "arrow")
    dash = ' stroke-dasharray="5,4"' if dashed else ""
    return (
        f'<path d="{" ".join(d)}" fill="none" stroke="{color}" stroke-width="1.5"{dash} '
        f'marker-end="url(#{marker})"/>'
    )


def _unit(dx: float, dy: float) -> tuple[float, float]:
    return (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)


def label(cx: float, cy: float, s: str, fill: str = MUTED) -> str:
    """Arrow label on an opaque mask; caller places it 6-10 px clear of the stroke."""
    w = len(s) * 6.7 + 10
    return f'<rect x="{cx - w / 2}" y="{cy - 9}" width="{w}" height="16" fill="{BG}"/>' + text(
        cx, cy + 3.5, s, 10, fill, "middle", mono=True
    )


def legend(y: int, items: list[tuple[str, str]]) -> list[str]:
    out, x = [], 24
    for kind, name in items:
        if kind == "solid":
            out.append(
                f'<line x1="{x}" y1="{y}" x2="{x + 28}" y2="{y}" stroke="{MUTED}" '
                'stroke-width="1.5"/>'
            )
        elif kind == "dashed":
            out.append(
                f'<line x1="{x}" y1="{y}" x2="{x + 28}" y2="{y}" stroke="{MUTED}" '
                'stroke-width="1.5" stroke-dasharray="5,4"/>'
            )
        else:
            color = ACCENT if kind == "accent" else LIGHT
            out.append(f'<rect x="{x}" y="{y - 6}" width="28" height="12" rx="2" fill="{color}"/>')
        out.append(text(x + 36, y + 4, name, 12, MUTED))
        x += 36 + len(name) * 7 + 32
    return out


# ---------------------------------------------------------------- diagrams
def architecture() -> str:
    b = [
        # connectors first, so they sit behind the boxes
        path([(156, 160), (204, 160)]),
        path([(368, 160), (416, 160)], accent=True),
        path([(588, 144), (620, 144), (620, 72), (700, 72)], accent=True),
        path([(588, 160), (700, 160)], accent=True),
        path([(588, 176), (620, 176), (620, 248), (700, 248)], dashed=True),
        path([(368, 328), (416, 328)], dashed=True),
        path([(502, 296), (502, 192)], dashed=True),
        label(180, 146, "HTTPS"),
        label(392, 146, "PROXY", ACCENT),
        label(660, 58, "RAW FILE", ACCENT),
        label(652, 146, "RESULT", ACCENT),
        label(660, 262, "LOGS"),
        label(392, 314, "PUSH"),
        label(538, 244, "IMAGE"),
        node(24, 128, 132, 64, "Client", "curl, app, locust"),
        node(204, 128, 164, 64, "API Gateway", "REST, throttled"),
        node(416, 128, 172, 64, "Lambda", "container, Python 3.12", focal=True),
        node(700, 40, 168, 64, "S3", "private, 30-day expiry"),
        node(700, 128, 168, 64, "DynamoDB", "on-demand, GSI"),
        node(700, 216, 168, 64, "CloudWatch Logs", "7-day retention"),
        node(204, 296, 164, 64, "GitHub Actions", "OIDC role, no keys"),
        node(416, 296, 172, 64, "ECR", "image per commit SHA"),
        *legend(
            408,
            [
                ("solid", "request path"),
                ("dashed", "logs and deploy time"),
                ("accent", "where the work happens"),
            ],
        ),
    ]
    return svg(
        "architecture",
        892,
        432,
        "trailstat architecture",
        "A client calls API Gateway, which invokes one Lambda container that writes the raw "
        "upload to S3 and the analysis to DynamoDB; GitHub Actions pushes the image to ECR.",
        b,
    )


def request_pipeline() -> str:
    steps = [
        ("Route", "method + media", "404 405 415"),
        ("Read body", "base64, size", "400 413"),
        ("Parse", "JSON or GPX", "400 422"),
        ("Clean", "order, dupes", "422"),
        ("Analyse", "pure functions", "no I/O"),
        ("Store", "S3, then DynamoDB", "500"),
        ("201 Created", "analysis JSON", ""),
    ]
    w, gap, x0, y = 116, 20, 24, 48
    b: list[str] = []
    for i in range(len(steps) - 1):
        x = x0 + i * (w + gap) + w
        b.append(path([(x, y + 32), (x + gap, y + 32)], accent=i in (3, 4)))
    for i, (_, _, codes) in enumerate(steps):
        if codes:
            cx = x0 + i * (w + gap) + w / 2
            focal = codes == "no I/O"
            if not focal:
                b.append(
                    f'<line x1="{cx}" y1="{y + 64}" x2="{cx}" y2="{y + 100}" '
                    f'stroke="{MUTED}" stroke-width="1.5" stroke-dasharray="5,4"/>'
                )
            b.append(
                text(
                    cx,
                    y + 118 if not focal else y + 92,
                    codes,
                    12,
                    ACCENT if focal else MUTED,
                    "middle",
                    mono=True,
                )
            )
    for i, (name, sub, _) in enumerate(steps):
        b.append(node(x0 + i * (w + gap), y, w, 64, name, sub, focal=name == "Analyse"))
    b.append(text(24, 28, "POST /activities", 13, MUTED, mono=True))
    b += legend(196, [("solid", "happy path"), ("dashed", "error exit, HTTP status")])
    return svg(
        "request-pipeline",
        956,
        220,
        "POST /activities request pipeline",
        "A request is routed, read, parsed, cleaned, analysed and stored; each step before "
        "analysis can stop it with a 4xx code and nothing reaches S3 until it is valid.",
        b,
    )


def cicd(n_tests: int) -> str:
    w, gap = 148, 28
    xs = [160 + i * (w + gap) for i in range(4)]
    b = [
        text(24, 76, "Every push", 13, INK, weight=600),
        text(24, 94, "and PR", 13, INK, weight=600),
        text(24, 188, "Merge to", 13, INK, weight=600),
        text(24, 206, "main", 13, INK, weight=600),
        f'<line x1="24" y1="128" x2="868" y2="128" stroke="{RULE}" stroke-width="1"/>',
    ]
    for row_y in (52, 164):
        for i in range(3):
            b.append(path([(xs[i] + w, row_y + 32), (xs[i + 1], row_y + 32)]))
    ci = [
        ("ruff", "lint + format"),
        ("mypy", "strict types"),
        ("pytest", f"{n_tests} tests, 85% floor"),
        ("docker build", "linux/amd64"),
    ]
    deploy = [
        ("ci workflow", "same checks"),
        ("build + push", "ECR, tag = SHA"),
        ("sam deploy", "CloudFormation"),
        ("smoke test", "live API"),
    ]
    for i, (n, s) in enumerate(ci):
        b.append(node(xs[i], 52, w, 64, n, s, focal=n == "pytest"))
    for i, (n, s) in enumerate(deploy):
        b.append(node(xs[i], 164, w, 64, n, s))
    b += legend(
        268, [("solid", "runs in order, stops on first failure"), ("accent", "behavioural gate")]
    )
    return svg(
        "cicd",
        892,
        292,
        "CI and deploy pipeline",
        "Every push runs lint, type checks, tests and a Docker build; a merge to main reruns "
        "those checks, then pushes the image, deploys with SAM and smoke-tests the live API.",
        b,
    )


# ---------------------------------------------------------------- charts
def bench_chart() -> tuple[str, dict[str, Any]]:
    data = json.loads((ROOT / "docs/results/bench_local.json").read_text())
    rows = data["rows"]
    assert len(rows) >= 6, "expected json and gpx rows for at least three sizes"
    skipped = data["skipped_over_body_limit"]
    sizes = sorted({r["points"] for r in rows} | {s["points"] for s in skipped})
    by = {(r["format"], r["points"]): r["median_ms"] for r in rows}
    vmax = max(by.values())
    x0, plot_w, y, bar_h = 132, 640, 48, 18
    b = [
        text(
            24,
            28,
            f"Median ms per upload, parse + clean + analyse, Python {data['python']}",
            13,
            MUTED,
        )
    ]
    for n in sizes:
        b.append(text(x0 - 12, y + 24, f"{n:,} pts", 13, INK, "end", weight=600))
        for k, fmt in enumerate(("json", "gpx")):
            yy = y + k * (bar_h + 4)
            ms = by.get((fmt, n))
            color = LIGHT if fmt == "json" else ACCENT
            if ms is None:
                b.append(
                    text(
                        x0,
                        yy + 13,
                        "GPX over the 5 MB body limit (API answers 413)",
                        12,
                        MUTED,
                        mono=True,
                    )
                )
                continue
            bw = max(2.0, ms / vmax * plot_w)
            b.append(
                f'<rect x="{x0}" y="{yy}" width="{bw:.1f}" height="{bar_h}" rx="2" fill="{color}"/>'
            )
            b.append(text(x0 + bw + 8, yy + 13, f"{ms:,.1f} ms", 12, INK, mono=True))
        y += 2 * (bar_h + 4) + 20
    b += legend(y + 12, [("light", "JSON"), ("accent", "GPX")])
    return svg(
        "bench",
        892,
        y + 36,
        "Local analysis time by upload size",
        "Median in-process time to parse, clean and analyse one upload grows roughly linearly "
        "with points; GPX costs about 2.5 to 3 times JSON because of XML parsing.",
        b,
    ), by


def sample_analysis() -> tuple[str, dict[str, Any]]:
    parsed = parse_json(json.dumps({"points": make_points(2400, seed=7)}).encode())
    points, dropped = clean_points(parsed.points)
    a = analyze(points, duplicates_dropped=dropped)
    splits, hr = a["splits"], a["heart_rate"]
    assert hr is not None and len(splits) >= 5
    b = [
        text(
            24,
            28,
            f"Synthetic run: {a['distance_m'] / 1000:.2f} km, "
            f"{a['moving_time_s'] / 60:.1f} min moving, {len(points):,} points at 1 Hz",
            13,
            MUTED,
        )
    ]
    # left panel: pace per split
    b.append(text(24, 60, "Pace per km split (min/km)", 13, INK, weight=600))
    paces = [s["pace_s_per_km"] for s in splits]
    hi = max(paces) * 1.08  # bars start at zero so their heights compare honestly
    base_y, ph, bw, gap, x = 264, 168, 40, 12, 40
    for s in splits:
        h = s["pace_s_per_km"] / hi * ph
        color = MUTED if s["partial"] else LIGHT
        b.append(
            f'<rect x="{x}" y="{base_y - h:.1f}" width="{bw}" height="{h:.1f}" rx="2" '
            f'fill="{color}"/>'
        )
        m, sec = divmod(round(s["pace_s_per_km"]), 60)
        b.append(text(x + bw / 2, base_y - h - 6, f"{m}:{sec:02d}", 11, INK, "middle", mono=True))
        tag = f"{s['km']}*" if s["partial"] else str(s["km"])
        b.append(text(x + bw / 2, base_y + 16, tag, 11, MUTED, "middle", mono=True))
        x += bw + gap
    b.append(f'<line x1="36" y1="{base_y}" x2="{x}" y2="{base_y}" stroke="{RULE}"/>')
    last = splits[-1]
    if last["partial"]:
        note = f"* partial split, the last {last['distance_m']:.0f} m"
        b.append(text(40, base_y + 36, note, 11, MUTED))
    # right panel: HR zones
    rx = 480
    b.append(
        text(rx, 60, f"Time in heart-rate zone (max HR {hr['max_hr_used']})", 13, INK, weight=600)
    )
    zmax = max(z["seconds"] for z in hr["zones"]) or 1
    yy = 84
    for z in hr["zones"]:
        b.append(text(rx, yy + 14, f"Z{z['zone']} {z['name']}", 12, INK))
        w = z["seconds"] / zmax * 196
        if w:
            b.append(
                f'<rect x="{rx + 132}" y="{yy + 2}" width="{w:.1f}" height="16" rx="2" '
                f'fill="{ACCENT if z["seconds"] == zmax else LIGHT}"/>'
            )
        b.append(text(rx + 140 + w, yy + 14, f"{z['seconds'] / 60:.1f} min", 11, MUTED, mono=True))
        yy += 32
    b.append(
        text(
            rx,
            yy + 18,
            f"avg {hr['avg_bpm']} bpm, max {hr['max_bpm']} bpm, coverage {hr['coverage']:.0%}",
            11,
            MUTED,
            mono=True,
        )
    )
    return svg(
        "sample-analysis",
        892,
        316,
        "Analysis output for a synthetic run",
        "Per-kilometre split paces and time spent in each heart-rate zone, as returned by "
        "POST /activities for a generated 40-minute run.",
        b,
    ), a


def tests_chart() -> tuple[str, Counter[str]]:
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    ids = [line for line in out.splitlines() if "::" in line]
    counts = Counter(Path(i.split("::")[0]).name for i in ids)
    total = sum(counts.values())
    assert total == len(ids) > 0
    rows = counts.most_common()
    b = [text(24, 28, f"{total} tests collected by pytest, by file", 13, MUTED)]
    vmax, y = rows[0][1], 48
    for name, c in rows:
        b.append(text(220, y + 13, name, 12, INK, "end", mono=True))
        w = c / vmax * 520
        b.append(
            f'<rect x="232" y="{y}" width="{w:.1f}" height="18" rx="2" '
            f'fill="{ACCENT if name == "test_api.py" else LIGHT}"/>'
        )
        b.append(text(240 + w, y + 13, str(c), 12, MUTED, mono=True))
        y += 26
    return svg(
        "tests",
        892,
        y + 16,
        "Test suite by file",
        f"{total} pytest tests: API tests against mocked S3 and DynamoDB, then parsing, analysis, "
        "template and tooling tests.",
        b,
    ), counts


def main() -> None:
    files: dict[str, str] = {
        "architecture.svg": architecture(),
        "request-pipeline.svg": request_pipeline(),
    }
    files["bench.svg"], bench = bench_chart()
    files["sample-analysis.svg"], sample = sample_analysis()
    files["tests.svg"], tests = tests_chart()
    files["cicd.svg"] = cicd(sum(tests.values()))
    for name, content in files.items():
        (OUT / name).write_text(content, encoding="utf-8")
        print("wrote", OUT / name)
    print(
        json.dumps(
            {
                "bench": {f"{k[0]}-{k[1]}": v for k, v in bench.items()},
                "sample": {
                    k: sample[k]
                    for k in ("distance_m", "moving_time_s", "avg_pace_s_per_km", "elevation")
                },
                "splits": [(s["km"], s["pace_s_per_km"], s["partial"]) for s in sample["splits"]],
                "zones": [(z["zone"], z["seconds"]) for z in sample["heart_rate"]["zones"]],
                "hr": {k: sample["heart_rate"][k] for k in ("avg_bpm", "max_bpm")},
                "tests": dict(tests),
                "tests_total": sum(tests.values()),
            },
            indent=1,
        )
    )


if __name__ == "__main__":
    main()

"""Render a RunSummary as a console table, a Markdown PR comment, or JSON."""

from __future__ import annotations

import json
import re
from typing import Any

from eval_framework.types import CATEGORIES, EvalResult, RunSummary, Status

MARKER = "<!-- prompt-eval-report -->"
GITHUB_SAFE_LENGTH = 60_000  # GitHub comments are capped at 65,536 chars
ANSWER_PREVIEW = 600

ICONS = {
    Status.PASS: "✅",
    Status.FAIL: "❌",
    Status.UNSTABLE: "⚠️",
    Status.SKIPPED: "⏭️",
    Status.ERROR: "💥",
}
NOUNS = {
    Status.PASS: "passed",
    Status.FAIL: "failed",
    Status.UNSTABLE: "unstable",
    Status.SKIPPED: "skipped",
    Status.ERROR: "errors",
}


def _truncate(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def count_line(summary: RunSummary) -> str:
    counts = summary.counts
    parts = ", ".join(f"{counts[s]} {s.value}" for s in Status)
    return f"{len(summary.results)} case(s): {parts}"


# ---------------------------------------------------------------- console


def console_table(summary: RunSummary, reason_width: int = 80) -> str:
    headers = ("id", "category", "status", "reason")
    rows = [(r.case.id, r.case.category, r.status.value, _truncate(r.reason, reason_width)) for r in summary.results]
    widths = [max(len(h), *(len(row[i]) for row in rows)) if rows else len(h) for i, h in enumerate(headers)]

    def line(cells: tuple[str, ...]) -> str:
        return "  ".join(cell.ljust(width) for cell, width in zip(cells, widths)).rstrip()

    out = [line(headers), line(tuple("-" * w for w in widths))]
    out += [line(row) for row in rows]
    out += ["", count_line(summary)]
    return "\n".join(out)


# ---------------------------------------------------------------- markdown


def _cell(text: str, limit: int = 200) -> str:
    text = _truncate(text, limit)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|")


def _fence(text: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{text}\n{fence}"


def _check_line(check: Any) -> str:
    if check.details.get("error"):
        icon = ICONS[Status.ERROR]
    elif check.details.get("not_run"):
        icon = ICONS[Status.SKIPPED]
    elif check.unstable:
        icon = ICONS[Status.UNSTABLE]
    else:
        icon = ICONS[Status.PASS] if check.passed else ICONS[Status.FAIL]
    votes = check.details.get("votes")
    suffix = f" (votes: {' '.join(votes)})" if votes else ""
    return f"- {icon} `{check.name}`: {_truncate(check.reason, 300)}{suffix}"


def _details_section(results: list[EvalResult]) -> list[str]:
    out = ["<details>", "<summary>Answers and per-check results</summary>", ""]
    for result in results:
        out.append(f"#### `{result.case.id}`: {ICONS[result.status]} {result.status.value}")
        out.append("")
        if result.answer is not None:
            answer = result.answer if len(result.answer) <= ANSWER_PREVIEW else result.answer[:ANSWER_PREVIEW] + " …[truncated]"
            out += [_fence(answer), ""]
        if result.checks:
            out += [_check_line(check) for check in result.checks]
        else:
            out.append(f"- {_truncate(result.reason, 300)}")
        out.append("")
    out.append("</details>")
    return out


def markdown_report(summary: RunSummary, meta: dict[str, Any] | None = None) -> str:
    meta = meta or {}
    counts = summary.counts
    head = [MARKER, f"## {meta.get('title', 'Prompt eval report')}", ""]
    head.append(" · ".join(f"{ICONS[s]} {counts[s]} {NOUNS[s]}" for s in Status) + f" ({len(summary.results)} cases)")
    head.append("")

    unstable = [r.case.id for r in summary.results if r.status is Status.UNSTABLE]
    if unstable:
        head += [
            "> [!WARNING]",
            "> Unstable: the judge's runs disagreed, so these cases neither passed nor failed. "
            "Reword the rubric or the case: " + ", ".join(f"`{case_id}`" for case_id in unstable),
            "",
        ]

    tables: list[str] = []
    for category in CATEGORIES:
        rows = [r for r in summary.results if r.case.category == category]
        if not rows:
            continue
        tables += [f"### {category}", "", "| Case | Status | Reason |", "|---|---|---|"]
        tables += [f"| `{_cell(r.case.id, 100)}` | {ICONS[r.status]} {r.status.value} | {_cell(r.reason)} |" for r in rows]
        tables.append("")

    footer = []
    facts = [f"{key}: {value}" for key, value in meta.items() if key != "title" and value not in (None, "")]
    if facts:
        footer = ["", f"<sub>{_cell(' · '.join(facts), 1000)}</sub>"]

    full = "\n".join(head + tables + _details_section(summary.results) + footer) + "\n"
    if len(full) <= GITHUB_SAFE_LENGTH:
        return full
    note = ["_Answers omitted because the report exceeded GitHub's comment size limit. See the JSON report._"]
    return "\n".join(head + tables + note + footer) + "\n"


# ---------------------------------------------------------------- json


def json_report(summary: RunSummary, meta: dict[str, Any] | None = None) -> str:
    counts = summary.counts
    data = {
        "summary": {
            "total": len(summary.results),
            **{status.value: counts[status] for status in Status},
            "exit_code": summary.exit_code,
        },
        "meta": meta or {},
        "results": [
            {
                "id": r.case.id,
                "suite": r.case.suite,
                "category": r.case.category,
                "target": r.case.target,
                "status": r.status.value,
                "reason": r.reason,
                "duration_s": round(r.duration_s, 3),
                **(
                    {
                        "samples": {"passed": r.sample_counts[0], "run": len(r.attempts)},
                        "attempts": [{"status": a.status.value, "reason": a.reason, "answer": a.answer} for a in r.attempts],
                    }
                    if r.attempts
                    else {}
                ),
                "answer": r.answer,
                "checks": [
                    {
                        "name": c.name,
                        "passed": c.passed,
                        "reason": c.reason,
                        "unstable": c.unstable,
                        "variance": c.variance,
                        "details": c.details,
                    }
                    for c in r.checks
                ],
            }
            for r in summary.results
        ],
    }
    return json.dumps(data, indent=2, default=str, ensure_ascii=False) + "\n"

import json

import pytest

from eval_framework.cli import main
from eval_framework.report import GITHUB_SAFE_LENGTH, MARKER, console_table, markdown_report
from eval_framework.types import CheckResult, EvalResult, RunSummary, Status
from tests.conftest import make_case

PASSING = """
target: echo
cases:
  - id: ok
    category: structural
    prompt_inputs: {answer: "fine"}
    checks: [{type: length, min: 1}]
  - id: skipped_one
    category: structural
    requires: [down]
    prompt_inputs: {answer: "fine"}
    checks: [{type: length, min: 1}]
  - id: judged
    category: judge
    prompt_inputs: {answer: "fine"}
    checks: [{type: judge, rubric: "ok?"}]
"""

FAILING = """
target: echo
cases:
  - id: too_long
    category: numeric_grounding
    prompt_inputs: {answer: "Attendance was 99 | up 5"}
    checks: [{type: numeric_grounding, sources: [answer]}, {type: max_sentences, n: 0}]
"""

ERRORING = """
target: boom
cases:
  - {id: crash, category: structural, checks: [{type: length, min: 1}]}
"""


def run(suite, adapter_path, *extra):
    return main(["run", "--suite", str(suite), "--adapter", str(adapter_path), "--no-judge", *extra])


def test_exit_0_when_everything_passes_or_skips(write_suite, adapter_path, capsys):
    assert run(write_suite(PASSING), adapter_path) == 0
    out = capsys.readouterr()
    assert "3 case(s): 1 pass, 0 fail, 0 unstable, 2 skipped, 0 error" in out.out
    assert "missing dependency: judge (disabled with --no-judge)" in out.out
    assert "[1/3] pass" in out.err


def test_exit_1_on_fail(write_suite, adapter_path):
    assert run(write_suite(FAILING), adapter_path) == 1


def test_exit_1_on_error(write_suite, adapter_path):
    assert run(write_suite(ERRORING), adapter_path) == 1


@pytest.mark.parametrize(
    "suite_text",
    [
        "target: echo\ncases:\n  - {id: a, category: structural, checks: [{type: nope}]}\n",
        "target: typo\ncases:\n  - {id: a, category: structural, checks: [{type: length, min: 1}]}\n",
        "target: echo\ncases:\n  - {id: a, category: structural, requires: [olama], checks: [{type: length, min: 1}]}\n",
    ],
)
def test_exit_2_on_config_error(write_suite, adapter_path, suite_text, capsys):
    assert run(write_suite(suite_text), adapter_path) == 2
    assert "config error" in capsys.readouterr().err


def test_exit_2_when_filter_matches_nothing(write_suite, adapter_path):
    assert run(write_suite(PASSING), adapter_path, "--filter", "zzz") == 2


def test_exit_2_for_duplicate_ids_across_suites(write_suite, adapter_path):
    a, b = write_suite(PASSING, "a.yaml"), write_suite(PASSING, "b.yaml")
    assert main(["run", "--suite", str(a), "--suite", str(b), "--adapter", str(adapter_path)]) == 2


def test_filter_and_report_files(write_suite, adapter_path, tmp_path):
    md, js = tmp_path / "r.md", tmp_path / "r.json"
    code = run(write_suite(PASSING), adapter_path, "--filter", "ok", "--markdown-out", str(md), "--json-out", str(js))
    assert code == 0
    data = json.loads(js.read_text())
    assert data["summary"]["total"] == 1 and data["results"][0]["id"] == "ok"
    assert md.read_text().startswith(MARKER)


# ---------------------------------------------------------------- report rendering


def summary_of(*results):
    return RunSummary(list(results))


def test_markdown_groups_by_category_and_warns_on_unstable():
    report = markdown_report(
        summary_of(
            EvalResult(make_case(case_id="j1", category="judge"), Status.UNSTABLE, "judge: unstable"),
            EvalResult(make_case(case_id="s1"), Status.PASS, "all 1 check(s) passed", answer="hi"),
            EvalResult(make_case(case_id="n1", category="numeric_grounding"), Status.FAIL, "bad | value\nhere"),
        ),
        {"judge": "fake × 3 runs"},
    )
    assert report.startswith(MARKER)
    assert "✅ 1 passed · ❌ 1 failed · ⚠️ 1 unstable · ⏭️ 0 skipped · 💥 0 errors (3 cases)" in report
    assert "> [!WARNING]" in report and "`j1`" in report
    assert report.index("### structural") < report.index("### numeric_grounding") < report.index("### judge")
    assert "bad \\| value here" in report  # pipes escaped, newlines flattened
    assert "<details>" in report and "fake × 3 runs" in report


def test_markdown_answer_fence_survives_backticks():
    report = markdown_report(summary_of(EvalResult(make_case(), Status.PASS, "ok", answer="```python\nx\n```")))
    assert "````text" in report


def test_huge_report_drops_details():
    results = [
        EvalResult(make_case(case_id=f"case_{i}"), Status.PASS, "ok", answer="x" * 600, checks=[CheckResult("length", True, "fine")])
        for i in range(200)
    ]
    report = markdown_report(summary_of(*results))
    assert len(report) <= GITHUB_SAFE_LENGTH
    assert "<details>" not in report and "Answers omitted" in report


def test_console_table_truncates_reasons():
    table = console_table(summary_of(EvalResult(make_case(case_id="x"), Status.FAIL, "r" * 500)), reason_width=40)
    assert "r" * 39 + "…" in table and "r" * 41 not in table

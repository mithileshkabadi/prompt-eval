"""Runner(samples=N): ask a random target several times and gate on the pass rate."""

import io
import json

import pytest

from eval_framework.cli import main
from eval_framework.report import json_report, markdown_report
from eval_framework.runner import ConfigError, Runner
from eval_framework.types import RunSummary, Status
from tests.conftest import make_case

# "ok" passes the length check (max 5); "too long" fails it; "!" makes the target raise.
CHECKS = [{"type": "length", "max": 5}]


def scripted_case(*replies: str, case_id: str = "case"):
    return make_case(checks=CHECKS, prompt_inputs={"script": list(replies)}, target="scripted", case_id=case_id)


def calls(adapter, case) -> int:
    return adapter.SCRIPT_CALLS[tuple(case.prompt_inputs["script"])]


def test_single_sample_is_unchanged(adapter):
    result = Runner(adapter).run_case(scripted_case("too long", "ok", "ok"))
    assert result.status is Status.FAIL and result.attempts == [] and result.sample_counts is None


def test_one_random_failure_still_passes_and_stays_visible(adapter):
    case = scripted_case("ok", "too long", "ok")
    result = Runner(adapter, samples=3).run_case(case)
    assert result.status is Status.PASS
    assert result.sample_counts == (2, 3)
    assert result.reason.startswith("2/3 sample(s) passed, 2 of 3 needed")
    assert "sample 2 fail: length" in result.reason
    assert result.answer == "ok"


def test_stops_as_soon_as_enough_samples_pass(adapter):
    case = scripted_case("ok", "ok", "ok")
    result = Runner(adapter, samples=3).run_case(case)
    assert result.status is Status.PASS and result.sample_counts == (2, 2) and calls(adapter, case) == 2


def test_stops_as_soon_as_passing_is_impossible(adapter):
    case = scripted_case("too long", "too long", "ok")
    result = Runner(adapter, samples=3).run_case(case)
    assert result.status is Status.FAIL and result.sample_counts == (0, 2) and calls(adapter, case) == 2
    assert result.reason.startswith("0/2 sample(s) passed, 2 of 3 needed; sample 1: length")
    assert result.answer == "too long" and result.checks and not result.checks[0].passed


def test_mostly_failing_case_fails(adapter):
    result = Runner(adapter, samples=3).run_case(scripted_case("ok", "too long", "too long"))
    assert result.status is Status.FAIL and result.sample_counts == (1, 3)


def test_min_pass_rate(adapter):
    strict = Runner(adapter, samples=3, min_pass_rate=1.0)
    assert strict.required_passes == 3
    assert strict.run_case(scripted_case("ok", "ok", "too long", case_id="a")).status is Status.FAIL
    lenient = Runner(adapter, samples=3, min_pass_rate=0.3)
    assert lenient.required_passes == 1
    assert lenient.run_case(scripted_case("too long", "ok", "x" * 9, case_id="b")).status is Status.PASS
    assert Runner(adapter, samples=4).required_passes == 3  # strict majority
    assert Runner(adapter, samples=4, min_pass_rate=0.5).required_passes == 2


def test_error_outranks_fail_when_the_case_does_not_pass(adapter):
    result = Runner(adapter, samples=3).run_case(scripted_case("too long", "!", "ok"))
    assert result.status is Status.ERROR and "sample 2: target raised RuntimeError: timeout" in result.reason


def test_a_passing_majority_absorbs_an_error(adapter):
    result = Runner(adapter, samples=3).run_case(scripted_case("!", "ok", "ok"))
    assert result.status is Status.PASS and "sample 1 error" in result.reason


def test_skipped_case_is_not_sampled(adapter):
    result = Runner(adapter, samples=3).run_case(make_case(requires=("down",)))
    assert result.status is Status.SKIPPED and result.attempts == []


def test_invalid_settings():
    with pytest.raises(ConfigError):
        Runner(None, samples=0)
    with pytest.raises(ConfigError):
        Runner(None, samples=3, min_pass_rate=0)


def test_progress_and_reports_show_the_sample_tally(adapter):
    stream = io.StringIO()
    runner = Runner(adapter, samples=3, progress=stream)
    summary = runner.run([scripted_case("ok", "too long", "ok", case_id="flaky")])
    assert stream.getvalue().rstrip().endswith("2/3 samples")
    data = json.loads(json_report(summary))
    row = data["results"][0]
    assert row["samples"] == {"passed": 2, "run": 3}
    assert [a["status"] for a in row["attempts"]] == ["pass", "fail", "pass"]
    assert "2/3 sample(s) passed" in markdown_report(summary)
    assert summary.exit_code == 0


def test_cli_samples_flag(adapter_path, write_suite, tmp_path):
    suite = write_suite(
        """
        target: scripted
        defaults: {category: structural}
        cases:
          - id: flaky
            prompt_inputs: {script: ["ok", "too long", "ok"]}
            checks: [{type: length, max: 5}]
        """
    )
    out = tmp_path / "r.json"
    args = ["run", "--suite", str(suite), "--adapter", str(adapter_path), "--no-judge", "--json-out", str(out)]
    assert main([*args, "--samples", "3"]) == 0
    assert json.loads(out.read_text())["meta"]["samples"] == "2 of 3 must pass"


def test_cli_single_sample_fails_the_same_flaky_case(adapter_path, write_suite):
    suite = write_suite(
        """
        target: scripted
        defaults: {category: structural}
        cases:
          - id: flaky
            prompt_inputs: {script: ["too long", "ok", "ok"]}
            checks: [{type: length, max: 5}]
        """
    )
    assert main(["run", "--suite", str(suite), "--adapter", str(adapter_path), "--no-judge"]) == 1

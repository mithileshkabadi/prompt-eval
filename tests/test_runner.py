import io

import pytest

from eval_framework.runner import ConfigError, Runner, aggregate, load_adapter
from eval_framework.types import CheckResult, Status
from tests.conftest import FakeJudge, make_case

YES = "VERDICT: YES\nREASON: fine"
NO = "VERDICT: NO\nREASON: bad"


def result(passed=True, unstable=False, **details):
    return CheckResult("c", passed, "r", unstable=unstable, details=details)


@pytest.mark.parametrize(
    ("checks", "expected"),
    [
        ([result(), result()], Status.PASS),
        ([result(), result(passed=False)], Status.FAIL),
        ([result(passed=False), result(error=True, passed=False)], Status.ERROR),
        ([result(), result(unstable=True)], Status.UNSTABLE),
        ([result(unstable=True, passed=False)], Status.UNSTABLE),  # unstable is not a fail
        ([result(passed=False), result(unstable=True)], Status.FAIL),  # a real fail outranks unstable
        ([result(error=True, passed=False), result(unstable=True)], Status.ERROR),
    ],
)
def test_aggregate_order(checks, expected):
    assert aggregate(checks)[0] is expected


def test_pass(adapter):
    outcome = Runner(adapter).run_case(make_case())
    assert outcome.status is Status.PASS and outcome.answer == "hello"


def test_fail_reason_names_the_check(adapter):
    case = make_case(checks=[{"type": "length", "max": 2}])
    outcome = Runner(adapter).run_case(case)
    assert outcome.status is Status.FAIL and outcome.reason.startswith("length: 5 chars")


def test_target_raising_or_returning_non_str_is_error(adapter):
    raised = Runner(adapter).run_case(make_case(target="boom"))
    assert raised.status is Status.ERROR and "RuntimeError: kaboom" in raised.reason
    wrong_type = Runner(adapter).run_case(make_case(target="not_a_string"))
    assert wrong_type.status is Status.ERROR and "returned int" in wrong_type.reason


def test_target_gets_a_copy_of_the_inputs(adapter):
    case = make_case(target="mutate")
    Runner(adapter).run_case(case)
    assert case.prompt_inputs["answer"] == "hello"


def test_misconfigured_check_is_error(adapter):
    outcome = Runner(adapter).run_case(make_case(checks=[{"type": "matches_regex", "pattern": "("}]))
    assert outcome.status is Status.ERROR


def test_missing_dependency_skips_with_reason(adapter):
    outcome = Runner(adapter).run_case(make_case(requires=("down",)))
    assert outcome.status is Status.SKIPPED
    assert outcome.reason == "missing dependency: down (service is down)"


def test_probe_that_raises_skips(adapter):
    outcome = Runner(adapter).run_case(make_case(requires=("raises",)))
    assert outcome.status is Status.SKIPPED and "ConnectionError: refused" in outcome.reason


def test_probe_results_are_cached(adapter):
    runner = Runner(adapter)
    runner.run([make_case(requires=("up",), case_id=f"c{i}") for i in range(3)])
    assert adapter.PROBE_CALLS["up"] == 1


JUDGE_CHECK = {"type": "judge", "rubric": "Is it fine?"}


def test_judge_case_is_skipped_when_judge_unavailable(adapter):
    judge = FakeJudge(ok=False, detail="llama3.2:3b not pulled on http://localhost:11434")
    outcome = Runner(adapter, judge=judge).run_case(make_case(checks=[JUDGE_CHECK], category="judge"))
    assert outcome.status is Status.SKIPPED
    assert outcome.reason == "missing dependency: judge (llama3.2:3b not pulled on http://localhost:11434)"


def test_no_judge_skips_judge_cases(adapter):
    runner = Runner(adapter, judge=None, judge_disabled_reason="disabled with --no-judge")
    outcome = runner.run_case(make_case(checks=[JUDGE_CHECK], category="judge"))
    assert outcome.status is Status.SKIPPED and "disabled with --no-judge" in outcome.reason


def test_judge_runs_after_deterministic_checks_pass(adapter):
    judge = FakeJudge([YES])
    case = make_case(checks=[JUDGE_CHECK, {"type": "length", "min": 1}], category="judge")
    outcome = Runner(adapter, judge=judge).run_case(case)
    assert outcome.status is Status.PASS
    assert [c.name for c in outcome.checks] == ["length", "judge"]  # deterministic first
    assert len(judge.prompts) == 3


def test_judge_is_not_run_when_a_deterministic_check_fails(adapter):
    judge = FakeJudge([YES])
    case = make_case(checks=[{"type": "length", "max": 1}, JUDGE_CHECK], category="judge")
    outcome = Runner(adapter, judge=judge).run_case(case)
    assert outcome.status is Status.FAIL
    assert judge.prompts == []
    assert outcome.checks[-1].details == {"not_run": True}
    assert "judge" not in outcome.reason  # not_run checks do not count as failures


def test_unstable_judge_makes_case_unstable(adapter):
    outcome = Runner(adapter, judge=FakeJudge([YES, YES, NO])).run_case(make_case(checks=[JUDGE_CHECK], category="judge"))
    assert outcome.status is Status.UNSTABLE


def test_validate_catches_typos(adapter):
    cases = [
        make_case(target="ecoh", case_id="bad_target"),
        make_case(requires=("olama",), case_id="bad_tag"),
        make_case(requires=("judge", "up"), case_id="fine"),
    ]
    with pytest.raises(ConfigError) as info:
        Runner(adapter).validate(cases)
    message = str(info.value)
    assert "'bad_target': adapter has no function 'ecoh'" in message
    assert "'bad_tag': requires 'olama'" in message
    assert "fine" not in message


def test_progress_lines(adapter):
    stream = io.StringIO()
    Runner(adapter, progress=stream).run([make_case(case_id="ok"), make_case(target="boom", case_id="bad")])
    lines = stream.getvalue().splitlines()
    assert lines[0].startswith("[1/2] pass") and "ok (" in lines[0]
    assert lines[1].startswith("[2/2] error") and "kaboom" in lines[1]


def test_load_adapter_errors(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_adapter(tmp_path / "missing.py")
    broken = tmp_path / "broken.py"
    broken.write_text("import does_not_exist_anywhere\n")
    with pytest.raises(ConfigError, match="failed to import"):
        load_adapter(broken)

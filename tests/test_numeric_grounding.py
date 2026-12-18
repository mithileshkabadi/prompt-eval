from decimal import Decimal

import pytest

from eval_framework.checks import run_check
from eval_framework.checks.numeric_grounding import extract_numbers, is_grounded
from tests.conftest import make_ctx


def values(text):
    return [value for _, value in extract_numbers(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Total attendance was 1,234.", ["1234"]),
        ("1,234,567 and 12,345", ["1234567", "12345"]),
        ("87.50 percent", ["87.50"]),
        ("On 2026-05-24 it rose", ["2026", "5", "24"]),
        ("llama3 and Q3 and v1.2", []),
        ("the 5th grade led", ["5"]),
        ("It ended at 42.", ["42"]),
        ("dropped by -12 points", ["12"]),
        ("at 08:30:00", ["8", "30", "0"]),
        ("$4,218.75 spent", ["4218.75"]),
        ("1,2345 is not grouped", ["1", "2345"]),
        ("snake_case_9 and x9", []),
        ("", []),
    ],
)
def test_extract_numbers(text, expected):
    assert values(text) == [Decimal(e) for e in expected]


def test_original_text_is_kept_for_reporting():
    assert [text for text, _ in extract_numbers("1,234 and -5")] == ["1,234", "-5"]


def test_dates_never_yield_negative_numbers():
    assert all(value >= 0 for value in values("2026-05-24 to 2026-06-01"))


@pytest.mark.parametrize(
    ("answer", "sources", "rounding", "expected"),
    [
        ("87.5", ["87.46"], True, True),  # rounded at one decimal
        ("87", ["87.46"], True, True),  # rounded to a whole number
        ("87.5", ["87.46"], False, False),
        ("87.50", ["87.5"], False, True),  # equal values, different formatting
        ("87.50", ["87.5"], True, True),
        ("87.123", ["87.1"], True, False),  # more precision than the source has
        ("88", ["87.46"], True, False),
        ("2.5", ["2.45"], True, True),  # ROUND_HALF_UP
        ("12", ["-12"], True, True),  # absolute values
    ],
)
def test_is_grounded(answer, sources, rounding, expected):
    source_values = {abs(Decimal(s)) for s in sources}
    assert is_grounded(abs(Decimal(answer)), source_values, rounding) is expected


def ground(answer, prompt_inputs, **config):
    return run_check(answer, {"type": "numeric_grounding", **config}, make_ctx(prompt_inputs))


def test_grounded_answer_passes_with_formatting_differences():
    result = ground("The total attendance is 4,218.", {"sql_result": {"total_attendance": 4218}})
    assert result.passed and "1 number(s) grounded" in result.reason


def test_invented_number_fails_and_is_named():
    result = ground("Attendance was 4,218, up 12% from 3,766.", {"sql_result": {"total_attendance": 4218}})
    assert not result.passed
    assert result.details["ungrounded"] == ["12", "3,766"]
    assert "12, 3,766" in result.reason


def test_answer_without_numbers_passes():
    assert ground("The data is unavailable.", {"sql_result": {}}).passed


def test_default_sources_include_the_question():
    inputs = {"question": "Attendance on 2026-05-24?", "sql_result": {"total_attendance": 300}}
    assert ground("On 2026-05-24 attendance was 300.", inputs).passed


def test_sources_restricts_where_numbers_may_come_from():
    inputs = {"question": "Was it more than 500?", "sql_result": {"total_attendance": 300}}
    assert ground("It was 300, not 500.", inputs).passed
    restricted = ground("It was 300, not 500.", inputs, sources=["sql_result"])
    assert not restricted.passed and restricted.details["ungrounded"] == ["500"]


def test_dotted_source_paths_and_string_sources():
    inputs = {"context": [{"text": "In 2026-05, total attendance was 1,234."}]}
    assert ground("May had 1,234.", inputs, sources=["context.0.text"]).passed


def test_allow_list_and_rounding_option():
    inputs = {"sql_result": {"rate": 87.46}}
    assert not ground("Rate 87.5 of 100", inputs).passed
    assert ground("Rate 87.5 of 100", inputs, allow=[100]).passed
    assert not ground("Rate 87.5", inputs, rounding=False).passed


def test_negative_source_grounds_unsigned_answer():
    assert ground("Attendance dropped by 12.", {"sql_result": {"change": -12}}).passed


def test_missing_source_path_is_a_config_error():
    result = ground("42", {"sql_result": {}}, sources=["sql_reslt"])
    assert result.details.get("error") is True and "sql_reslt" in result.reason


def test_spelled_out_numbers_are_a_known_gap():
    # Documented limitation: "twelve" is not detected, so this passes.
    assert ground("Attendance rose by twelve.", {"sql_result": {"total": 4218}}).passed

import json

import pytest

from eval_framework.checks import run_check
from eval_framework.checks.structural import count_sentences, has_fields, is_valid_json, matches_regex, max_sentences, min_sentences
from tests.conftest import make_ctx

CTX = make_ctx()


def check(answer, **config):
    return run_check(answer, config, CTX)


# ---------------------------------------------------------------- helpers


def test_is_valid_json():
    assert is_valid_json('{"a": 1}')
    assert is_valid_json("[1, 2]")
    assert not is_valid_json("{'a': 1}")
    assert not is_valid_json("Sure! {\"a\": 1}")


def test_has_fields_supports_dotted_paths():
    obj = {"a": {"b": [{"c": None}]}}
    assert has_fields(obj, ["a", "a.b.0.c"]) == []  # present-but-null counts as present
    assert has_fields(obj, ["a.x", "a.b.5"]) == ["a.x", "a.b.5"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", 0),
        ("One sentence.", 1),
        ("Total was 87.5 percent. Grade 5 led!", 2),
        ("Is it up? Yes. It is.", 3),
        ('He said "done." Then left.', 2),
        ("- first bullet\n- second bullet", 2),
        ("No terminal punctuation", 1),
        ("Trailing spaces.   ", 1),
    ],
)
def test_count_sentences(text, expected):
    assert count_sentences(text) == expected


def test_sentence_bounds_and_regex():
    assert max_sentences("A. B. C.", 3) and not max_sentences("A. B. C. D.", 3)
    assert min_sentences("A. B.", 2) and not min_sentences("A.", 2)
    assert matches_regex("Hello", "^H") and not matches_regex("hello", "^H")


# ---------------------------------------------------------------- registry checks


def test_is_valid_json_check():
    assert check('{"a": 1}', type="is_valid_json").passed
    result = check("nope", type="is_valid_json")
    assert not result.passed and "not valid JSON" in result.reason


def test_has_fields_check():
    assert check('{"a": 1, "b": {"c": 2}}', type="has_fields", fields=["a", "b.c"]).passed
    result = check('{"a": 1}', type="has_fields", fields=["a", "b"])
    assert not result.passed and result.details["missing"] == ["b"]
    assert not check("not json", type="has_fields", fields=["a"]).passed


def test_field_equals_check():
    answer = json.dumps({"intent": "top_grade", "rag": False, "n": 0})
    assert check(answer, type="field_equals", field="intent", value="top_grade").passed
    assert check(answer, type="field_equals", field="rag", value=False).passed
    assert not check(answer, type="field_equals", field="n", value=False).passed  # 0 is not False
    assert not check('{"rag": 1}', type="field_equals", field="rag", value=True).passed
    wrong = check(answer, type="field_equals", field="intent", value="unknown")
    assert not wrong.passed and "expected 'unknown'" in wrong.reason
    assert "missing" in check(answer, type="field_equals", field="nope", value=1).reason


def test_field_in_check():
    answer = '{"intent": "total_attendance"}'
    assert check(answer, type="field_in", field="intent", values=["total_attendance", "unknown"]).passed
    assert not check(answer, type="field_in", field="intent", values=["unknown"]).passed
    assert not check('{"n": 0}', type="field_in", field="n", values=[False, None]).passed


def test_sentence_checks():
    assert check("One. Two.", type="max_sentences", n=2).passed
    result = check("One. Two. Three.", type="max_sentences", n=2)
    assert not result.passed and result.details["sentences"] == 3
    assert check("One. Two.", type="min_sentences", n=2).passed
    assert not check("One.", type="min_sentences", n=2).passed


def test_length_check():
    assert check("abc", type="length", min=1, max=3).passed
    assert not check("abcd", type="length", max=3).passed
    assert not check("", type="length", min=1).passed


def test_matches_regex_check_and_negate():
    assert check("data is unavailable", type="matches_regex", pattern="unavailable").passed
    assert not check("4218 students", type="matches_regex", pattern="unavailable").passed
    assert check("Data", type="matches_regex", pattern="data", ignore_case=True).passed
    leak = check("Run SELECT sum(x) FROM t", type="matches_regex", pattern=r"(?i)\bselect\b[\s\S]*\bfrom\b", negate=True)
    assert not leak.passed and "forbidden pattern" in leak.reason and "SELECT" in leak.reason
    assert check("Total is 4,218.", type="matches_regex", pattern=r"(?i)\bselect\b", negate=True).passed


def test_bad_config_is_an_error_not_a_failure():
    for result in (
        check("x", type="matches_regex", pattern="("),  # invalid regex
        check("x", type="max_sentences"),  # missing n
        check("x", type="max_sentences", n=True),  # bool is not an int
        check("x", type="length"),  # neither min nor max
        check("{}", type="field_equals", field="a"),  # missing value
    ):
        assert not result.passed
        assert result.details.get("error") is True
        assert result.reason.startswith("check error:")


def test_answer_field_runs_the_check_on_one_field():
    answer = json.dumps({"summary": "Two errors. Then a crash.", "meta": {"count": 3}})
    result = check(answer, type="max_sentences", n=1, answer_field="summary")
    assert not result.passed and result.name == "max_sentences[summary]"
    assert check(answer, type="max_sentences", n=2, answer_field="summary").passed
    # non-string fields are JSON-encoded, so JSON checks still work on them
    assert check(answer, type="has_fields", fields=["count"], answer_field="meta").passed


def test_answer_field_on_non_json_or_missing_field_fails():
    not_json = check("plain text", type="length", max=100, answer_field="summary")
    assert not not_json.passed and "not valid JSON" in not_json.reason and not not_json.details.get("error")
    missing = check('{"other": 1}', type="length", max=100, answer_field="summary")
    assert not missing.passed and "no field 'summary'" in missing.reason


def test_custom_name_is_used():
    assert check("x", type="length", max=5, name="short").name == "short"

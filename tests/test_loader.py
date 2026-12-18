import pytest

from eval_framework.loader import SuiteError, load_path

VALID = """
suite: demo
target: echo
defaults:
  category: structural
  requires: [up]
  checks:
    - type: length
      min: 1
cases:
  - id: first
    prompt_inputs: {answer: "hi"}
    checks:
      - type: matches_regex
        pattern: "h"
  - id: second
    category: judge
    requires: []
    target: other
    prompt_inputs: {answer: "yo"}
"""


def test_valid_suite_merges_defaults(write_suite):
    first, second = load_path(write_suite(VALID))
    assert first.suite == "demo"
    assert first.target == "echo"
    assert first.requires == ("up",)
    assert [c["type"] for c in first.checks] == ["length", "matches_regex"]
    assert second.category == "judge"
    assert second.requires == ()
    assert second.target == "other"
    assert [c["type"] for c in second.checks] == ["length"]


def test_suite_name_defaults_to_file_stem(write_suite):
    path = write_suite("target: echo\ncases:\n  - {id: a, category: structural, checks: [{type: length, max: 5}]}\n", "routing.yaml")
    assert load_path(path)[0].suite == "routing"


def test_requires_accepts_a_single_string(write_suite):
    path = write_suite("target: echo\ncases:\n  - {id: a, category: structural, requires: up, checks: [{type: length, max: 5}]}\n")
    assert load_path(path)[0].requires == ("up",)


def test_directory_loads_yaml_files_sorted(write_suite, tmp_path):
    write_suite("target: echo\ncases:\n  - {id: b, category: structural, checks: [{type: length, max: 5}]}\n", "b.yaml")
    write_suite("target: echo\ncases:\n  - {id: a, category: structural, checks: [{type: length, max: 5}]}\n", "a.yml")
    (tmp_path / "notes.txt").write_text("ignored")
    assert [c.id for c in load_path(tmp_path)] == ["a", "b"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("cases: [", "invalid YAML"),
        ("just a string", "expected a mapping with a 'cases' list"),
        ("target: echo\ndefaults: [1]\ncases: []", "'defaults' must be a mapping"),
        ("target: echo\ncases:\n  - not-a-mapping", "expected a mapping"),
        ("target: echo\ncases:\n  - {category: structural}", "missing string 'id'"),
        ("cases:\n  - {id: a, category: structural, checks: [{type: length, max: 1}]}", "no 'target'"),
        ("target: echo\ncases:\n  - {id: a, category: vibes, checks: [{type: length, max: 1}]}", "category must be one of"),
        ("target: echo\ncases:\n  - {id: a, category: structural, prompt_inputs: [1], checks: [{type: length, max: 1}]}", "'prompt_inputs' must be a mapping"),
        ("target: echo\ncases:\n  - {id: a, category: structural, requires: [1], checks: [{type: length, max: 1}]}", "'requires' must be a list of strings"),
        ("target: echo\ncases:\n  - {id: a, category: structural}", "no checks configured"),
        ("target: echo\ncases:\n  - {id: a, category: structural, checks: [{pattern: x}]}", "every check needs a 'type'"),
        ("target: echo\ncases:\n  - {id: a, category: structural, checks: [{type: is_vaild_json}]}", "unknown check type 'is_vaild_json'"),
        ("target: echo\ncases:\n  - {id: a, category: judge, checks: [{type: judge, rubric: x, negate: true}]}", "'negate' is not supported on judge"),
        ("target: echo\ncases:\n  - {id: a, category: structural, checks: [{type: length, max: 1, negate: true}]}", "'negate' is not supported on length"),
        ("target: echo\ncases:\n  - {id: a, category: structural, checks: [{type: has_fields, fields: [x], negate: false}]}", "'negate' is not supported on has_fields"),
    ],
)
def test_invalid_suites_are_rejected(write_suite, text, message):
    with pytest.raises(SuiteError, match=message):
        load_path(write_suite(text))


def test_negate_is_allowed_on_matches_regex(write_suite):
    path = write_suite("target: echo\ncases:\n  - {id: a, category: structural, checks: [{type: matches_regex, pattern: x, negate: true}]}\n")
    assert load_path(path)[0].checks[0]["negate"] is True


def test_duplicate_ids_across_files_are_rejected(write_suite, tmp_path):
    case = "target: echo\ncases:\n  - {id: same, category: structural, checks: [{type: length, max: 5}]}\n"
    write_suite(case, "a.yaml")
    write_suite(case, "b.yaml")
    with pytest.raises(SuiteError, match="Duplicate case id 'same'"):
        load_path(tmp_path)


def test_missing_path_and_empty_directory(tmp_path):
    with pytest.raises(SuiteError, match="does not exist"):
        load_path(tmp_path / "nope.yaml")
    with pytest.raises(SuiteError, match="No .yaml suite files"):
        load_path(tmp_path)

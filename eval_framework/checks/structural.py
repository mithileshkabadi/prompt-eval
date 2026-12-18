"""Deterministic structural checks. Plain Python, no model calls.

The module-level helpers (is_valid_json, has_fields, max_sentences,
matches_regex, ...) are usable on their own; the *_check functions adapt them
to the registry signature (answer, config, ctx) -> CheckResult.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

from eval_framework.checks.base import MISSING, CheckContext, get_path
from eval_framework.types import CheckResult

# A sentence ends at . ! or ? (optionally followed by closing quotes/brackets)
# and then whitespace. Decimals such as 87.5 never split. Newlines also split,
# so each bullet or line of a list counts as one sentence.
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])[\"'”’)\]]*\s+|\n+")
_WORD = re.compile(r"\w")


# ---------------------------------------------------------------- helpers


def is_valid_json(text: str) -> bool:
    try:
        json.loads(text)
    except (TypeError, ValueError):
        return False
    return True


def has_fields(obj: Any, required_fields: Iterable[str]) -> list[str]:
    """Return the required fields (dotted paths allowed) missing from obj."""
    return [name for name in required_fields if get_path(obj, name) is MISSING]


def count_sentences(text: str) -> int:
    return sum(1 for segment in _SENTENCE_BREAK.split(text.strip()) if _WORD.search(segment))


def max_sentences(text: str, n: int) -> bool:
    return count_sentences(text) <= n


def min_sentences(text: str, n: int) -> bool:
    return count_sentences(text) >= n


def matches_regex(text: str, pattern: str, flags: int = 0) -> bool:
    return re.search(pattern, text, flags) is not None


def same_value(actual: Any, expected: Any) -> bool:
    """Equality where booleans only equal booleans (in Python, 0 == False and 1 == True)."""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    return actual == expected


# ---------------------------------------------------------------- registry adapters


def _parse_json(answer: str, label: str) -> tuple[Any, CheckResult | None]:
    try:
        return json.loads(answer), None
    except (TypeError, ValueError) as exc:
        return None, CheckResult(label, False, f"answer is not valid JSON ({exc})")


def is_valid_json_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    label = config.get("name", "is_valid_json")
    _, error = _parse_json(answer, label)
    return error or CheckResult(label, True, "valid JSON")


def has_fields_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    label = config.get("name", "has_fields")
    fields = _require(config, "fields", list)
    obj, error = _parse_json(answer, label)
    if error:
        return error
    missing = has_fields(obj, fields)
    if missing:
        return CheckResult(label, False, f"missing field(s): {', '.join(missing)}", details={"missing": missing})
    return CheckResult(label, True, f"has {', '.join(fields)}")


def field_equals_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    label = config.get("name", "field_equals")
    field = _require(config, "field", str)
    if "value" not in config:
        raise ValueError("field_equals needs 'value'")
    expected = config["value"]
    obj, error = _parse_json(answer, label)
    if error:
        return error
    actual = get_path(obj, field)
    if actual is MISSING:
        return CheckResult(label, False, f"field '{field}' is missing")
    if not same_value(actual, expected):
        return CheckResult(label, False, f"{field} = {actual!r}, expected {expected!r}", details={"actual": actual})
    return CheckResult(label, True, f"{field} = {actual!r}")


def field_in_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    label = config.get("name", "field_in")
    field = _require(config, "field", str)
    allowed = _require(config, "values", list)
    obj, error = _parse_json(answer, label)
    if error:
        return error
    actual = get_path(obj, field)
    if actual is MISSING:
        return CheckResult(label, False, f"field '{field}' is missing")
    if not any(same_value(actual, value) for value in allowed):
        return CheckResult(label, False, f"{field} = {actual!r}, expected one of {allowed!r}", details={"actual": actual})
    return CheckResult(label, True, f"{field} = {actual!r}")


def max_sentences_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    label = config.get("name", "max_sentences")
    limit = _require(config, "n", int)
    count = count_sentences(answer)
    return CheckResult(label, count <= limit, f"{count} sentence(s), max {limit}", details={"sentences": count})


def min_sentences_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    label = config.get("name", "min_sentences")
    limit = _require(config, "n", int)
    count = count_sentences(answer)
    return CheckResult(label, count >= limit, f"{count} sentence(s), min {limit}", details={"sentences": count})


def length_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    label = config.get("name", "length")
    low, high = config.get("min"), config.get("max")
    if low is None and high is None:
        raise ValueError("length needs 'min' and/or 'max' (characters)")
    size = len(answer)
    ok = (low is None or size >= low) and (high is None or size <= high)
    bounds = f"[{low if low is not None else 0}, {high if high is not None else '∞'}]"
    return CheckResult(label, ok, f"{size} chars, allowed {bounds}", details={"chars": size})


def matches_regex_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    """Pass when the pattern is found; with `negate: true`, pass when it is absent."""
    label = config.get("name", "matches_regex")
    pattern = _require(config, "pattern", str)
    flags = re.IGNORECASE if config.get("ignore_case") else 0
    match = re.search(pattern, answer, flags)
    if config.get("negate"):
        if match:
            return CheckResult(label, False, f"forbidden pattern /{pattern}/ found: {_snippet(answer, match)}")
        return CheckResult(label, True, f"forbidden pattern /{pattern}/ absent")
    if match:
        return CheckResult(label, True, f"found /{pattern}/: {_snippet(answer, match)}")
    return CheckResult(label, False, f"pattern /{pattern}/ not found")


def _snippet(text: str, match: re.Match, pad: int = 25) -> str:
    start, end = max(0, match.start() - pad), min(len(text), match.end() + pad)
    body = text[start:end].replace("\n", " ")
    return f"“{'…' if start else ''}{body}{'…' if end < len(text) else ''}”"


def _require(config: dict, key: str, kind: type) -> Any:
    value = config.get(key)
    if not isinstance(value, kind) or isinstance(value, bool) and kind is int:
        raise ValueError(f"{config.get('type')} needs '{key}' ({kind.__name__})")
    return value

"""The "do not invent numbers" check.

Every number in the answer must appear in the source data, the case's
`prompt_inputs` or a chosen part of them. Formatting differences are ignored:
`1,234` matches `1234`, and `87.50` matches `87.5`.

Matching rules:
- Values are compared as absolute `Decimal`s, so "dropped by 12" is grounded
  by a source value of -12.
- Rounding is accepted by default. An answer number with d decimals is
  grounded if some source value rounds to it at d decimals (ROUND_HALF_UP), so
  a source 87.46 grounds an answer 87.5 or 87. Set `rounding: false` to
  require exact values.

Config:
    sources:  dotted paths into prompt_inputs (default: all inputs). Strings
              are scanned as they are; other values are JSON-encoded first.
    allow:    numbers that are always accepted, e.g. [1, 100].
    rounding: true (default) or false.

Known limitation: spelled-out numbers ("twelve") are not detected.
"""

from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from eval_framework.checks.base import MISSING, CheckContext, get_path
from eval_framework.types import CheckResult

# No match right after a letter, digit, underscore or dot, so "llama3", "Q3"
# and "v1.2" yield nothing. Comma groups must be exactly three digits. A
# trailing sentence period is not a fraction because a digit must follow it.
# In "2026-05-24" the hyphens follow digits, so they never read as minus signs.
NUMBER_RE = re.compile(r"(?<![\w.])(?P<sign>-)?(?P<int>\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?P<frac>\.\d+)?")


def extract_numbers(text: str) -> list[tuple[str, Decimal]]:
    """Return (original text, absolute value) for every number in text."""
    found = []
    for match in NUMBER_RE.finditer(text):
        digits = match.group("int").replace(",", "") + (match.group("frac") or "")
        found.append((match.group(0), abs(Decimal(digits))))
    return found


def is_grounded(value: Decimal, sources: set[Decimal], rounding: bool = True) -> bool:
    if value in sources:
        return True
    if not rounding:
        return False
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):  # NaN or infinity, which the regex never produces
        return False
    quantum = Decimal(1).scaleb(min(exponent, 0))
    for source in sources:
        try:
            if source.quantize(quantum, rounding=ROUND_HALF_UP) == value:
                return True
        except InvalidOperation:  # too many digits for the decimal context
            continue
    return False


def source_text(prompt_inputs: dict[str, Any], paths: list[str] | None) -> str:
    """Collect the text to scan for source numbers."""
    if paths is None:
        values = [prompt_inputs]
    else:
        values = []
        for path in paths:
            value = get_path(prompt_inputs, path)
            if value is MISSING:
                raise ValueError(f"numeric_grounding source '{path}' is not in prompt_inputs")
            values.append(value)
    return "\n".join(value if isinstance(value, str) else json.dumps(value, default=str) for value in values)


def numeric_grounding_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    label = config.get("name", "numeric_grounding")
    paths = config.get("sources")
    if paths is not None and (not isinstance(paths, list) or not all(isinstance(p, str) for p in paths)):
        raise ValueError("numeric_grounding 'sources' must be a list of dotted paths")
    allow = config.get("allow", [])
    if not isinstance(allow, list):
        raise ValueError("numeric_grounding 'allow' must be a list of numbers")
    rounding = config.get("rounding", True)

    sources = {value for _, value in extract_numbers(source_text(ctx.case.prompt_inputs, paths))}
    sources |= {abs(Decimal(str(number).replace(",", ""))) for number in allow}

    answer_numbers = extract_numbers(answer)
    if not answer_numbers:
        return CheckResult(label, True, "no numbers in the answer", details={"answer_numbers": []})

    ungrounded: list[str] = []
    for text, value in answer_numbers:
        if not is_grounded(value, sources, rounding) and text not in ungrounded:
            ungrounded.append(text)

    details = {"answer_numbers": [text for text, _ in answer_numbers], "ungrounded": ungrounded}
    if ungrounded:
        return CheckResult(label, False, f"ungrounded number(s) not in the source data: {', '.join(ungrounded)}", details=details)
    return CheckResult(label, True, f"all {len(answer_numbers)} number(s) grounded", details=details)

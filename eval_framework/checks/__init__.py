"""Check registry and the single entry point the runner uses to run a check.

Every check has the signature (answer: str, config: dict, ctx: CheckContext)
-> CheckResult. A check signals a misconfiguration or an infrastructure
failure by raising; run_check turns that into an error result, which the
runner reports as `error`, not `fail`.

Generic option for every check:
    answer_field: dotted path. Parse the answer as JSON and run the check on
                  that field only. Non-string fields are JSON-encoded. If the
                  answer is not JSON or lacks the field, the check fails.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from eval_framework.checks import judge, numeric_grounding, structural
from eval_framework.checks.base import MISSING, CheckContext, get_path
from eval_framework.types import CheckResult

CheckFn = Callable[[str, dict, CheckContext], CheckResult]

REGISTRY: dict[str, CheckFn] = {
    "is_valid_json": structural.is_valid_json_check,
    "has_fields": structural.has_fields_check,
    "field_equals": structural.field_equals_check,
    "field_in": structural.field_in_check,
    "max_sentences": structural.max_sentences_check,
    "min_sentences": structural.min_sentences_check,
    "length": structural.length_check,
    "matches_regex": structural.matches_regex_check,
    "numeric_grounding": numeric_grounding.numeric_grounding_check,
    "judge": judge.judge_check,
}

# Checks that call a model. The runner runs these last, and only when every
# deterministic check passed.
NON_DETERMINISTIC = frozenset({"judge"})


def is_deterministic(config: dict) -> bool:
    return config.get("type") not in NON_DETERMINISTIC


def check_label(config: dict) -> str:
    if config.get("name"):
        return str(config["name"])
    label = str(config.get("type", "check"))
    if config.get("answer_field"):
        label += f"[{config['answer_field']}]"
    return label


def run_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    label = check_label(config)
    config = {**config, "name": label}
    try:
        text = answer
        path = config.get("answer_field")
        if path is not None:
            if not isinstance(path, str) or not path:
                raise ValueError("'answer_field' must be a dotted path")
            try:
                obj = json.loads(answer)
            except (TypeError, ValueError):
                return CheckResult(label, False, f"answer is not valid JSON, so '{path}' cannot be read")
            value = get_path(obj, path)
            if value is MISSING:
                return CheckResult(label, False, f"answer has no field '{path}'")
            text = value if isinstance(value, str) else json.dumps(value)
        return REGISTRY[config["type"]](text, config, ctx)
    except Exception as exc:  # any raise is an error result, never a crash of the run
        return CheckResult(label, False, f"check error: {type(exc).__name__}: {exc}", details={"error": True})


__all__ = ["REGISTRY", "CheckContext", "CheckFn", "is_deterministic", "run_check"]

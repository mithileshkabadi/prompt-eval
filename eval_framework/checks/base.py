"""Shared plumbing for checks: the context object and dotted-path lookup."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from eval_framework.types import TestCase

if TYPE_CHECKING:
    from eval_framework.checks.judge import JudgeBackend


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()


@dataclass
class CheckContext:
    """Everything a check may need besides the answer text."""

    case: TestCase
    judge: JudgeBackend | None = None
    judge_runs: int = 3
    unstable_threshold: float = 0.25


def get_path(obj: Any, path: str) -> Any:
    """Resolve a dotted path like 'data.items.0.name' in nested dicts/lists.

    Returns MISSING (not None) when any segment is absent, so a present-but-null
    field is distinguishable from an absent one.
    """
    current = obj
    for part in str(path).split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.lstrip("-").isdigit() and -len(current) <= int(part) < len(current):
            current = current[int(part)]
        else:
            return MISSING
    return current

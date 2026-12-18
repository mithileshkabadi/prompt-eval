"""Core data types shared by the loader, runner, checks, and reporter."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

CATEGORIES = ("structural", "numeric_grounding", "judge")


class Status(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    UNSTABLE = "unstable"
    SKIPPED = "skipped"
    ERROR = "error"


@dataclass(frozen=True)
class TestCase:
    """One evaluation case loaded from a YAML suite."""

    __test__ = False  # keep pytest from trying to collect this class

    id: str
    prompt_inputs: dict[str, Any]
    checks: list[dict[str, Any]]
    category: str
    target: str
    requires: tuple[str, ...] = ()
    description: str = ""
    suite: str = ""

    def uses_judge(self) -> bool:
        return any(check.get("type") == "judge" for check in self.checks)


@dataclass
class CheckResult:
    """Outcome of one check against one answer.

    `unstable` is only set by non-deterministic checks (the LLM judge) when its
    repeated runs disagree too much to trust the majority verdict.
    """

    name: str
    passed: bool
    reason: str
    unstable: bool = False
    variance: float | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvalResult:
    case: TestCase
    status: Status
    reason: str
    answer: str | None = None
    checks: list[CheckResult] = field(default_factory=list)
    duration_s: float = 0.0
    # Filled only when the case was sampled more than once (Runner(samples=N)).
    # `answer` and `checks` then come from the attempt that decided the status.
    attempts: list["EvalResult"] = field(default_factory=list)

    @property
    def sample_counts(self) -> tuple[int, int] | None:
        """(passed attempts, attempts run), or None for a single-sample result."""
        if not self.attempts:
            return None
        return sum(a.status is Status.PASS for a in self.attempts), len(self.attempts)


@dataclass
class RunSummary:
    results: list[EvalResult]

    @property
    def counts(self) -> dict[Status, int]:
        counts = {status: 0 for status in Status}
        for result in self.results:
            counts[result.status] += 1
        return counts

    @property
    def exit_code(self) -> int:
        """Non-zero only for genuine failures or errors, never for unstable/skipped."""
        counts = self.counts
        return 1 if counts[Status.FAIL] or counts[Status.ERROR] else 0

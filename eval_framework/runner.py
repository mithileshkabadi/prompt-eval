"""Orchestration: call the target for each case, run its checks, aggregate.

The adapter is a plain Python file. Each suite's `target:` names a function in
it that takes a dict (the case's prompt_inputs) and returns the model's raw
answer as a str. The adapter may also export

    DEPENDENCIES = {"ollama": probe}

where probe() returns a bool or (bool, detail). Cases list the tags they need
in `requires:`; a case whose dependency is unavailable is skipped, not failed.
The tag "judge" is built in: every case with a judge check needs it.

Sampling: models are random, so one answer can fail by chance. With
Runner(samples=N) each case is asked up to N times and passes when at least
`required_passes` attempts pass (default: a strict majority). Sampling stops as
soon as the outcome is decided, so a case that passes its first two of three
attempts costs two calls, not three.
"""

from __future__ import annotations

import copy
import importlib.util
import math
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from types import ModuleType
from typing import Any, TextIO

from eval_framework.checks import CheckContext, check_label, is_deterministic, run_check
from eval_framework.checks.judge import JudgeBackend
from eval_framework.types import CheckResult, EvalResult, RunSummary, Status, TestCase

JUDGE_DEPENDENCY = "judge"


class ConfigError(Exception):
    """The run is misconfigured (bad adapter, unknown target or dependency). Exit code 2."""


def load_adapter(path: str | Path) -> ModuleType:
    """Import an adapter module from its file path."""
    path = Path(path).resolve()
    if not path.is_file():
        raise ConfigError(f"Adapter file not found: {path}")
    name = f"_eval_adapter_{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ConfigError(f"Cannot load adapter: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses and pickling look modules up here
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(name, None)
        raise ConfigError(f"Adapter {path} failed to import: {type(exc).__name__}: {exc}") from exc
    return module


def aggregate(checks: list[CheckResult]) -> tuple[Status, str]:
    """Case status from its checks: error, then fail (ignoring unstable), then unstable, then pass."""
    errors = [c for c in checks if c.details.get("error")]
    if errors:
        return Status.ERROR, _join(errors)
    failed = [c for c in checks if not c.passed and not c.unstable and not c.details.get("not_run")]
    if failed:
        return Status.FAIL, _join(failed)
    unstable = [c for c in checks if c.unstable]
    if unstable:
        return Status.UNSTABLE, _join(unstable)
    return Status.PASS, f"all {len(checks)} check(s) passed"


def _join(checks: list[CheckResult]) -> str:
    return "; ".join(f"{c.name}: {c.reason}" for c in checks)


class Runner:
    def __init__(
        self,
        adapter: ModuleType,
        judge: JudgeBackend | None = None,
        judge_runs: int = 3,
        unstable_threshold: float = 0.25,
        judge_disabled_reason: str | None = None,
        progress: TextIO | None = None,
        samples: int = 1,
        min_pass_rate: float | None = None,
    ):
        """`judge=None` makes judge cases skip, with judge_disabled_reason as the detail.

        `min_pass_rate` is the share of the `samples` attempts that must pass;
        None means a strict majority.
        """
        if samples < 1:
            raise ConfigError("samples must be at least 1")
        if min_pass_rate is not None and not 0 < min_pass_rate <= 1:
            raise ConfigError("min_pass_rate must be greater than 0 and at most 1")
        self.samples = samples
        self.required_passes = samples // 2 + 1 if min_pass_rate is None else max(1, math.ceil(min_pass_rate * samples - 1e-9))
        self.adapter = adapter
        self.judge = judge
        self.judge_runs = judge_runs
        self.unstable_threshold = unstable_threshold
        self.judge_disabled_reason = judge_disabled_reason or "no judge configured"
        self.progress = progress
        self._dependency_cache: dict[str, tuple[bool, str]] = {}

    # ------------------------------------------------------------ validation

    @property
    def probes(self) -> dict[str, Callable[[], Any]]:
        probes = getattr(self.adapter, "DEPENDENCIES", None) or {}
        if not isinstance(probes, dict):
            raise ConfigError("Adapter DEPENDENCIES must be a dict of name -> probe function")
        return probes

    def validate(self, cases: Iterable[TestCase]) -> None:
        """Fail fast on typos. A wrong name must never become a permanent silent skip."""
        problems: list[str] = []
        probes = self.probes
        for name, probe in probes.items():
            if not callable(probe):
                problems.append(f"Adapter DEPENDENCIES['{name}'] is not callable")
        for case in cases:
            target = getattr(self.adapter, case.target, None)
            if not callable(target):
                problems.append(f"case '{case.id}': adapter has no function '{case.target}'")
            for tag in case.requires:
                if tag != JUDGE_DEPENDENCY and tag not in probes:
                    known = ", ".join(sorted([JUDGE_DEPENDENCY, *probes])) or "none"
                    problems.append(f"case '{case.id}': requires '{tag}', but the adapter has no probe for it (known: {known})")
        if problems:
            raise ConfigError("\n".join(dict.fromkeys(problems)))

    # ------------------------------------------------------------ dependencies

    def dependency(self, name: str) -> tuple[bool, str]:
        """Probe a dependency once per run and cache the result."""
        if name not in self._dependency_cache:
            self._dependency_cache[name] = self._probe(name)
        return self._dependency_cache[name]

    def _probe(self, name: str) -> tuple[bool, str]:
        if name == JUDGE_DEPENDENCY:
            if self.judge is None:
                return False, self.judge_disabled_reason
            fn: Callable[[], Any] = self.judge.available
        else:
            fn = self.probes[name]
        try:
            outcome = fn()
        except Exception as exc:
            return False, f"probe raised {type(exc).__name__}: {exc}"
        if isinstance(outcome, tuple):
            ok, detail = bool(outcome[0]), str(outcome[1]) if len(outcome) > 1 else ""
        else:
            ok, detail = bool(outcome), ""
        return ok, detail or ("available" if ok else "unavailable")

    # ------------------------------------------------------------ running

    def run(self, cases: list[TestCase]) -> RunSummary:
        results = []
        for index, case in enumerate(cases, start=1):
            result = self.run_case(case)
            results.append(result)
            self._report_progress(index, len(cases), result)
        return RunSummary(results)

    def run_case(self, case: TestCase) -> EvalResult:
        started = time.monotonic()

        needed = list(case.requires)
        if case.uses_judge() and JUDGE_DEPENDENCY not in needed:
            needed.append(JUDGE_DEPENDENCY)
        for tag in needed:
            ok, detail = self.dependency(tag)
            if not ok:
                return EvalResult(case, Status.SKIPPED, f"missing dependency: {tag} ({detail})")

        if self.samples == 1:
            return self._attempt(case, started)
        return self._sample(case, started)

    def _sample(self, case: TestCase, started: float) -> EvalResult:
        """Attempt the case up to `samples` times and decide on the pass count."""
        attempts: list[EvalResult] = []
        passes = 0
        while len(attempts) < self.samples:
            attempt = self._attempt(case, time.monotonic())
            attempts.append(attempt)
            passes += attempt.status is Status.PASS
            remaining = self.samples - len(attempts)
            if passes >= self.required_passes or passes + remaining < self.required_passes:
                break  # decided either way

        tally = f"{passes}/{len(attempts)} sample(s) passed, {self.required_passes} of {self.samples} needed"
        if passes >= self.required_passes:
            status = Status.PASS
            decider = next(a for a in attempts if a.status is Status.PASS)
            misses = [(i, a) for i, a in enumerate(attempts, 1) if a.status is not Status.PASS]
            reason = tally + "".join(f"; sample {i} {a.status.value}: {a.reason}" for i, a in misses)
        else:
            statuses = {a.status for a in attempts}
            # Errors first (nothing was tested), then real failures, then judge disagreement.
            status = next(s for s in (Status.ERROR, Status.FAIL, Status.UNSTABLE) if s in statuses)
            decider = next(a for a in attempts if a.status is status)
            index = attempts.index(decider) + 1
            reason = f"{tally}; sample {index}: {decider.reason}"
        return EvalResult(
            case,
            status,
            reason,
            answer=decider.answer,
            checks=decider.checks,
            duration_s=time.monotonic() - started,
            attempts=attempts,
        )

    def _attempt(self, case: TestCase, started: float) -> EvalResult:
        """Call the target once and run the case's checks on the answer."""
        target = getattr(self.adapter, case.target)
        try:
            answer = target(copy.deepcopy(case.prompt_inputs))
        except Exception as exc:
            return EvalResult(case, Status.ERROR, f"target raised {type(exc).__name__}: {exc}", duration_s=time.monotonic() - started)
        if not isinstance(answer, str):
            return EvalResult(
                case,
                Status.ERROR,
                f"target returned {type(answer).__name__}, expected str",
                duration_s=time.monotonic() - started,
            )

        ctx = CheckContext(case, judge=self.judge, judge_runs=self.judge_runs, unstable_threshold=self.unstable_threshold)
        deterministic = [c for c in case.checks if is_deterministic(c)]
        model_checks = [c for c in case.checks if not is_deterministic(c)]

        results = [run_check(answer, config, ctx) for config in deterministic]
        if all(r.passed for r in results):
            results += [run_check(answer, config, ctx) for config in model_checks]
        else:
            # The case already fails, so spare the slow judge calls.
            results += [
                CheckResult(check_label(config), False, "not run: a deterministic check failed", details={"not_run": True})
                for config in model_checks
            ]

        status, reason = aggregate(results)
        return EvalResult(case, status, reason, answer=answer, checks=results, duration_s=time.monotonic() - started)

    def _report_progress(self, index: int, total: int, result: EvalResult) -> None:
        if self.progress is None:
            return
        line = f"[{index}/{total}] {result.status.value:<8} {result.case.id} ({result.duration_s:.1f}s)"
        if result.sample_counts and result.status is Status.PASS:
            passed, run = result.sample_counts
            line += f"  {passed}/{run} samples"
        if result.status is not Status.PASS:
            reason = " ".join(result.reason.split())
            line += f"  {reason[:117] + '...' if len(reason) > 120 else reason}"
        print(line, file=self.progress, flush=True)

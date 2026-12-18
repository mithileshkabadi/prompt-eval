"""Shared fixtures: a fake adapter file and a fake judge, so no model is needed."""

from __future__ import annotations

import textwrap
from collections.abc import Iterable
from pathlib import Path

import pytest

from eval_framework.checks.base import CheckContext
from eval_framework.runner import load_adapter
from eval_framework.types import TestCase

FAKE_ADAPTER = textwrap.dedent(
    '''
    """A target that echoes inputs["answer"], plus targets that misbehave."""

    PROBE_CALLS = {"up": 0}


    def echo(inputs):
        return inputs["answer"]


    def mutate(inputs):
        inputs["answer"] = "mutated by the target"
        return "ok"


    def boom(inputs):
        raise RuntimeError("kaboom")


    def not_a_string(inputs):
        return 42


    SCRIPT_CALLS = {}


    def scripted(inputs):
        """Return inputs["script"][k] on the k-th call; "!" raises. Models a random target."""
        key = tuple(inputs["script"])
        k = SCRIPT_CALLS.get(key, 0)
        SCRIPT_CALLS[key] = k + 1
        reply = inputs["script"][k]
        if reply == "!":
            raise RuntimeError("timeout")
        return reply


    def _probe_up():
        PROBE_CALLS["up"] += 1
        return True


    def _probe_down():
        return (False, "service is down")


    def _probe_raises():
        raise ConnectionError("refused")


    DEPENDENCIES = {"up": _probe_up, "down": _probe_down, "raises": _probe_raises}
    '''
)


class FakeJudge:
    """Returns canned replies in order, cycling. Records every prompt."""

    label = "fake-judge"

    def __init__(self, replies: Iterable[str] = ("VERDICT: YES\nREASON: fine",), ok: bool = True, detail: str = "fake ok"):
        self.replies = list(replies)
        self.ok = ok
        self.detail = detail
        self.prompts: list[str] = []
        self.availability_calls = 0

    def available(self) -> tuple[bool, str]:
        self.availability_calls += 1
        return self.ok, self.detail

    def complete(self, prompt: str) -> str:
        reply = self.replies[len(self.prompts) % len(self.replies)]
        self.prompts.append(prompt)
        return reply


def make_case(
    checks: list[dict] | None = None,
    prompt_inputs: dict | None = None,
    target: str = "echo",
    category: str = "structural",
    requires: tuple[str, ...] = (),
    case_id: str = "case",
) -> TestCase:
    return TestCase(
        id=case_id,
        prompt_inputs=prompt_inputs if prompt_inputs is not None else {"answer": "hello"},
        checks=checks if checks is not None else [{"type": "length", "min": 1}],
        category=category,
        target=target,
        requires=requires,
    )


def make_ctx(prompt_inputs: dict | None = None, judge: FakeJudge | None = None, runs: int = 3, threshold: float = 0.25) -> CheckContext:
    return CheckContext(make_case(prompt_inputs=prompt_inputs or {}), judge=judge, judge_runs=runs, unstable_threshold=threshold)


@pytest.fixture
def adapter_path(tmp_path: Path) -> Path:
    path = tmp_path / "fake_adapter.py"
    path.write_text(FAKE_ADAPTER)
    return path


@pytest.fixture
def adapter(adapter_path: Path):
    return load_adapter(adapter_path)


@pytest.fixture
def write_suite(tmp_path: Path):
    def write(text: str, name: str = "suite.yaml") -> Path:
        path = tmp_path / name
        path.write_text(textwrap.dedent(text))
        return path

    return write

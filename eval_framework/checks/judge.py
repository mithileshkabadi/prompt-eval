"""LLM-as-judge check: ask a second model to grade the answer against a rubric.

The judge runs N times, each run votes YES or NO, and the majority is the
verdict. Disagreement is reported as variance:

    variance = 1 - majority_count / N

Unparseable replies are abstentions and count against the majority. The check
is unstable when there is no strict majority (more than half of all N runs) or
when variance exceeds the unstable threshold. An unstable check is reported as
such instead of passing or failing, because it means the rubric or the case
needs rewording.

The judge samples at temperature 0.7 on purpose: at 0, all N runs return the
same reply and the vote tells you nothing.

Config:
    rubric:             required. Phrase it as a question YES should answer.
    include_inputs:     dotted paths into prompt_inputs to show the judge
                        (default: all inputs; [] for none).
    runs:               overrides the run's judge run count.
    unstable_threshold: overrides the run's threshold.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Protocol, runtime_checkable

from eval_framework.checks.base import MISSING, CheckContext, get_path
from eval_framework.types import CheckResult

_VERDICT = re.compile(r"VERDICT\W*(YES|NO)\b", re.IGNORECASE)
_LEADING = re.compile(r"^\W*(YES|NO)\b", re.IGNORECASE)
_REASON = re.compile(r"REASON\W*(.+)", re.IGNORECASE)


@runtime_checkable
class JudgeBackend(Protocol):
    label: str

    def available(self) -> tuple[bool, str]:
        """Return (usable, detail). The detail explains a False."""
        ...

    def complete(self, prompt: str) -> str:
        """Return the model's reply to one prompt."""
        ...


class OllamaJudge:
    """A judge served by Ollama, called over plain HTTP with the stdlib."""

    def __init__(self, model: str, host: str = "http://localhost:11434", temperature: float = 0.7, timeout: float = 180):
        self.model = model
        self.host = host.rstrip("/")
        self.temperature = temperature
        self.timeout = timeout
        self.label = model

    def available(self) -> tuple[bool, str]:
        try:
            payload = self._request("/api/tags", None, timeout=5)
        except (OSError, ValueError) as exc:
            return False, f"Ollama not reachable at {self.host}: {exc}"
        names = set()
        for entry in payload.get("models", []):
            names.update(str(entry.get(key)) for key in ("name", "model") if entry.get(key))
        if self.model in names or f"{self.model}:latest" in names:
            return True, f"{self.model} on {self.host}"
        return False, f"{self.model} not pulled on {self.host}"

    def complete(self, prompt: str) -> str:
        body = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": self.temperature},
        }
        payload = self._request("/api/generate", body, timeout=self.timeout)
        reply = payload.get("response")
        if not isinstance(reply, str):
            raise ValueError("Ollama reply has no 'response' text")
        return reply

    def _request(self, path: str, body: dict | None, timeout: float) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.host + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST" if data is not None else "GET",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode())


def build_prompt(answer: str, rubric: str, inputs: dict[str, Any]) -> str:
    if inputs:
        rendered = "\n".join(
            f"{key}: {value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)}"
            for key, value in inputs.items()
        )
    else:
        rendered = "(none)"
    return (
        "You are grading an AI assistant's answer against a rubric. Judge only what the rubric asks.\n\n"
        f"INPUTS\n{rendered}\n\n"
        f"ASSISTANT ANSWER\n<<<\n{answer}\n>>>\n\n"
        f"RUBRIC\n{rubric}\n\n"
        "Reply with exactly two lines and nothing else:\n"
        "VERDICT: YES or NO\n"
        "REASON: one short sentence\n"
    )


def parse_verdict(reply: str) -> bool | None:
    """YES -> True, NO -> False, unparseable -> None (an abstention)."""
    match = _VERDICT.search(reply) or _LEADING.search(reply)
    if not match:
        return None
    return match.group(1).upper() == "YES"


def parse_reason(reply: str) -> str:
    match = _REASON.search(reply)
    text = match.group(1) if match else reply
    return " ".join(text.split())[:200]


def tally(votes: list[bool | None], threshold: float) -> dict[str, Any]:
    """Majority vote with variance. Abstentions (None) count against the majority."""
    if not votes:
        raise ValueError("no judge votes to tally")
    total = len(votes)
    yes, no = votes.count(True), votes.count(False)
    majority_count = max(yes, no)
    variance = 1 - majority_count / total
    has_majority = majority_count * 2 > total
    return {
        "verdict": (yes > no) if has_majority else None,
        "yes": yes,
        "no": no,
        "abstain": total - yes - no,
        "variance": round(variance, 4),
        "unstable": not has_majority or variance > threshold,
    }


def _judge_inputs(config: dict, prompt_inputs: dict[str, Any]) -> dict[str, Any]:
    paths = config.get("include_inputs")
    if paths is None:
        return dict(prompt_inputs)
    if not isinstance(paths, list):
        raise ValueError("judge 'include_inputs' must be a list of dotted paths")
    selected = {}
    for path in paths:
        value = get_path(prompt_inputs, path)
        if value is MISSING:
            raise ValueError(f"judge include_inputs '{path}' is not in prompt_inputs")
        selected[path] = value
    return selected


def judge_check(answer: str, config: dict, ctx: CheckContext) -> CheckResult:
    label = config.get("name", "judge")
    rubric = config.get("rubric")
    if not isinstance(rubric, str) or not rubric.strip():
        raise ValueError("judge needs a 'rubric' (str)")
    if ctx.judge is None:
        raise RuntimeError("no judge backend configured")
    runs = config.get("runs", ctx.judge_runs)
    threshold = config.get("unstable_threshold", ctx.unstable_threshold)
    if not isinstance(runs, int) or isinstance(runs, bool) or runs < 1:
        raise ValueError("judge 'runs' must be a positive integer")

    prompt = build_prompt(answer, rubric.strip(), _judge_inputs(config, ctx.case.prompt_inputs))
    replies = [ctx.judge.complete(prompt) for _ in range(runs)]
    votes = [parse_verdict(reply) for reply in replies]
    result = tally(votes, threshold)

    vote_labels = ["YES" if v is True else "NO" if v is False else "?" for v in votes]
    details = {
        "votes": vote_labels,
        "reasons": [parse_reason(reply) for reply in replies],
        "judge": ctx.judge.label,
        **{key: result[key] for key in ("yes", "no", "abstain")},
    }
    counts = f"YES {result['yes']}, NO {result['no']}" + (f", unparseable {result['abstain']}" if result["abstain"] else "")

    if result["unstable"]:
        reason = f"unstable: judge runs disagree ({counts}, variance {result['variance']:.2f})"
        return CheckResult(label, bool(result["verdict"]), reason, unstable=True, variance=result["variance"], details=details)

    verdict = result["verdict"]
    majority_reason = next(
        (details["reasons"][i] for i, vote in enumerate(votes) if vote is verdict),
        "",
    )
    reason = f"{'YES' if verdict else 'NO'} {max(result['yes'], result['no'])}/{runs}: {majority_reason}"
    return CheckResult(label, verdict, reason, variance=result["variance"], details=details)

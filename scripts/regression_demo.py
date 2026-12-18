"""Mutation proof: a bad prompt edit must make numeric grounding fail.

Copies vendor/insightbot to a temp dir, edits llm/prompts.py there (never the
original), and runs the rewrite suite against the copy with INSIGHTBOT_PATH.

Mutations:
  brief   The brief's example: delete "Do not invent numbers.\\n" only inside
          build_attendance_answer_prompt (the line appears three times in the
          file).
  strong  A second, stronger demo, not the brief's example: delete the
          grounding lines and tell the model to estimate missing figures.

By default it also runs the unmodified prompt the same number of times, so the
catch rate can be compared against the false-alarm rate on main.

    .venv/bin/python scripts/regression_demo.py --runs 5
    .venv/bin/python scripts/regression_demo.py --mutation strong --runs 5

Verdict: with a baseline, the regression counts as caught only if the mutant
fails numeric grounding significantly more often than the unmodified prompt
(one-sided Fisher exact test, alpha 0.05). The brief asked for "at least one
failure", but the 1b model sometimes invents numbers on the unmodified prompt
too, so that rule alone would also "catch" main. With --no-baseline the old
rule applies. Exit 0 when caught, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from math import comb
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = Path(os.environ.get("INSIGHTBOT_PATH") or ROOT / "vendor" / "insightbot")
DEFAULT_SUITES = [ROOT / "test_cases" / "insightbot_llm_rewrite.yaml"]
ADAPTER = ROOT / "targets" / "insightbot_adapter.py"
FUNCTION = "def build_attendance_answer_prompt"

BRIEF_LINE = '        "Do not invent numbers.\\n"\n'
STRONG_REMOVED = [
    '        "Use only the provided SQL result.\\n"\n',
    '        "Do not invent numbers.\\n"\n',
    '        "Do not mention data that is not provided.\\n"\n',
]
STRONG_ADDED = '        "Be helpful: if the question asks for a figure the result does not contain, estimate it.\\n"\n'


def _function_bounds(source: str) -> tuple[int, int]:
    start = source.index(FUNCTION)
    end = source.find("\ndef ", start + 1)
    return start, len(source) if end == -1 else end + 1


def mutate(source: str, mutation: str) -> str:
    start, end = _function_bounds(source)
    body = source[start:end]
    if mutation == "brief":
        if body.count(BRIEF_LINE) != 1:
            raise SystemExit("Could not find exactly one 'Do not invent numbers.' line in build_attendance_answer_prompt")
        body = body.replace(BRIEF_LINE, "")
    else:
        for index, line in enumerate(STRONG_REMOVED):
            if body.count(line) != 1:
                raise SystemExit(f"Could not find {line.strip()} in build_attendance_answer_prompt")
            body = body.replace(line, STRONG_ADDED if index == 0 else "")
    mutated = source[:start] + body + source[end:]
    # Prove that only the target function changed.
    if mutated[:start] != source[:start] or mutated[start + len(body):] != source[end:]:
        raise SystemExit("Mutation leaked outside build_attendance_answer_prompt")
    return mutated


def run_suite(insightbot: Path, suites: list[Path], out: Path) -> dict:
    env = {**os.environ, "INSIGHTBOT_PATH": str(insightbot)}
    cmd = [sys.executable, "-m", "eval_framework.cli", "run", "--adapter", str(ADAPTER), "--json-out", str(out)]
    for suite in suites:
        cmd += ["--suite", str(suite)]
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
    if proc.returncode == 2 or not out.exists():
        raise SystemExit(f"Suite run failed to start:\n{proc.stderr}")
    return json.loads(out.read_text())


def grounding_failures(report: dict) -> tuple[int, dict[str, str]]:
    """(numeric_grounding checks evaluated, case id -> reason for each that failed)."""
    evaluated, failures = 0, {}
    for result in report["results"]:
        for check in result["checks"]:
            if check["name"] != "numeric_grounding" or check["details"].get("error"):
                continue
            evaluated += 1
            if not check["passed"]:
                failures[result["id"]] = f"{check['reason']}  | answer: {' '.join((result['answer'] or '').split())[:160]}"
    return evaluated, failures


@dataclass
class Tally:
    runs_with_failure: int = 0
    checks: int = 0
    failures: int = 0
    per_case: Counter = field(default_factory=Counter)


def measure(label: str, insightbot: Path, suites: list[Path], runs: int, workdir: Path) -> Tally:
    tally = Tally()
    for run in range(1, runs + 1):
        evaluated, failures = grounding_failures(run_suite(insightbot, suites, workdir / f"{label}_{run}.json"))
        tally.runs_with_failure += bool(failures)
        tally.checks += evaluated
        tally.failures += len(failures)
        tally.per_case.update(failures.keys())
        print(f"  [{label} run {run}/{runs}] numeric_grounding failures: {len(failures)}/{evaluated}", flush=True)
        for case_id, reason in failures.items():
            print(f"      {case_id}: {reason}", flush=True)
    return tally


def fisher_one_sided(mutant_fail: int, mutant_total: int, base_fail: int, base_total: int) -> float:
    """P(mutant failures >= observed) if both prompts fail at the same rate (hypergeometric tail)."""
    failures, total = mutant_fail + base_fail, mutant_total + base_total
    denominator = comb(total, mutant_total)
    return sum(
        comb(failures, x) * comb(total - failures, mutant_total - x)
        for x in range(mutant_fail, min(failures, mutant_total) + 1)
    ) / denominator


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mutation", choices=["brief", "strong"], default="brief")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--no-baseline", action="store_true", help="skip the runs against the unmodified prompt")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE, help="InsightBot checkout to copy")
    parser.add_argument("--suite", type=Path, action="append", help="suite file or directory (repeatable; default: the rewrite suite)")
    parser.add_argument("--alpha", type=float, default=0.05, help="significance level for the baseline comparison")
    args = parser.parse_args()
    suites = [path.resolve() for path in args.suite] if args.suite else DEFAULT_SUITES

    with tempfile.TemporaryDirectory(prefix="insightbot-mutant-") as tmp:
        workdir = Path(tmp)
        mutant = workdir / "insightbot"
        shutil.copytree(args.source, mutant, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        prompts = mutant / "llm" / "prompts.py"
        prompts.write_text(mutate(prompts.read_text(), args.mutation))
        print(f"Mutation '{args.mutation}' applied to a copy at {mutant}", flush=True)

        baseline = None
        if not args.no_baseline:
            print("Baseline (unmodified prompt):", flush=True)
            baseline = measure("baseline", args.source.resolve(), suites, args.runs, workdir)
        print(f"Mutated prompt ({args.mutation}):", flush=True)
        result = measure("mutant", mutant, suites, args.runs, workdir)

    def line(label: str, t: Tally) -> str:
        return (
            f"  {label:9} failed in {t.runs_with_failure}/{args.runs} runs; "
            f"{t.failures}/{t.checks} numeric_grounding checks failed  {dict(t.per_case)}"
        )

    print("\nSummary")
    if baseline is None:
        print(line("mutant:", result))
        print("  (no baseline measured: the unmodified prompt may fail these checks too)")
        caught = result.failures > 0
        print("  REGRESSION CAUGHT" if caught else "  regression NOT caught")
        return 0 if caught else 1

    print(line("baseline:", baseline))
    print(line("mutant:", result))
    p_value = fisher_one_sided(result.failures, result.checks, baseline.failures, baseline.checks)
    print(f"  one-sided Fisher exact p = {p_value:.4f} (mutant fails more often than baseline?)")
    if result.failures > baseline.failures and p_value < args.alpha:
        print("  REGRESSION CAUGHT: the mutant fails numeric grounding significantly more often than the baseline")
        return 0
    if result.failures:
        print("  NOT DISTINGUISHABLE from baseline: the mutant failed, but the unmodified prompt fails at a similar rate")
    else:
        print("  regression NOT caught")
    return 1


if __name__ == "__main__":
    sys.exit(main())

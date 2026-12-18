"""Command line entry point.

    python -m eval_framework.cli run --suite test_cases/ --adapter path/to/adapter.py

Exit codes: 0 when every case passed, was unstable or was skipped; 1 when any
case failed or errored; 2 for a configuration error (nothing was run).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from eval_framework.checks.judge import OllamaJudge
from eval_framework.loader import SuiteError, load_path
from eval_framework.report import console_table, json_report, markdown_report
from eval_framework.runner import ConfigError, Runner, load_adapter
from eval_framework.types import TestCase

EXIT_CONFIG_ERROR = 2


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _fraction(value: str) -> float:
    number = float(value)
    if not 0 <= number <= 1:
        raise argparse.ArgumentTypeError("must be between 0 and 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eval_framework", description="Evaluate LLM prompts against YAML test suites.")
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run test suites against an adapter")
    run.add_argument("--suite", action="append", required=True, help="suite file or directory (repeatable)")
    run.add_argument("--adapter", required=True, help="path to the adapter .py file")
    run.add_argument("--judge-model", default=os.environ.get("EVAL_JUDGE_MODEL", "llama3.2:3b"))
    run.add_argument("--judge-host", default=os.environ.get("EVAL_JUDGE_HOST", "http://localhost:11434"))
    run.add_argument("--judge-runs", type=_positive_int, default=3, help="judge calls per check (default 3)")
    run.add_argument("--judge-temperature", type=float, default=0.7)
    run.add_argument(
        "--unstable-threshold",
        type=_fraction,
        default=0.25,
        help="share of judge runs that may disagree with the majority before a check is unstable (default 0.25)",
    )
    run.add_argument(
        "--samples",
        type=_positive_int,
        default=1,
        help="ask the model up to N times per case and pass on --min-pass-rate (default 1)",
    )
    run.add_argument(
        "--min-pass-rate",
        type=_fraction,
        help="share of --samples that must pass (default: a strict majority, e.g. 2 of 3)",
    )
    run.add_argument("--no-judge", action="store_true", help="skip every case that has a judge check")
    run.add_argument("--filter", help="run only cases whose id contains this substring")
    run.add_argument("--markdown-out", type=Path, help="write the Markdown report here")
    run.add_argument("--json-out", type=Path, help="write the JSON report here")
    return parser


def load_cases(paths: list[str]) -> list[TestCase]:
    cases: list[TestCase] = []
    seen: dict[str, str] = {}
    for path in paths:
        for case in load_path(path):
            if case.id in seen:
                raise SuiteError(f"Duplicate case id '{case.id}' in {path} (also in {seen[case.id]})")
            seen[case.id] = path
            cases.append(case)
    return cases


def cmd_run(args: argparse.Namespace) -> int:
    try:
        cases = load_cases(args.suite)
        if args.filter:
            selected = [case for case in cases if args.filter in case.id]
            if not selected:
                raise ConfigError(f"No case id contains '{args.filter}'")
        else:
            selected = cases
        adapter = load_adapter(args.adapter)
        judge = None if args.no_judge else OllamaJudge(args.judge_model, args.judge_host, temperature=args.judge_temperature)
        runner = Runner(
            adapter,
            judge=judge,
            judge_runs=args.judge_runs,
            unstable_threshold=args.unstable_threshold,
            judge_disabled_reason="disabled with --no-judge",
            progress=sys.stderr,
            samples=args.samples,
            min_pass_rate=args.min_pass_rate,
        )
        runner.validate(cases)  # every loaded case, so a typo in a filtered-out case still surfaces
    except (SuiteError, ConfigError) as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    started = time.monotonic()
    summary = runner.run(selected)
    meta = {
        "adapter": args.adapter,
        "suites": ", ".join(args.suite),
        "judge": "disabled" if args.no_judge else f"{args.judge_model} × {args.judge_runs} runs, temperature {args.judge_temperature}",
        "unstable threshold": args.unstable_threshold,
        "samples": f"{runner.required_passes} of {args.samples} must pass" if args.samples > 1 else None,
        "duration": f"{time.monotonic() - started:.0f}s",
        "exit code": summary.exit_code,
    }

    print(console_table(summary))
    if args.markdown_out:
        args.markdown_out.write_text(markdown_report(summary, meta))
    if args.json_out:
        args.json_out.write_text(json_report(summary, meta))
    return summary.exit_code


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "run":
        return cmd_run(args)
    return EXIT_CONFIG_ERROR  # unreachable: argparse requires a command


if __name__ == "__main__":
    sys.exit(main())

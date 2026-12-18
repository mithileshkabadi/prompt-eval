"""Load and validate test cases from YAML suite files.

Suite file shape:

    suite: my_suite            # optional, defaults to the file name
    target: answer_question    # adapter function each case calls
    defaults:                  # optional, merged into every case
      category: judge
      requires: [ollama]
      checks: [...]            # prepended to each case's own checks
    cases:
      - id: unique_case_id
        category: structural   # structural | numeric_grounding | judge
        requires: [ollama]     # optional dependency tags (probed via the adapter)
        prompt_inputs: {...}   # dict passed to the adapter function
        checks:
          - type: matches_regex
            pattern: "..."
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from eval_framework.checks import REGISTRY
from eval_framework.types import CATEGORIES, TestCase


class SuiteError(ValueError):
    """A suite file is malformed. Raised before anything runs."""


def load_path(path: str | Path) -> list[TestCase]:
    """Load one suite file, or every *.yaml / *.yml file in a directory (sorted)."""
    path = Path(path)
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.suffix in {".yaml", ".yml"})
        if not files:
            raise SuiteError(f"No .yaml suite files found in {path}")
    elif path.is_file():
        files = [path]
    else:
        raise SuiteError(f"Suite path does not exist: {path}")

    cases: list[TestCase] = []
    seen: dict[str, Path] = {}
    for file in files:
        for case in load_suite(file):
            if case.id in seen:
                raise SuiteError(f"Duplicate case id '{case.id}' in {file} (also in {seen[case.id]})")
            seen[case.id] = file
            cases.append(case)
    return cases


def load_suite(file: str | Path) -> list[TestCase]:
    file = Path(file)
    try:
        raw = yaml.safe_load(file.read_text())
    except yaml.YAMLError as exc:
        raise SuiteError(f"{file}: invalid YAML: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("cases"), list):
        raise SuiteError(f"{file}: expected a mapping with a 'cases' list")

    suite_name = str(raw.get("suite") or file.stem)
    suite_target = raw.get("target")
    defaults = raw.get("defaults") or {}
    if not isinstance(defaults, dict):
        raise SuiteError(f"{file}: 'defaults' must be a mapping")

    return [_build_case(file, suite_name, suite_target, defaults, entry, index) for index, entry in enumerate(raw["cases"])]


def _build_case(
    file: Path,
    suite_name: str,
    suite_target: Any,
    defaults: dict[str, Any],
    entry: Any,
    index: int,
) -> TestCase:
    where = f"{file}: case #{index + 1}"
    if not isinstance(entry, dict):
        raise SuiteError(f"{where}: expected a mapping")

    case_id = entry.get("id")
    if not isinstance(case_id, str) or not case_id.strip():
        raise SuiteError(f"{where}: missing string 'id'")
    where = f"{file}: case '{case_id}'"

    target = entry.get("target", suite_target)
    if not isinstance(target, str) or not target:
        raise SuiteError(f"{where}: no 'target' (set it on the suite or the case)")

    category = entry.get("category", defaults.get("category"))
    if category not in CATEGORIES:
        raise SuiteError(f"{where}: category must be one of {', '.join(CATEGORIES)}, got {category!r}")

    prompt_inputs = entry.get("prompt_inputs", {})
    if not isinstance(prompt_inputs, dict):
        raise SuiteError(f"{where}: 'prompt_inputs' must be a mapping")

    requires = entry.get("requires", defaults.get("requires", []))
    if isinstance(requires, str):
        requires = [requires]
    if not isinstance(requires, list) or not all(isinstance(tag, str) for tag in requires):
        raise SuiteError(f"{where}: 'requires' must be a list of strings")

    checks = list(defaults.get("checks") or []) + list(entry.get("checks") or [])
    if not checks:
        raise SuiteError(f"{where}: no checks configured")
    for check in checks:
        _validate_check(where, check)

    return TestCase(
        id=case_id,
        prompt_inputs=prompt_inputs,
        checks=checks,
        category=category,
        target=target,
        requires=tuple(requires),
        description=str(entry.get("description", "")),
        suite=suite_name,
    )


def _validate_check(where: str, check: Any) -> None:
    if not isinstance(check, dict) or "type" not in check:
        raise SuiteError(f"{where}: every check needs a 'type', got {check!r}")
    if check["type"] not in REGISTRY:
        known = ", ".join(sorted(REGISTRY))
        raise SuiteError(f"{where}: unknown check type '{check['type']}' (known: {known})")
    # Only matches_regex reads `negate`; anywhere else it would be silently ignored.
    if "negate" in check and check["type"] != "matches_regex":
        hint = "phrase the rubric instead" if check["type"] == "judge" else "only matches_regex supports it"
        raise SuiteError(f"{where}: 'negate' is not supported on {check['type']} checks; {hint}")

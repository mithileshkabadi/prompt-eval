"""The framework must stay target-agnostic: no file in it may name a target."""

from pathlib import Path

FRAMEWORK = Path(__file__).resolve().parents[1] / "eval_framework"
FORBIDDEN = "insight" + "bot"  # split so this file does not match its own search


def test_framework_never_mentions_the_target():
    offenders = [
        str(path.relative_to(FRAMEWORK.parent))
        for path in FRAMEWORK.rglob("*")
        if path.is_file() and path.suffix != ".pyc" and FORBIDDEN in path.read_text(errors="ignore").lower()
    ]
    assert offenders == [], f"eval_framework/ must not reference the target: {offenders}"


def test_framework_files_exist():
    assert (FRAMEWORK / "runner.py").is_file()

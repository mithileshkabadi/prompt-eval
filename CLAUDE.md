# prompt-eval

A reusable LLM prompt evaluation framework (`eval_framework/`), with InsightBot as the first target (`targets/`, `test_cases/`).

- **Start here:** [NEXT_STEPS.md](NEXT_STEPS.md) has the current status, the build order, specs for every remaining file, and the decisions made so far. [docs/BRIEF.md](docs/BRIEF.md) is the original spec.
- **Hard rule:** nothing in `eval_framework/` may reference InsightBot. All target knowledge goes in `targets/` and `test_cases/`.
- **Python:** always use `.venv/bin/python` (3.12). Run the tests with `.venv/bin/python -m pytest`.
- **InsightBot source:** `vendor/insightbot` is a gitignored clone of GitHub `main`. Read it, but never edit it; regression demos work on a temporary copy.
- **Ollama:** runs locally with `llama3.2:1b` (target) and `llama3.2:3b` (judge).
- **Machine:** 8 GB RAM and limited disk. Keep dependencies minimal and ask before adding packages beyond those in NEXT_STEPS.md.
- **Ask first:** before pushing, creating GitHub repos or PRs, or changing the InsightBot repo.
- When finishing a session, update the Progress table in NEXT_STEPS.md.

# Original brief

This is the spec the project is being built from, kept verbatim. Where the build
deliberately differs from it, the reasons are under "Decisions" in
[../NEXT_STEPS.md](../NEXT_STEPS.md).

---

**Project: prompt-eval — a reusable LLM prompt evaluation framework, tested against InsightBot**

**Goal**

Build a standalone evaluation framework (not specific to any one project) that can run a suite of test cases against an LLM-backed function, score the results, detect regressions when a prompt changes, and report pass/fail. Then write a test suite that exercises it against a real target: the `InsightBot` repository at `https://github.com/mithileshkabadi/insightbot`. The framework and the test suite are two separate things and must stay separate — the framework has zero hardcoded knowledge of InsightBot, and the test suite is just data plus a thin adapter that the framework consumes.

**Repository layout**

```
prompt-eval/
  eval_framework/          # reusable, target-agnostic package
    __init__.py
    types.py                # TestCase, CheckResult, EvalResult dataclasses
    loader.py                # loads test cases from YAML
    runner.py                # orchestrates: call target -> run checks -> aggregate
    checks/
      structural.py          # JSON validity, required fields, regex, length bounds
      numeric_grounding.py   # extract numbers from text, compare against a source-of-truth set
      judge.py                # LLM-as-judge call, run N times, majority vote, variance
    report.py                # console table + markdown report for a PR comment
    cli.py                    # `python -m eval_framework.cli run --suite <path> --adapter <path>`
  targets/
    insightbot_adapter.py    # thin adapter: imports InsightBot functions, no InsightBot logic duplicated
  test_cases/
    insightbot_rag.yaml
    insightbot_llm_rewrite.yaml
    insightbot_routing.yaml
  .github/workflows/eval.yml
  requirements.txt
  README.md
```

**Scoping decision (important — do not skip this)**

InsightBot's full stack needs Postgres, ChromaDB, and Ollama running via docker-compose. Standing all of that up in CI is heavy and slow, and it also tests more than the prompts. Scope this framework to test the prompt-building and prompt-consuming functions directly, with synthetic inputs, not the live end-to-end stack:

- For RAG and LLM-rewrite tests, call `llm.prompts.build_rag_prompt` / `llm.prompts.build_attendance_answer_prompt` directly with a synthetic `sql_result` or `retrieved_context` fixture defined in the test case YAML, then send the resulting prompt to the model through `llm.ollama_client.OllamaClient`. This requires only Ollama running (`llama3.2:1b` pulled), not Postgres or Chroma.
- For routing/intent tests, call `core.intent_service.classify_message` directly. Its rule-based path (`classify_with_rules`) needs no DB and no LLM; only the LLM fallback path needs Ollama. Test the rule-based path by default and mark LLM-fallback cases separately so they can be skipped if Ollama isn't available in a given CI run.
- Do not wire up Postgres, ChromaDB, or the FastAPI app for this framework. That is explicitly out of scope — InsightBot's existing `tests/` directory already covers that layer with pytest.

**`eval_framework` design**

`TestCase` fields: `id`, `prompt_inputs` (a dict passed to the adapter function), `checks` (a list of check configs), `category` (`structural` / `numeric_grounding` / `judge`), and an optional `requires` tag (e.g. `ollama`) so the runner can skip cases whose dependency isn't present, printing a clear "skipped: missing dependency" rather than a false failure.

`runner.py` loads a YAML suite, calls the adapter function for each test case to get the model's raw answer, runs every configured check against that answer, and produces an `EvalResult` per test case with a pass/fail and the reason. Running the whole suite returns a list of `EvalResult`s plus a summary count.

Checks:

- `structural.py` — `is_valid_json(text)`, `has_fields(obj, required_fields)`, `max_sentences(text, n)`, `matches_regex(text, pattern)`. These are plain Python, no model call, deterministic.
- `numeric_grounding.py` — extract all numbers from the model's answer with a regex, extract all numbers from the provided `sql_result` or `retrieved_context`, and assert the answer's numbers are a subset of the source's numbers (allowing for formatting differences like `1,234` vs `1234`). This is the check for "do not invent numbers," directly enforcing the rule already written into InsightBot's own prompts.
- `judge.py` — build a grading prompt that asks a second LLM call to score the candidate answer against a stated rubric (e.g. "Does this answer rely only on the given context? Does it avoid raw SQL or JSON in the output? Answer yes or no and explain briefly"), run it `N` times (default 3, configurable), take the majority boolean verdict, and record the disagreement rate across the N runs as a `variance` field in the result. If variance exceeds a configurable threshold (default: more than 1 of 3 disagree), flag the test case as "unstable" in the report rather than silently passing or failing — this is a real signal that the rubric or the test case itself needs rewording.

`report.py` outputs a console table (test id, category, pass/fail/unstable, reason) and a Markdown version suitable for posting as a GitHub Action PR comment, grouped by category with a top-line summary count.

**Test suite content (seed these concretely, don't leave them abstract)**

`insightbot_routing.yaml` — at minimum these cases, matching the intents and routes already documented in InsightBot's README:
- "What is the total attendance?" → expect intent `total_attendance`, route not RAG.
- "Which grade has the highest attendance?" → expect intent `top_grade`.
- "Summarize attendance trends." → expect intent `trend_summary`, route RAG.
- "Give me an attendance overview." → expect intent `rag_summary`, route RAG.
- "Tell me something random." → expect intent `unknown` / fallback.

`insightbot_llm_rewrite.yaml` — synthetic `sql_result` fixtures paired with a question, checking that the LLM-rewritten answer (via `build_attendance_answer_prompt`) contains only numbers present in the fixture (numeric_grounding check), stays concise, and doesn't leak raw SQL. Include one deliberately empty `sql_result` to confirm the model says the data is unavailable rather than fabricating a number.

`insightbot_rag.yaml` — synthetic `retrieved_context` fixtures paired with a question, checking (via judge) that the answer only states facts present in context, stays within roughly 2 to 4 sentences as the prompt instructs, and never emits JSON or code (structural regex check for that one, no judge needed). Include one case with irrelevant or empty context to confirm the "data is unavailable" fallback.

**CI wiring**

`.github/workflows/eval.yml` triggers on pull requests that touch `llm/prompts.py` or `test_cases/**` (use a `paths:` filter). It installs dependencies, pulls the Ollama model in the runner (or uses a mocked/cached model response for structural-only cases if Ollama setup proves too slow for CI — note this as an open decision, not a silent shortcut), runs `python -m eval_framework.cli run --suite test_cases/ --adapter targets/insightbot_adapter.py`, and posts the Markdown report as a PR comment. The workflow should fail the check (non-zero exit) only on a genuine `fail`, not on `unstable` or `skipped`, so a flaky judge call doesn't block merges by itself — but the report must surface `unstable` results clearly so a human notices the pattern.

**Definition of done**

The framework runs standalone against a second, unrelated test suite with no code changes (prove it's actually reusable, not accidentally coupled to InsightBot). The InsightBot test suite has at least the cases listed above, passing against the current `main` branch of InsightBot. A deliberate bad prompt edit (e.g., removing the "do not invent numbers" line from `build_attendance_answer_prompt`) causes at least one numeric-grounding test to fail, proving the regression detection actually works and isn't just passing by construction. The GitHub Action runs on a test PR and posts a report comment.

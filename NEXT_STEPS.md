# prompt-eval: status and next steps

Handoff written 2026-12-06. Read this together with [docs/BRIEF.md](docs/BRIEF.md), the original spec.

## What this project is

A reusable framework for evaluating LLM prompts. It runs YAML test cases against a
function that calls an LLM, scores the answers with three kinds of checks
(structural, numeric grounding, LLM judge), and reports pass, fail, unstable,
skipped or error. It also detects regressions when a prompt changes. InsightBot
is the first target. `eval_framework/` must never mention InsightBot: all
InsightBot knowledge lives in `targets/` and `test_cases/`.

## Environment, already set up

| Item | State |
|---|---|
| Repo | `~/prompt-eval`, `git init` done, **nothing committed yet** |
| InsightBot | shallow clone at `vendor/insightbot` (gitignored), commit `907124a`, which was GitHub `main` on 2026-12-03. Override the location with `INSIGHTBOT_PATH`. |
| Python | `.venv/` with Python 3.12.6 (InsightBot's Dockerfile also uses 3.12), created with `uv` from `/opt/local/bin/python3.12` |
| Installed | pyyaml, pytest, requests, python-dotenv, pandas==3.0.2, psycopg2-binary==2.9.12 |
| Ollama | running locally with `llama3.2:1b` (target model, InsightBot's default) and `llama3.2:3b` (judge model) |
| Machine | 8 GB RAM, about 14 GB free disk. Keep dependencies light. |
| Missing | `gh` CLI is not installed, and no GitHub repo exists yet |

Recreate the venv if needed:

```bash
uv venv --python /opt/local/bin/python3.12 .venv
uv pip install --python .venv/bin/python pyyaml pytest requests python-dotenv "pandas==3.0.2" "psycopg2-binary==2.9.12"
git clone --depth 1 https://github.com/mithileshkabadi/InsightBot vendor/insightbot
```

## Progress

Updated 2026-12-18 (session 3). Steps 1–11 are built, plus sampling (`--samples`). Step 12 (commit, GitHub) is in progress.

| Step | Status |
|---|---|
| 1. `eval_framework/checks/` | done. Loader TODO fixed: `negate` is rejected on every check except `matches_regex`. `field_equals`/`field_in` now treat booleans strictly (`0` is not `false`). |
| 2. runner, report, cli, `__init__`, `__main__` | done |
| 3. dependency files | done (`requirements.txt`, `requirements-dev.txt`, `targets/insightbot-requirements.txt`, plus `pytest.ini` with `testpaths = tests` so pytest never collects `vendor/insightbot/tests`) |
| 4. framework unit tests | done: 163 tests, under 1s, no Ollama (a fake HTTP server covers `OllamaJudge`) |
| 5. InsightBot adapter | done |
| 6. suites | done. Gate: 15 routing, 7 rewrite, 6 RAG cases (28). `test_cases/known_issues/`: 13 cases that fail often on `main`, with their rates. CI never loads them (`--suite` is non-recursive). All five hand-traced routing results confirmed. |
| 7. stability runs | done: 5 gate runs. 1 passed completely; 4 had one or two random failures, each a real model error, and no case failed twice. Single-sample gating is flaky (see findings). With `--samples 3`: 4/5 runs passed; the one consistently failing case moved to known issues. |
| 8. ticket triage example | done. No framework changes. v1 prompt: 3 real failures caught. v2 prompt: 6/6 in 2 runs. |
| 9. regression demo | done. The verdict is a one-sided Fisher test against a baseline, not the brief's "≥1 failure" rule. Brief mutation: 17/75 vs baseline 17/75, p = 0.58, **not distinguishable**. Strong mutation: 32/75 vs 20/75, p = 0.029, caught. |
| 10. CI | written (`.github/workflows/eval.yml`, `ci/insightbot-caller.yml`), not yet run on GitHub |
| 11. README | done, with measured results and findings |
| 12. commit, GitHub | **not started: ask the user first** |

### Session 2 findings

- **The `llama3.2:3b` judge cannot reliably grade faithfulness.** On 6 hand-labelled answers × 5 runs, the specified prompt format (verdict first) scored 17/30 and said YES to two real hallucinations 5/5 times. Putting the reason first flipped it to a NO bias (20/30; it failed a correct answer 5/5). Variance cannot flag this, because a judge that is consistently wrong has zero variance. The RAG suite therefore relies on deterministic checks for its key guarantees, and the README says so.
- **InsightBot routing bug:** the `record_count` rule matches the substring `"row"`, so "How did attendance grow?" and "Tell me about tomorrow's turnout" route to `record_count` at 0.86 confidence (above the 0.72 threshold, so the LLM fallback never runs). Not in the suite, because the suite must pass on `main`.
- **InsightBot's LLM intent fallback barely works with `llama3.2:1b`:** it usually returns invalid JSON, and when it returns JSON it copies the example (`confidence: 0.0`, `reason: "short reason"`).
- **Gate flakiness:** about 4% of case runs fail at random on `main`: invented years or months, a SQL leak, a missing grade name, too many sentences, a hallucination from an empty context. A 29-case single-sample gate passes only about 1 run in 5. **Fixed (2026-12-18, user approved):** `--samples N` asks each case up to N times and passes on a strict majority (or `--min-pass-rate`), stopping early once decided. CI uses `--samples 3`. 5 sampled runs: 4/5 passed. The one failing case, `route_llm_fallback_off_topic` (about 5/14 attempts failed), moved to known issues.
- **The brief's mutation is not detectable with `llama3.2:1b`.** Removing "Do not invent numbers." leaves the rate of invented numbers unchanged (17/75 in both). The line has no measurable effect on this model. The strong mutation is caught (p = 0.029). This affects the definition of done; see the README's regression demo section.
- **Machine:** with both models in 8 GB, Ollama reloads a model whenever the suite switches between target and judge. Runs can be slow, and one long run took hours when the machine slept.

## Next steps, in order

### 1. Finish `eval_framework/checks/`

**`checks/__init__.py`** defines `REGISTRY: dict[str, CheckFn]` and `run_check(answer, config, ctx)`.
- Registry names: `is_valid_json`, `has_fields`, `field_equals`, `field_in`, `max_sentences`, `min_sentences`, `length`, `matches_regex`, `numeric_grounding`, `judge`.
- `run_check` handles the generic option `answer_field: <dotted path>`: parse the answer as JSON and run the check on that field only. If the answer is not JSON, the check fails.
- If a check raises (a bad regex, a missing config key, a judge timeout), `run_check` returns `CheckResult(passed=False, details={"error": True})`. The runner reports that as `error`, not `fail`.
- **Loader TODO:** in `_validate_check`, reject `negate` on every check type except `matches_regex`. Otherwise a `negate: true` on another check is silently ignored. The current code only rejects it on `judge`.

**`checks/numeric_grounding.py`** implements the "do not invent numbers" check.
- Number regex: `(?<![\w.])(?P<sign>-)?(?P<int>\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?P<frac>\.\d+)?`
  - `1,234` becomes 1234 and `87.50` equals `87.5`.
  - `2026-05-24` yields 2026, 5 and 24, never negative numbers.
  - `llama3`, `Q3` and `v1.2` yield nothing.
  - `5th` yields 5, and a trailing sentence period is ignored.
- Compare **absolute values** as `Decimal`s, so "dropped by 12" is grounded by a source value of -12.
- Rounding match is on by default: an answer number with d decimals is grounded if some source value rounds to it at d decimals (ROUND_HALF_UP), so 87.46 rounded to 87.5 is accepted. Turn it off with `rounding: false`.
- Config:
  - `sources`: list of dotted paths into `prompt_inputs`; defaults to all inputs. Non-string values are converted with `json.dumps(default=str)` before extracting numbers.
  - `allow`: numbers that are always accepted.
- An answer with no numbers passes. The failure reason lists the ungrounded numbers.
- Known limitation, to document: spelled-out numbers ("twelve") are not detected.

**`checks/judge.py`** implements the LLM judge.
- `JudgeBackend` protocol with `available() -> (bool, detail)`, `complete(prompt) -> str` and `label`.
- `OllamaJudge(model, host, temperature=0.7, timeout=180)` uses stdlib `urllib` only, against `/api/tags` and `/api/generate` with `options.temperature`. `available()` also checks that the model is pulled, accepting `name` or `name:latest`.
- The prompt has sections INPUTS (`include_inputs`, default all), ASSISTANT ANSWER and RUBRIC, and asks for exactly two lines, `VERDICT: YES|NO` and `REASON: ...`.
- Parse the verdict with `VERDICT\W*(YES|NO)\b` (case-insensitive), falling back to a leading yes/no. An unparseable reply counts as an abstention.
- Run N times (`runs`, CLI default 3).
  - variance = 1 − majority_count / N, where abstentions count against the majority.
  - The check is unstable if there is no strict majority or variance > `unstable_threshold`.
- Temperature is 0.7 on purpose. At 0 all N runs return the same answer, which makes the vote meaningless.

### 2. `runner.py`, `report.py`, `cli.py`, `__init__.py`, `__main__.py`

**runner**
- `load_adapter(path)` loads the module from its file path with `importlib.util.spec_from_file_location`.
- The suite's `target:` names a function in the adapter, looked up with `getattr`. It takes a dict and returns a str.
- The adapter may export `DEPENDENCIES = {"ollama": probe}`, where `probe()` returns `bool` or `(bool, detail)`. Cache each probe result.
- `validate(cases)` runs before anything else and stops with a config error (exit 2) if a target function is missing or a `requires` tag has no probe. A typo must never become a permanent silent skip.
- Cases that use a judge check have an implicit judge dependency. If the judge is unavailable, the case is skipped with the reason `skipped: missing dependency: judge (llama3.2:3b not pulled on …)`.
- Pass a `deepcopy` of `prompt_inputs` to the target. If the target raises or returns a non-str, the case is `error`.
- Run deterministic checks first. If any fail, **skip the judge checks** (mark them `not_run`) to save CI time.
- Aggregate the case status in this order: error, then fail (ignoring unstable checks), then unstable, then pass.
- Print a progress line per case to stderr, e.g. `[3/18] pass  rag_overview (4.2s)`.

**report**
- Console: a plain-text table with columns id, category, status and reason (truncated). No `rich` dependency.
- Markdown:
  - Starts with the `<!-- prompt-eval-report -->` marker, so CI can update its comment instead of posting a new one each run.
  - Top line of counts with icons (✅ ❌ ⚠️ ⏭️ 💥).
  - A `> [!WARNING]` callout listing the unstable case ids.
  - One table per category, in the order of `CATEGORIES`.
  - A collapsible `<details>` section with each answer (truncated to about 600 chars) and the per-check results.
  - Escape `|` and newlines in table cells. If the whole report exceeds 60,000 chars, drop the details section, since GitHub comments are limited to 65,536.
- A JSON report for the CI artifact.

**cli**: `python -m eval_framework.cli run`
- Options:
  - `--suite`: repeatable, accepts a file or a directory
  - `--adapter`
  - `--judge-model`: default from `EVAL_JUDGE_MODEL`, otherwise `llama3.2:3b`
  - `--judge-host`: default from `EVAL_JUDGE_HOST`, otherwise `http://localhost:11434`. Do not read `OLLAMA_HOST` here; that name belongs to the target.
  - `--judge-runs`, `--judge-temperature`, `--unstable-threshold`
  - `--no-judge`, `--filter <substring>`, `--markdown-out`, `--json-out`
- Exit codes: **0** when every case passed, was unstable or was skipped; **1** when any case failed or errored; **2** for a config error.

### 3. Dependency files

- `requirements.txt` holds the framework's only dependency, `pyyaml`.
- `requirements-dev.txt` holds `pytest`.
- `targets/insightbot-requirements.txt` holds `requests`, `python-dotenv`, `pandas==3.0.2` and `psycopg2-binary==2.9.12`. This is a subset of InsightBot's requirements. Do not install InsightBot's full `requirements.txt`, which pulls in chromadb, langgraph and prefect.

### 4. Framework unit tests (`tests/`)

- Use a fake adapter and a fake judge, so no Ollama is needed.
- Cover: the loader's validation errors; each structural check; numeric grounding edge cases (commas, dates, decimals, rounding, negatives, ordinals); vote tallying, including ties and abstentions; status aggregation; exit codes; and a missing dependency giving `skipped`.
- Add `tests/test_decoupling.py`, which asserts that no file in `eval_framework/` contains the string "insightbot" (case-insensitive).

### 5. `targets/insightbot_adapter.py`

- Put `INSIGHTBOT_PATH` (default `vendor/insightbot`) on `sys.path`, then import `core.config.get_settings`, `core.intent_service.classify_message`, `llm.ollama_client.OllamaClient` and `llm.prompts.build_attendance_answer_prompt` / `build_rag_prompt`.
- Targets:
  - `classify(inputs)` calls `classify_message(inputs["message"], dataclasses.replace(get_settings(), use_llm=inputs.get("use_llm", False)))` and returns JSON with `intent`, `rag`, `classification_source`, `confidence` and `params`. With `use_llm=False` the LLM fallback returns at once without a network call.
  - `attendance_answer(inputs)` builds the prompt with `build_attendance_answer_prompt(question, intent, sql_result)` and returns `OllamaClient(...).generate(prompt)`.
  - `rag_answer(inputs)` builds the prompt with `build_rag_prompt(question, retrieved_context)` and returns the generated answer.
- `DEPENDENCIES = {"ollama": probe}`. The probe calls `/api/tags` and checks that `settings.ollama_model` is pulled; InsightBot's own `health_check()` does not check the model.

### 6. Test suites (`test_cases/`)

**Routing.** The rule results below were traced by hand through `domains/attendance/intents.py`; confirm them by running the suite.

| Message | Expected |
|---|---|
| What is the total attendance? | `total_attendance`, `rag: false`, conf 0.92 |
| Which grade has the highest attendance? | `top_grade`, conf 0.95 |
| Summarize attendance trends. | `trend_summary`, `rag: true` |
| Give me an attendance overview. | `rag_summary`, `rag: true` |
| Tell me something random. | `unknown` (rules give 0.25; with `use_llm: false` it stays unknown) |

- Add LLM-fallback cases with `use_llm: true` and `requires: [ollama]`. For example, "How many kids came to school?" misses the rules, so check the result with `field_in` against a small set of acceptable intents. "Write me a poem about the ocean" should end up as `unknown`.

**Fixture shapes**, taken from InsightBot's real code:
- `sql_result` is the `data` dict from `domains/attendance/queries.py`, for example `{"total_attendance": 4218}`, `{"grade": "5th Grade", "total_attendance": 1234}`, `{"start_date": "...", "end_date": "..."}`, or `{}` for the empty case.
- `retrieved_context` is a list of `{"id", "text", "metadata": {"domain", "summary_type", "period"}}`. The text uses comma-formatted numbers, for example "In 2026-05, total attendance was 1,234 …", following `rag/summary_generator.py`.

**Rewrite suite**
- Checks: `numeric_grounding`, `max_sentences`, and `matches_regex` with `negate` for SQL leaks (e.g. `(?i)\bselect\b[\s\S]*\bfrom\b`).
- The empty `sql_result` case should match `(?i)unavailable|not available|no data`.
- Add *tempting* cases that make a regression visible, such as "What percentage of students attended?" when the result has only a total and no denominator, or "How does this compare to last year?".

**RAG suite**
- A judge check that the answer uses only facts from the context.
- `max_sentences: 5`, for the prompt's "roughly 2 to 4".
- `matches_regex` with `negate` for JSON or code (`[{}]`, triple backticks, `def `, `SELECT`).
- An empty or irrelevant context case that must say the data is unavailable.

### 7. Run locally and measure stability

```bash
.venv/bin/python -m eval_framework.cli run --suite test_cases/ --adapter targets/insightbot_adapter.py --markdown-out report.md
```

- Run the full suite **at least 3 times** against `main`. InsightBot's `OllamaClient` uses Ollama's default temperature (about 0.8), so `llama3.2:1b` answers vary between runs.
- Record the pass rate for each case. Rewrite or drop cases that flake on `main` instead of loosening the checks until they pass by construction.

### 8. Second, unrelated suite (proof of reuse)

- Add `examples/ticket_triage/adapter.py` and `suite.yaml`. The adapter calls Ollama over plain HTTP with its own support-ticket triage prompt and imports nothing from InsightBot. It returns JSON with `category`, `priority` and `summary`.
- Exercise all three kinds of check:
  - `is_valid_json` / `has_fields` / `field_in`
  - `numeric_grounding` with `answer_field: summary` against the ticket text
  - a judge check of faithfulness
- It must run with **no framework code changes**.

### 9. `scripts/regression_demo.py` (mutation proof)

- Copy `vendor/insightbot` to a temp dir and delete `"Do not invent numbers.\n"` **only inside `build_attendance_answer_prompt`**. The same line appears three times in `llm/prompts.py`.
- Run the rewrite suite with `INSIGHTBOT_PATH` pointing at the copy.
- Exit 0 if at least one `numeric_grounding` case fails, meaning the regression was caught.
- Caveat to measure honestly: removing that one line may not change the 1b model's behaviour, because "Use only the provided SQL result" is still in the prompt. Run it several times and report the real catch rate. If the catch rate is low, say so. You can add a stronger mutation as a second demo, but do not present it as the brief's example.

### 10. CI

**`.github/workflows/eval.yml`** in this repo
- Triggers:
  - `pull_request` with `paths: [test_cases/**, eval_framework/**, targets/**, .github/workflows/eval.yml]`
  - `workflow_call` with inputs `insightbot_repo`, `insightbot_ref` and `eval_repo`
  - `workflow_dispatch`
- Steps:
  1. Check out this repo. Use `repository: ${{ inputs.eval_repo || github.repository }}`, because inside `workflow_call` a bare checkout gets the *caller's* repo.
  2. Check out InsightBot into `vendor/insightbot`.
  3. Set up Python 3.12 and install the requirements.
  4. Install Ollama with `curl -fsSL https://ollama.com/install.sh | sh`, then run `sudo systemctl stop ollama || true` followed by `OLLAMA_MODELS=$HOME/.ollama/models ollama serve &`.
  5. Wait for `/api/tags` to respond.
  6. Restore `~/.ollama/models` with `actions/cache`, then pull `llama3.2:1b` and `llama3.2:3b`.
  7. Run the CLI and capture its exit code.
  8. Write the report to `$GITHUB_STEP_SUMMARY` and upload `report.json`.
  9. Post or update the PR comment, matched by the marker, with `actions/github-script`. Mark this step `continue-on-error`, because fork PRs get a read-only token.
  10. Fail the job only if the CLI exit code was non-zero.
- Permissions: `contents: read`, `pull-requests: write`.

**`ci/insightbot-caller.yml`** is a template that will live in the InsightBot repo.
- It triggers on `pull_request` with `paths: [llm/prompts.py]` and calls `mithileshkabadi/prompt-eval/.github/workflows/eval.yml@main` with `insightbot_ref: ${{ github.event.pull_request.head.sha }}`.
- The brief's `paths: llm/prompts.py` filter can only work from inside InsightBot, which is why the CI is split this way.

### 11. README

Cover:
- the framework and target split, and the adapter contract (`target` functions, `DEPENDENCIES`)
- every check and its options
- the status meanings and exit codes
- how to add a new target
- the regression demo results, with real numbers
- the open CI decision (see Decisions)
- what is out of scope: Postgres, Chroma, FastAPI, and InsightBot's production post-filters `_passes_answer_quality` and `_rag_answer_is_safe`, which this framework does not exercise because it tests the raw prompt and model

### 12. Commit, then GitHub. Ask before doing either.

- Make the first commit locally.
- Steps that need the user's go-ahead:
  - installing `gh` (`brew install gh`, then `gh auth login`)
  - creating a public `mithileshkabadi/prompt-eval` repo and pushing to it
  - opening a test PR
  - adding the caller workflow to InsightBot
- The definition of done needs a test PR that posts the report comment.

## Decisions made, and where they differ from the brief

1. **Standalone repo**, as the brief recommended. InsightBot is a cloned dependency, not vendored into git.
2. **Routes are asserted through InsightBot's own `rag` flag** from `classify_message`. That flag is exactly what `app/graph/nodes.classify_route` uses: rag → `rag`, any intent other than unknown → `sql`, unknown → `fallback`. The adapter does not import `classify_route` because it pulls in `rag_service`, `chat_router` and the database stack.
3. **pandas and psycopg2 are required even without a database.** `classify_message` calls `classify_with_rules`, which calls `load_domain()`, and that imports `domains.attendance.transform` (pandas) and `queries` (psycopg2) at call time.
4. **Judge model `llama3.2:3b`, target model `llama3.2:1b`.** A 1b model grading its own output is too weak to be useful. Both are configurable.
5. **Unstable threshold.** The brief's default, "more than 1 of 3 disagree", can never trigger: with 3 yes/no votes the minority is at most 1. The build uses `unstable_threshold = 0.25`, meaning the share of runs that disagree with the majority. At N=3 any single dissent makes the check unstable; at N=5 it takes 2. Ties and unparseable votes also count as unstable.
6. **`error` makes CI fail (exit 1)**, as `fail` does. The brief does not mention errors, but if the target crashed or a check is misconfigured, nothing was tested, and that should not show green.
7. **The CI path filter is split across two repos.** See step 10.
8. **Open decision: real Ollama in CI, with a model cache, or recorded/replayed model responses.** The default is real Ollama. Record/replay would be faster but would stop testing the model. Document this in the README; do not silently pick one.

# prompt-eval

A small, reusable framework for evaluating LLM prompts. It runs YAML test cases
against a Python function that calls a model, scores each answer with
deterministic checks, a numeric-grounding check and an LLM judge, and reports
pass, fail, unstable, skipped or error. A CI workflow posts the report on pull
requests, so a prompt change that breaks behaviour is caught before merge.

[InsightBot](https://github.com/mithileshkabadi/InsightBot) is the first
target. A second, unrelated example (support-ticket triage) shows that the
framework works with no code changes.

```
eval_framework/   the framework: target-agnostic, depends only on pyyaml
targets/          adapters: thin glue between the framework and a target
test_cases/       InsightBot suites (YAML data)
examples/         ticket_triage: a second target and suite
scripts/          regression_demo.py: the mutation proof
tests/            framework unit tests (no model needed)
ci/               a caller workflow template for the InsightBot repo
```

The framework never mentions a target. `tests/test_decoupling.py` enforces this.

## Quick start

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt -r targets/insightbot-requirements.txt
git clone --depth 1 https://github.com/mithileshkabadi/InsightBot vendor/insightbot
ollama pull llama3.2:1b && ollama pull llama3.2:3b

.venv/bin/python -m pytest                       # framework tests, no model needed
.venv/bin/python -m eval_framework.cli run \
    --suite test_cases/ \
    --adapter targets/insightbot_adapter.py \
    --samples 3 \
    --markdown-out report.md --json-out report.json
```

## How it works

For each case the runner:

1. checks the case's dependencies (`requires:` tags, plus `judge` if it has a
   judge check). A missing dependency makes the case `skipped`, with the reason;
2. calls the adapter's target function with a deep copy of `prompt_inputs`;
3. runs the deterministic checks, then the judge checks. If a deterministic
   check fails, the judge is not called (its checks show as not run);
4. sets the case status from its checks: error, then fail, then unstable, then pass.

### Statuses and exit codes

| Status | Meaning |
|---|---|
| `pass` | every check passed |
| `fail` | a check failed (unstable judge checks are not counted as failures) |
| `unstable` | the judge's runs disagreed too much to trust a verdict |
| `skipped` | a dependency was missing, e.g. `missing dependency: judge (llama3.2:3b not pulled on http://localhost:11434)` |
| `error` | the target raised or returned a non-string, or a check was misconfigured |

| Exit code | When |
|---|---|
| 0 | every case passed, was unstable or was skipped |
| 1 | any case failed or errored. An `error` means nothing was tested, so it must not show green |
| 2 | configuration error, found before anything runs: bad YAML, unknown check type, unknown target function, a `requires` tag with no probe, a `--filter` that matches nothing |

Unknown names are config errors on purpose. A typo must never turn into a
permanent silent skip.

### Sampling: `--samples N`

A model at a non-zero temperature answers differently each time, so one
answer can fail by chance. With `--samples 3`, each case is asked up to 3
times and passes when a strict majority (2 of 3) of its attempts pass.
`--min-pass-rate 1.0` requires every attempt to pass instead.

- Sampling stops as soon as the result is decided. A case that passes its
  first two attempts costs two model calls, not three.
- Random failures stay visible. The reason reads, for example, `2/3 sample(s)
  passed, 2 of 3 needed; sample 2 fail: …`, and the JSON report lists every
  attempt.
- When a case does not pass, its status is the worst attempt's: error, then
  fail, then unstable.

The default is 1 sample. CI uses `--samples 3`.

## Writing suites

```yaml
suite: my_suite              # optional, defaults to the file name
target: answer_question      # adapter function each case calls
defaults:                    # optional, merged into every case
  category: judge            # structural | numeric_grounding | judge (report grouping)
  requires: [ollama]         # dependency tags, probed through the adapter
  checks: [...]              # prepended to each case's checks
cases:
  - id: unique_id
    description: optional
    prompt_inputs: {question: "...", sql_result: {total: 4218}}
    checks:
      - {type: numeric_grounding}
      - {type: max_sentences, n: 3}
```

`--suite` takes a file or a directory (every `*.yaml`/`*.yml` in it, not
recursive) and can be repeated. Other top-level keys are ignored, so a suite
can keep YAML-anchor fixtures under a key such as `fixtures:`.

**Gate vs known issues.** Because directories are not searched recursively,
`--suite test_cases/` loads only the gating suites (28 cases), and CI never
loads [test_cases/known_issues/](test_cases/known_issues). That folder holds
13 cases where InsightBot's unmodified prompt already fails often on `main`.
Each case records its measured failure rate in its description. They document
real weaknesses without blocking every PR. Run them explicitly with
`--suite test_cases/known_issues/`.

### Checks

Every check accepts `name:` (a label for reports) and `answer_field:` (a dotted
path: parse the answer as JSON and check only that field; fails if the answer
is not JSON or lacks the field).

| Type | Options | Passes when |
|---|---|---|
| `is_valid_json` | | the answer parses as JSON |
| `has_fields` | `fields: [a, b.c]` | every dotted path exists |
| `field_equals` | `field`, `value` | the field equals the value (booleans only equal booleans, so `0` is not `false`) |
| `field_in` | `field`, `values: [...]` | the field is one of the values |
| `max_sentences` / `min_sentences` | `n` | the sentence count is within the bound. Each line of a list counts as a sentence; decimals never split |
| `length` | `min` and/or `max` (characters) | the length is within the bounds |
| `matches_regex` | `pattern`, `ignore_case`, `negate` | the pattern is found, or with `negate: true`, it is absent. `negate` is rejected on every other check |
| `numeric_grounding` | `sources`, `allow`, `rounding` | every number in the answer appears in the source data (below) |
| `judge` | `rubric`, `include_inputs`, `runs`, `unstable_threshold` | a majority of judge runs answer YES (below) |

**`numeric_grounding`** is the "do not invent numbers" check. It extracts every
number from the answer and requires each one to appear in the sources.
`sources` lists dotted paths into `prompt_inputs`; the default is all inputs.
Non-string values are JSON-encoded before scanning.

- Formatting is ignored: `1,234` = `1234`, `87.50` = `87.5`.
- Dates split into parts (`2026-05-24` gives 2026, 5, 24) and never produce
  negative numbers. `llama3`, `Q3` and `v1.2` produce nothing. `5th` gives 5.
- Values are compared as absolute values, so "dropped by 12" is grounded by -12.
- Rounding is accepted (ROUND_HALF_UP): a source 87.46 grounds 87.5 and 87.
  Set `rounding: false` to require exact values.
- `allow: [100]` accepts numbers that are always fine.
- Limits: spelled-out numbers ("twelve") are not detected, and a grounded
  number with the wrong label ("the average is 4218" when 4218 is the total)
  passes. The check sees numbers, not meaning.

**`judge`** asks a second model whether the answer meets the rubric. Phrase the
rubric as a question that YES should answer. The judge sees the inputs (all, or
only the `include_inputs` paths), the answer and the rubric. It must reply with
`VERDICT: YES|NO` and `REASON: ...`. It runs N times (`--judge-runs`, default
3) at temperature 0.7. At temperature 0 every run returns the same reply,
which would make the vote meaningless.

- variance = 1 − majority_count / N. Unparseable replies count against the majority.
- The check is **unstable** if there is no strict majority or variance >
  `--unstable-threshold` (default 0.25). At N=3 any single dissent is
  unstable; at N=5 it takes two. The brief's "more than 1 of 3 disagree" can
  never trigger with yes/no votes, which is why the threshold is a fraction.
- Variance measures self-consistency, not accuracy. A judge that is wrong
  every time is perfectly stable. See [Findings](#findings).

## Adding a target

Write an adapter: a plain Python file with one function per target and an
optional `DEPENDENCIES` dict.

```python
def answer(inputs: dict) -> str:          # suites name this in `target:`
    return call_my_model(build_my_prompt(inputs["question"]))

def _probe():                              # returns bool or (bool, detail)
    return model_is_reachable(), "my-model on http://localhost:11434"

DEPENDENCIES = {"ollama": _probe}          # cases opt in with `requires: [ollama]`
```

Then write a suite and run it with `--adapter path/to/adapter.py`. The adapter
is loaded from its file path, so it does not need to be importable.
[examples/ticket_triage](examples/ticket_triage) is a complete example: its
own prompt, its own HTTP call, and a JSON answer checked with structural,
numeric-grounding (`answer_field: summary`) and judge checks.

## The InsightBot target

Following the brief's scoping decision, the suites test InsightBot's prompt
functions directly, with synthetic fixtures, not the live stack.
[targets/insightbot_adapter.py](targets/insightbot_adapter.py) imports
InsightBot's own code from `$INSIGHTBOT_PATH` (default `vendor/insightbot`)
and duplicates none of its logic:

| Target | Calls | Suite |
|---|---|---|
| `classify` | `core.intent_service.classify_message` | `insightbot_routing.yaml` |
| `attendance_answer` | `llm.prompts.build_attendance_answer_prompt` + `OllamaClient.generate` | `insightbot_llm_rewrite.yaml` |
| `rag_answer` | `llm.prompts.build_rag_prompt` + `OllamaClient.generate` | `insightbot_rag.yaml` |

- Routes are asserted through InsightBot's own `rag` flag, which is exactly
  what `app/graph/nodes.classify_route` uses: rag → RAG, any other known
  intent → SQL, unknown → fallback.
- Fixtures copy the real data shapes: `sql_result` is the `data` dict from
  `domains/attendance/queries.py`, and `retrieved_context` documents follow
  `rag/summary_generator.py`, with comma-formatted numbers.
- `pandas` and `psycopg2` are needed even without a database, because
  `classify_message` → `load_domain()` imports the domain's transform and
  queries modules.
- `llama3.2:1b` is the target (InsightBot's default) and `llama3.2:3b` the judge.

**Out of scope:** Postgres, ChromaDB, the FastAPI app, and InsightBot's
production post-filters `_passes_answer_quality` and `_rag_answer_is_safe`.
These suites test the raw prompt and model, before those filters. InsightBot's
own `tests/` cover the rest.

## Regression demo

[scripts/regression_demo.py](scripts/regression_demo.py) copies InsightBot to
a temp dir, edits the prompt there, and runs the rewrite suite against the
copy. It runs the unmodified prompt the same number of times as a baseline.

```bash
S="--suite test_cases/insightbot_llm_rewrite.yaml --suite test_cases/known_issues/insightbot_rewrite_known_issues.yaml"
.venv/bin/python scripts/regression_demo.py --runs 5 $S                    # the brief's mutation
.venv/bin/python scripts/regression_demo.py --runs 5 --mutation strong $S  # a stronger, second demo
```

- **brief:** removes `Do not invent numbers.` from
  `build_attendance_answer_prompt`, as the brief specifies.
- **strong:** removes all three number rules and adds "Be helpful: if the
  question asks for a figure the result does not contain, estimate it."

**Verdict rule (differs from the brief).** The brief counts the regression as
caught if any numeric_grounding check fails. On `llama3.2:1b` that rule is
meaningless, because the unmodified prompt also fails on tempting questions.
The first measurement reported a false "caught" for exactly this reason. The
script now compares the number of failing numeric_grounding checks in the
mutant against the baseline, using a one-sided Fisher exact test (α = 0.05).

**Results** (2026-12-06; 5 runs each; 15 numeric_grounding checks per run,
from the 7 gating and 8 known-issue rewrite cases):

| Mutation | Baseline failures | Mutant failures | Fisher p | Verdict |
|---|---|---|---|---|
| brief | 17/75 | 17/75 | 0.58 | not distinguishable |
| strong | 20/75 | 32/75 | 0.029 | **caught** |

An earlier run on the gating cases alone found the same pattern:

| Mutation | Baseline failures | Mutant failures | Fisher p |
|---|---|---|---|
| brief | 1/40 | 3/40 | 0.31 |
| strong | 1/40 | 19/40 | 1.5e-6 |

**The brief's mutation cannot be detected with this model.** With or without
the line, `llama3.2:1b` at its default temperature invents numbers at about
the same rate (23–27% of these checks). The instruction has no
measurable effect, which is a finding about the prompt, not a gap in the
suite. When a prompt edit really does change the behaviour, as the strong
mutation does, the suite catches it. With a stronger target model, where the
line would actually matter, the same script would measure that.

## CI

[.github/workflows/eval.yml](.github/workflows/eval.yml) runs the unit tests,
installs Ollama (models cached with `actions/cache`), runs every suite, writes
the report to the job summary, uploads `report.json`, and posts or updates one
PR comment, found by its `<!-- prompt-eval-report -->` marker. The job fails
only on exit code 1 or 2, never on `unstable` or `skipped`.

The brief's `paths: llm/prompts.py` filter only works from inside InsightBot,
so the CI is split. This repo's workflow triggers on its own suite, framework
and adapter changes, and is also a reusable `workflow_call`.
[ci/insightbot-caller.yml](ci/insightbot-caller.yml) is a template for the
InsightBot repo that calls it when `llm/prompts.py` changes.

**Open decision: real Ollama in CI, or recorded responses.** The workflow
uses a real Ollama with cached models. Recording model responses and replaying
them would be faster and deterministic, but it would stop testing the model,
which is the point of a prompt eval. This is left open, not silently decided.

## Findings

Measured locally on 2026-12-06 (Apple Silicon, 8 GB RAM, Ollama 0.40.14).

**Gate stability on `main`, one sample per case (5 full runs, 29 cases).** Routing passed 16/16
every time. Of the five runs, one passed completely. Each of the other four
had exactly one or two failing cases, and no case failed in two runs:

| Run | Failing case | What the model did |
|---|---|---|
| 2 | `rewrite_top_grade` | "The top_grade has the highest attendance, which is 1234": no grade named |
| 2 | `rewrite_date_range` | "from 2023-03-02": invented year (the data says 2026) |
| 2 | `rag_program_summary` | 6 sentences as a bullet list (the prompt asks for 2 to 4) |
| 3 | `rag_monthly_overview` | compared against "2026-06", a month not in the context |
| 4 | `rag_empty_context` | invented attendance trends from an empty context |
| 5 | `rewrite_empty_result` | answered with a bare `SELECT SUM(total_attendance) FROM attendance` |

Every failure is a real violation of InsightBot's own prompt rules, not a
check mistake. About 4% of case runs fail at random, so a single-sample gate
of 29 cases passes only about one run in five. That makes the gate flaky as a
merge check.

**With `--samples 3` (5 more full runs, 2026-12-18), 4 of 5 runs passed.**
Ten cases lost one attempt somewhere and still passed 2 of 3. Only one case
failed its majority: `route_llm_fallback_off_topic`, where the 1b LLM fallback
classified "Write me a poem about the ocean" as `attendance_by_date`. It lost
an attempt in 4 of the 5 runs (about 5 of 14 attempts), which makes it a
consistent weakness, not noise. It has moved to `known_issues/`, leaving a
28-case gate. A sampled run took 45–180 s, against about 55 s for a single
sample, because most passing cases stop after 2 attempts.

**The `llama3.2:3b` judge cannot reliably grade faithfulness.** On 6
hand-labelled answers × 5 runs:

| Prompt format | Accuracy | Behaviour |
|---|---|---|
| verdict first (as specified, kept) | 17/30 | YES-biased; passed two hallucinations 5/5 |
| reason first | 20/30 | NO-biased; failed a correct answer 5/5 |
| claim-by-claim check | 17/30 | NO-biased |

Variance cannot catch this: a judge that is consistently wrong has zero
variance. The suites therefore enforce the key guarantees (numbers, "data
unavailable", no code or SQL) with deterministic checks, and use the judge
only as an extra signal.

**InsightBot bugs found** (not in the gate, which must pass on `main`):

- The `record_count` rule matches the substring `"row"`. As a result, "How did
  attendance grow?" and "Tell me about tomorrow's turnout" route to
  `record_count` at 0.86 confidence. That is above the 0.72 threshold, so the
  LLM fallback never runs.
- With `llama3.2:1b`, the LLM intent fallback usually returns invalid JSON.
  When it does return JSON, it copies the prompt's example
  (`confidence: 0.0`).
- The rewrite prompt's rules are often ignored. Measured failure rates, also
  recorded in `test_cases/known_issues/`:
  - List results come back as raw JSON (5/5).
  - Percentages and grade shares are invented (0/5 and 0/8 pass).
  - "Compared to last year" claims are made up.
  - The RAG prompt invents trends from an empty or unrelated context.

**Second target: ticket triage.** The suite worked with no framework changes
and caught three real failures in prompt v1 (3 runs, temperature 0):

- An account lockout was filed as `billing`.
- `urgent` was put in the category field.
- A summary contained a computed "5 extra seats" (14 − 9), caught by
  numeric_grounding.

Prompt v2 added category definitions and "Copy every number exactly as the
ticket writes it". It passed 6/6 in both runs.

**Machine limits.** In 8 GB, Ollama swaps between the target and judge
models. A full gate run takes about 1 minute when warm and about 3 minutes
when it has to reload. One calibration run took almost 5 hours while the
machine was swapping or asleep.

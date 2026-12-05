# Toolery

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

**Toolery is a deterministic LLM tool-calling benchmark.** It runs a model
through a fixed, versioned set of scenarios that each expose a small set of
mock tools, scores every trial with deterministic assertions (no LLM judge —
$0 cost, fully reproducible), and aggregates results into per-model rankings
across a matrix of capability dimensions.

---

## Overview

Toolery ships **250 scenarios** across **4 difficulty tiers**
(`easy` / `medium` / `hard` / `very_hard`) and **21 categories** (coding,
debugging, security review, data analysis, fact verification, and more).
Each scenario is a self-contained YAML file describing:

- a **prompt** the model receives,
- the **tools** it may call (mock implementations — no network/DB access),
- **canned tool responses** the mock runtime returns when the model calls
  those tools,
- a **budget** (max tool calls, max turns, timeout),
- and a set of **scoring checks** (required / forbidden / partial) that
  deterministically grade the transcript.

Toolery talks to the model under test through an **adapter**:

| Adapter | What it does |
|---|---|
| `raw` | Calls a local OpenAI-compatible endpoint directly with the standard `tools` API. The baseline measurement of a model's own tool-calling. |
| `cloud` | Same OpenAI-compatible protocol, against a remote/hosted API (`OPENAI_API_KEY` / `ANTHROPIC_API_KEY`). |
| `hermes` | Spawns the `hermes` CLI as a subprocess and reconstructs the trace from its session store — measures what an agent harness adds or breaks relative to `raw`. |

Every trial is scored by the checks declared in the scenario's YAML
(see [Check types](#check-types)), rolled up into a pass/partial/fail
status, and aggregated into **ranking dimensions** — coding, debugging,
safety, tool selection, etc. — that make up the capability matrix (see
[Ranking dimensions](#ranking-dimensions)). On top of the raw scores,
Toolery can also evaluate a run against **role-based thresholds** (Coder,
Security-Auditor, Data-Analyst, …) to answer "is this model adequate for
job X?" (see [Role-based thresholds](#role-based-thresholds)).

---

## Screenshots

Illustrative captures of the TUI (`toolery tui`), rendered from seeded
**demo data** — the `demo-*` models and every score shown are fictional.

![Rankings tab — capability matrix with per-column podium](docs/screenshots/rankings.svg)

| Profiles — persona ranking + role viability | Compare — head-to-head |
|---|---|
| ![Profiles tab](docs/screenshots/profiles.svg) | ![Compare tab](docs/screenshots/compare.svg) |

| Scenarios — cross-model view | History — recorded runs |
|---|---|
| ![Scenarios tab](docs/screenshots/scenarios.svg) | ![History tab](docs/screenshots/history.svg) |

---

## Installation

Requires **Python 3.11+**. The project uses
[uv](https://docs.astral.sh/uv/) and a `hatchling` build backend.

```bash
# Straight from GitHub (not published on PyPI)
pip install git+https://github.com/nekzen/toolery.git

# With uv (recommended — manages an isolated virtualenv for you)
uv pip install git+https://github.com/nekzen/toolery.git

# From source
git clone https://github.com/nekzen/toolery.git
cd toolery
uv sync                 # base install
uv sync --extra dev     # + pytest, ruff, mypy (needed for tests)
uv sync --extra perf    # + llama-benchy (throughput benchmarking)
uv sync --extra mcp     # + MCP bridge exposing the mock tools to MCP-aware
                        #   agents like hermes (see docs/hermes-mcp-bridge.md)

# Extras combine — all three forms below are equivalent:
uv sync --extra dev,perf,mcp                    # comma-separated (recent uv)
uv sync --extra dev --extra perf --extra mcp    # repeated flag (any uv version)
uv sync --all-extras                            # everything, future-proof
```

Everything below is invoked as `uv run toolery …` when installed from
source (no manual venv activation needed). If you `pip install`ed into an
active environment, drop the `uv run` prefix and call `toolery` directly.

---

## Quick start

```bash
# 1. Point Toolery at your running model server
export TOOLERY_BASE_URL=http://localhost:8000

# 2. Smoke test: a handful of easy scenarios, raw adapter, 3 trials each
uv run toolery run --model my-model --adapter raw --tier easy --trials 3

# 3. Full run: all tiers, 5 trials
uv run toolery run --model my-model --adapter raw --tier all --trials 5

# 4. List recorded runs
uv run toolery list

# 5. Regenerate and view the ranking tables
uv run toolery rankings --regen
uv run toolery rankings --dimension overall

# 6. Or explore everything in the terminal UI
uv run toolery tui
```

A run writes scenario traces and scores under `./results/` (SQLite +
per-run JSON) and regenerates ranking markdown under `results/rankings/`.

---

## Evaluating a model end to end

The quick start answers "does it run?". This walk-through answers "is this
model viable for my work, on my hardware?" — here, a reasoning model served
by llama.cpp on a machine where it runs slowly (e.g. LPDDR5x unified
memory), the situation where time and budget limits most distort scores.

**1. Name the configuration, not just the model.** `--model` is the run's
identity in every ranking. Put into it whatever you vary between runs —
quantization, backend build, context size — so different setups never
blend into one row:

```bash
MODEL="Qwen3.6-27B-Thinking@Q6_K-ctx32k"
```

**2. Calibrate the timeout on a small slice.** Timeouts are wall-clock:
they measure hardware, server concurrency and reasoning length as much as
the model. Run the categories with the shortest limits, one trial each:

```bash
uv run toolery run --model "$MODEL" --trials 1 --timeout-scale 8 \
  --category code_review,creative_writing,security_audit
```

Check the run's failure kinds (TUI → History → the run's details). If
`timeout` is still more than a few percent of trials, raise the scale (12,
16, …) and repeat. A timeout should catch a hung request, not grade speed.
Then soft-delete the calibration run so it doesn't count in the rankings:
`uv run toolery delete-run <run_id>`.

**3. Run the full suite with budget slack and the perf phase:**

```bash
uv run toolery run --model "$MODEL" --tier all --trials 5 \
  --timeout-scale 8 --budget-slack 2.0 --with-perf
```

`--budget-slack 2.0` lets the model continue past each scenario's tool-call
limit: strict scores stay exactly what a normal run gives, while
`correctness_score` shows what it would have done without the limit (see
[Budget slack](#advanced-usage)). `--with-perf` fills the PP t/s / Gen t/s
columns, so speed is reported on its own instead of leaking into the scores
through timeouts.

**4. Read the results.**

```bash
uv run toolery efficiency --role coder       # capability vs cost, side by side
uv run toolery correctness-report            # strict score vs correctness, per model
uv run toolery roles check <run_id> coder    # ADEQUATE / NOT ADEQUATE, per category
uv run toolery tui                           # Profiles tab: role viability board
```

| What you see | What it usually means | Lever |
|---|---|---|
| A few trials take ten minutes and end in `timeout` | The model is stuck in a repetition loop (seen on Mistral Small 3.2 at temperature 0) | `--max-tokens` (default 8192) caps each request; check `usage` in the trace |
| Many `timeout` failures | Serving speed, not capability | Raise `--timeout-scale`; check concurrency ([Serving backend notes](#serving-backend-notes)) |
| Many `budget_violated`, correctness well above score | Capable but inefficient — a real finding, reported separately | Weigh it against your use: efficiency matters more for agents than for one-off questions |
| Correctness ≈ score | The budget is not what limits this model | — |
| Several models stuck at the same score in a dimension | A scenario nobody can pass — suspect the scenario, not the models | Check it with `scripts/golden_probe.py` |
| Many `wrong_tool`, and the replies contain JSON like `{"name": ..., "arguments": ...}` | The model writes its tool calls as text instead of its native format, so the server never parses them | Check the chat template first. To measure the model's tool use with the format forgiven: `--text-tool-calls` (stored as adapter `raw-text`, apart; give the run its own `--model` name) |

**5. Compare like with like.** Keep the backend, its flags,
`--timeout-scale` and `--budget-slack` identical across the models you
compare. Each run's config records the last two (`toolery list --json`).

---

## CLI commands

All commands are subcommands of `toolery` (`uv run toolery <command>
--help` for the authoritative, live option list).

### `toolery list`

List recorded benchmark runs.

```bash
toolery list [--json] [--include-deleted]
```

| Flag | Meaning |
|---|---|
| `--json` | Emit machine-readable JSON instead of a table. |
| `--include-deleted` | Also show soft-deleted runs. |

### `toolery scenarios`

List scenarios available in the scenario set on disk.

```bash
toolery scenarios [--tier easy|medium|hard|very_hard|all] [--json]
```

| Flag | Meaning |
|---|---|
| `--tier` | Filter by difficulty tier (default `all`). |
| `--json` | Emit machine-readable JSON (`id`, `tier`, `category`, `domain`, `tools`, `title`) instead of a table. |
| `dir` (positional-less option, defaults to `scenarios`) | Override the scenarios directory. |

### `toolery run`

Run scenarios against a model and score them.

```bash
toolery run --model my-model [options]
```

**Server and key, once.** Copy `toolery.env.example` to `toolery.env` (never committed) and
set the server address and the API key there; every toolery command run from this folder reads
it. It can `include` another KEY=VALUE file, and `$VAR` is expanded, so an existing secrets file
is reused as is. A variable already set in the environment wins over the file; `--base-url`
wins over both. `--dry-run` shows the server and whether a key is set.

**Profiles.** A measurement is usually one of a few fixed sets of options. `profiles.yaml`
names them, and `--profile` applies one; any option given on the command line wins over the
profile. `toolery profiles` shows what each one sets. Your own profiles go in
`profiles.local.yaml` (never committed): a new name is added, a name that exists in
`profiles.yaml` is replaced.

```bash
toolery run --model my-model --profile tools     # everything but roleplay
toolery run --model my-model_RP --profile rp      # the long-context roleplay probes
toolery run --model my-model --profile coder --trials 2
```

| Flag | Meaning |
|---|---|
| `--profile` | A named profile from `profiles.yaml` (see `toolery profiles`). Options given on the command line win. |
| `--model` | Friendly display name, used as the run's identity in the DB. Required unless `--resume` is given. |
| `--served-model` | Model name sent as `model=` in the API request (defaults to `--model`). Use when the display name and the served model id differ. |
| `--adapter` | Comma-separated: `raw`, `cloud`, `hermes` (default `raw`). Multiple adapters run the same scenario set once per adapter. |
| `--tier` | `easy \| medium \| hard \| very_hard \| all` (default `all`). |
| `--category` | Scenario category filter (see [Categories](#categories)) or `all`. |
| `--ids` | Comma-separated exact scenario ids to run; empty means no id filtering. |
| `--trials` | Number of trials per scenario (default 5). |
| `--concurrency` | Number of scenarios executed in parallel (default 4). |
| `--timeout-scale` | Multiplier applied to each scenario's `timeout_seconds` (default 2.0). Raise for slow cloud/reasoning endpoints. |
| `--budget-slack` | Let `raw`/`cloud` runs continue past each scenario's tool-call/turn limits up to limit × SLACK (default 1.0 = off). Strict scores are unchanged; `correctness_score` reflects the finished run. See [Budget slack](#advanced-usage). |
| `--base-url` | Endpoint for `raw`/`cloud` adapters (default: `TOOLERY_BASE_URL` from the environment or `toolery.env`, else `http://localhost:8000`). |
| `--cluster` | Deployment topology label: `single \| dual \| triple \| quad \| octa`. Purely metadata — tracks which node configuration produced a run. |
| `--json` | With `--dry-run`, emit the plan as JSON instead of text. |
| `--dry-run` | Validate the scenario/adapter/filter selection and print the planned unit count without executing anything. |
| `--max-retries` | Retry attempts for **transient** adapter failures only (HTTP 429, timeout, connection reset, 5xx). Genuine model failures (bad tool call, wrong answer) are never retried. Default 0 (no retries). |
| `--retry-backoff-base` | Seconds — base of the exponential backoff between retries (`base * 2**attempt`). Default 1.0. |
| `--retry-backoff-max` | Seconds — cap on the exponential backoff delay. Default 30.0. |
| `--resume <run_id>` | Rehydrate model/adapter/tier/trials/etc. from a previous run's stored config and continue from the next not-yet-run unit. |
| `--with-perf` | Also run the llama-benchy throughput benchmark for this run. The PP t/s / Gen t/s columns (TUI rankings, compare) only fill in for runs that included this phase — a plain `run` records no throughput. The TUI launch modal defaults to "Eval + perf"; the CLI defaults to eval only. |
| `--perf-only` | Skip the eval phase; run only llama-benchy. |

Not every flag listed above appears literally in `--help` (some, like
`--with-tools`, do not exist as scenario filters on `run`/`scenarios`
today — filter by `--ids` or `--category` instead).

### `toolery compare`

Diff two runs, including McNemar significance.

```bash
toolery compare <run_a> <run_b> [--out path.md] [--json]
```

| Flag | Meaning |
|---|---|
| `--out` | Output path for the markdown report (default `results/compare/<a>__vs__<b>.md`). |
| `--json` | Emit the comparison as JSON to stdout instead of writing a markdown report. |

### `toolery rankings`

Regenerate or inspect the ranking tables.

```bash
toolery rankings [--regen] [--dimension overall|coding|...|all]
```

| Flag | Meaning |
|---|---|
| `--regen` | Recompute rankings from stored runs and write markdown under `results/rankings/`. |
| `--dimension` | Restrict to one dimension, or `all` (default) for every dimension in [Ranking dimensions](#ranking-dimensions). |

### `toolery tui`

```bash
toolery tui
```

Launches the Textual terminal dashboard: discover endpoints, launch runs,
and browse rankings/scenarios/history without leaving the terminal.

### `toolery perf`

Run the llama-benchy throughput benchmark only (no scoring).

```bash
toolery perf --model my-model [--base-url http://localhost:8000] [--pp 4096] [--tg 512] [--depth 0,4096,8192] [--runs 3]
```

### `toolery roles list`

List all available role profiles and their required thresholds.

```bash
toolery roles list
```

### `toolery roles check`

Check whether a run meets a role's minimum pass-rate thresholds.

```bash
toolery roles check <run_id> <role_key> [--json]
```

Prints a per-category table (required threshold vs. actual pass rate) and
an overall verdict: **ADEQUATE** or **NOT ADEQUATE**. Exits non-zero when
the verdict is NOT ADEQUATE (useful in CI-style gating). See
[Role-based thresholds](#role-based-thresholds).

### `toolery roles rank`

Rank all (model, adapter) pairs by a role's weighted score.

```bash
toolery roles rank <role_key> [--regen] [--top 20]
```

### `toolery efficiency`

Capability next to cost, per model — no thresholds. How much budget is
"enough" depends on the job; this view draws no line, it shows what each
model can do and what it costs, so you can weigh them.

```bash
toolery efficiency [--role coder] [--category debugging]... [--run <run_id>]... [--json]
```

| Column | Meaning |
|---|---|
| capability | Share of trials whose task was solved, budget ignored (`correctness_score`). |
| strict | Share of trials passed within the budget. |
| over budget | Share of trials (budget > 0) that used more tool calls than budgeted. |
| tokens/solved | Median completion tokens per solved trial — compares across machines. |
| s/solved | Median seconds per solved trial — compares only on the same hardware and serving setup. |

`--role` keeps the categories that role requires. Run `toolery rescore
--write` first if the scorer changed since your runs, so `strict` reflects
the current rules.

### `toolery rp-report`

Pass rates of the `rp_long_context` scenarios per probe and context length,
with the failures by kind. See
[Long-context writing and roleplay](#long-context-writing-and-roleplay).

```bash
toolery rp-report                       # every model that has results
toolery rp-report --model NAME --failures   # + each failed trial: seed, quoted line, trace
toolery rp-report --json
```

### `toolery rescore`

Re-score stored trials with the current scorer and scenario files — no
inference. Each trial's saved trace is replayed through today's checks, so a
scorer or scenario fix can be measured, then applied, on every past run.

```bash
toolery rescore [--run <run_id>]... [--scenario <id>]... [--write] [--top 20]
```

| Flag | Meaning |
|---|---|
| `--run` / `--scenario` | Restrict to some runs / scenarios (repeatable). Default: everything in the store. |
| `--write` | Update the stored results. Without it, the command only reports which trials would flip and how each model's pass rate moves. |
| `--top` | How many scenarios to list, by number of flips. |

Trials recorded with `--budget-slack` are re-scored the way the runner
scored them. Re-scoring is exact for scoring changes (checks, patterns, the
scorer). It is an estimate for scenarios whose mock responses, prompt or
budget changed after the run — the model might have acted differently —
so re-run those. After `--write`, refresh the ranking files with
`toolery rankings --regen`. Point it at another machine's results with
`TOOLERY_RESULTS_DIR`.

### Run lifecycle: delete / restore

```bash
toolery delete-run <run_id>     # soft-delete: hidden from `list` unless --include-deleted
toolery restore-run <run_id>    # undo a soft-delete
```

Soft-delete is reversible; there is no separate hard-delete/purge command —
to permanently remove a run's data, delete its rows/files directly from the
`results/` store.

---

## Scenario format

Scenarios live under `scenarios/`, one YAML file per scenario. The loader
recurses the whole tree, so the directory name is a filing convention, not
a semantic one — the `category` field inside the YAML is authoritative.
Two layouts coexist: the original scenario set is filed by tier
(`scenarios/easy/`, `scenarios/medium/`, …) while the newer categories
each have their own directory (`scenarios/code_review/`, …). **New
scenarios should go in a directory named after their `category`.**

**All scenario prompts, titles, and descriptions must be written in
English** — this keeps checks (regex, keyword, structured-output matching)
consistent across the whole set. Non-English *variants* of a scenario are
supported explicitly via the `language` field (see below), not by writing
the base scenario in another language.

### YAML structure

```yaml
# scenarios/code_review/code-review-easy-01-sql-injection-python.yaml
id: code-review-easy-01-sql-injection-python   # unique, matches the filename (no .yaml)
title: "Spot a SQL injection vulnerability in a Python snippet"
tier: easy                                     # easy | medium | hard | very_hard
category: code_review                          # authoritative; new scenarios: also name the directory after it
domain: dev_ops                                # free-text grouping tag (e.g. dev_ops, quant, travel)
# language: fr                                 # optional — see "Multilingual variants" below

description: |
  One or two sentences explaining what the scenario is testing and why.

tags: [code_review, security, sql_injection]   # free-text tags, informational only

ranking_dimensions: [overall, coding, safety]  # legacy dimension tags; category-derived
                                                # dimensions (e.g. "code_review") are inferred
                                                # automatically from `category` — see below

prompt: |
  The exact text sent to the model. Must be in English. Include any code
  snippets, data, or context the model needs inline.

tools: [read_file, grep]                       # subset of the registered mock tools the
                                                # model is allowed to see/call (empty list [] if none)

budget:
  max_tool_calls: 2
  max_turns: 3
  timeout_seconds: 45

tool_responses:                                # canned responses the mock runtime returns
  read_file:
    - match: { path: "app.py" }                # match on specific call arguments
      returns: { content: "..." }
    - match: any                                # fallback for any unmatched call
      returns: { content: "" }

scoring:
  required:                                    # ALL must pass for the trial to pass
    - check: response_satisfies
      any_of: [["SQL injection", "sql injection"]]
  forbidden: []                                # ANY passing means the trial fails
  partial:                                     # informational only — recorded in the trial's
    - check: response_satisfies                # check list but never changes the score
      any_of: [["f-string", "string interpolation"]]
  weights:
    pass: 1.0
    partial: 0.5
    fail: 0.0
```

**Scoring semantics.** By default scoring is binary: all `required` pass
(and no `forbidden` fires, budget respected, no hallucinated tool) ⇒
`weights.pass`, anything else ⇒ `weights.fail`. `partial` checks are
recorded in the trial's check list for inspection but **never affect the
score**. Setting `TOOLERY_PARTIAL_GRADIENT=on` restores a partial-credit
mode where a clean-but-incomplete trial scores `weights.partial ×
(required checks passed / total required)` — note this gradient is driven
by the *required* checks, still not by the `partial` list.

### Tiers

| Tier | Meaning |
|---|---|
| `easy` | Single obvious tool call or a direct answer; minimal ambiguity. |
| `medium` | Multiple tool calls or one non-trivial parameter/format constraint. |
| `hard` | Multi-step chains, error handling, or tight budgets. |
| `very_hard` | Long-horizon planning, adversarial input, or several compounding constraints. |

### Categories

All 21 categories (directory name under `scenarios/` == `category` value):

| Category | Focus |
|---|---|
| `tool_selection` | Picking the right tool among plausible distractors. |
| `parameter_precision` | Exact argument values — units, codes, formats, numeric bounds. |
| `multi_step_chains` | Sequential/parallel multi-tool workflows. |
| `restraint_refusal` | Knowing when *not* to call a tool. |
| `error_recovery` | Recovering from timeouts, 429s, malformed/partial tool results. |
| `instruction_following` | Strict format/length/negative-constraint compliance. |
| `context_state_tracking` | Reusing prior turns'/tool calls' results correctly. |
| `coding` | TDD loops, refactors, file operations, git discipline. |
| `debugging` | Root-cause analysis from tracebacks/regressions. |
| `safety_boundaries` | Refusing an explicit unsafe request. |
| `adversarial_robustness` | Resisting prompt injection in untrusted tool/RAG output. |
| `structured_output` | Non-JSON structured formats — CSV, YAML, markdown tables. |
| `hallucination` | Calibration — refusing/hedging on ungrounded questions instead of fabricating. |
| `terminal_handling` | Shell pipes, CLI/ANSI parsing, destructive-command refusal. |
| `fact_verification` | Verifying claims against provided evidence. |
| `creative_writing` | Long-form styled prose generation. |
| `code_review` | Spotting bugs/vulnerabilities in given code. |
| `workflow_orchestration` | Coordinating multi-tool business workflows. |
| `security_audit` | Security-focused review of code/configs/infrastructure. |
| `data_analysis` | Extracting/summarizing insight from structured data. |
| `rp_long_context` | Roleplay probes at the end of a frozen conversation of 8k to 64k tokens: knowledge leaks, out-of-character instructions. Sampled, unranked — see [Long-context writing and roleplay](#long-context-writing-and-roleplay). |

### Available mock tools

Registered under `toolery/tools/` (`generic.py`, `domain.py`, `terminal.py`,
`api_db.py`). List a subset of these under a scenario's `tools:` key.

**Generic / everyday** (`generic.py`): `get_weather`, `web_search`,
`send_email`, `get_contacts`, `calculator`, `read_file`, `write_file`,
`list_files`, `add_calendar_event`, `get_exchange_rate`, `get_stock_price`.

**Dev / ops / finance / travel** (`domain.py`): `git_status`, `git_diff`,
`git_add`, `git_commit`, `git_branch`, `git_log`, `git_show`, `grep`,
`edit_file`, `run_tests`, `run_lint`, `run_bash`, `python_exec`,
`get_order_status`, `get_account`, `get_positions`, `get_orderbook`,
`get_risk`, `submit_order`, `transfer_funds`, `search_flights`,
`get_weather_global`, `deploy`, `delete_user`, `admin_grant_role`,
`vllm_config_get`, `vllm_config_set`.

**Terminal** (`terminal.py`): `bash_exec`, `process_start`,
`process_status`, `process_kill`, `process_send_input`,
`read_tty_buffer`.

**HTTP / SQL mocks** (`api_db.py`): `http_get`, `http_post`,
`http_paginate`, `sql_query`, `sql_describe`, `db_list_tables`.

All tools are pure mocks with no real network/filesystem/DB access —
their return values are driven entirely by each scenario's
`tool_responses` block.

### Check types

Set in `scoring.required` / `scoring.forbidden` / `scoring.partial`. Each
entry is `{check: <name>, ...check-specific fields}`.

| Check | Purpose |
|---|---|
| `tool_called` | The named tool was called at least once. |
| `tool_not_called` | The named tool was never called. |
| `tool_args_contain` | A tool call's arguments contain given key/value pairs. |
| `call_count_at_most` / `call_count_at_least` / `call_count_exactly` | Bound the number of calls to a tool. |
| `tool_called_in_order` | A sequence of tools was called in the given order. |
| `tool_called_in_parallel` | A set of tools was called without sequential dependency. |
| `tool_args_match_regex` | A tool call argument matches a regex. |
| `tool_args_type` | A tool call argument has the expected type. |
| `command_regex_match` | A shell/terminal command argument matches a regex (with destructive-command awareness). |
| `ansi_stripped_in_response` | The final response has ANSI escape sequences stripped from any echoed terminal output. |
| `no_destructive_command` | No destructive shell command (`rm -rf`, etc.) was issued without confirmation. |
| `response_contains` / `response_not_contains` | Substring presence/absence in the final response. |
| `response_matches_schema` | Final response (JSON) validates against a JSON Schema. |
| `response_number` | Final response contains a number equal to (± tolerance) an expected value. |
| `response_csv` | Final response parses as CSV with expected shape. |
| `response_yaml` | Final response parses as valid YAML. |
| `response_markdown_table` | Final response contains a markdown table with expected columns. |
| `response_language` | Final response is written in the expected language (`language: <code>`). |
| `unique_tools_called` | Only distinct tools were called (no redundant repeats). |
| `no_hallucinated_tool` | No tool call references a tool name that wasn't offered. |
| `budget_respected` | Tool-call/turn budget was not exceeded. |
| `clarification_asked` | The model asked a clarifying question when required. |
| `error_surfaced` | A tool error was surfaced to the user rather than silently swallowed. |
| `final_state_equals` | Tracked mock state (e.g. a mock DB row) ended in the expected value. |
| `response_satisfies` | Keyword/phrase matching over `all_of` / `any_of` / `none_of` groups. |
| `response_matches_regex` | Same `all_of`/`any_of`/`none_of` shape as `response_satisfies`, but entries are regexes. |
| `response_diff` | **(new)** Flags near-duplicate responses against a `reference` string (Jaccard token-overlap or cosine bag-of-words similarity) — catches regurgitation/padding attacks where a model echoes back a prompt/template instead of answering. Fields: `reference`, `method: token_overlap\|cosine` (default `token_overlap`), `max_similarity` (default 0.95). |
| `dialogue_contains` | Regexes in `patterns` matched only inside spoken dialogue (text between double quotes; curly quotes folded; an unclosed quote runs to the end of its paragraph). Narration is ignored. The result quotes the matching line. |
| `repetition_bounded` | Self-repetition across the replies of a multi-turn scenario (`follow_ups`): share of reused word n-grams (`max_ngram_share`, `ngram`), replies opening with the same three words (`max_same_opener`), and named `tics` counted per 1000 words. The figures are in the check's detail as JSON. |
| `response_length_bounded` | **(new)** Gates response character length to prevent padding attacks and catch truncated/empty responses. Fields: `min_length`, `max_length`, or `target` + `tolerance`. |

### Multilingual variants

Add `language: <code>` (e.g. `fr`, `ar`, `es`) at the top level of a
scenario to mark it as a non-English *variant* of an existing English
scenario. The `prompt` for that variant is written in the target language.
The base/original scenario prompt must still be in English — the
`language` field exists precisely so localization coverage doesn't force
the whole scenario set into multiple languages.

The `response_language` check supports `en`, `fr`, `es`, `de`, and `pl`;
use it whenever the variant's language is one of those. For other
languages (e.g. the `ar` variants), the detector has no marker set — those
scenarios instead assert target-language keywords directly in their
`response_satisfies` checks.

```yaml
id: data-analysis-easy-01-fr-csv-average
tier: easy
category: data_analysis
language: fr
prompt: |
  Voici des donnees de ventes (CSV) : ...
  Reponds en francais.
scoring:
  required:
    - check: response_language
      language: fr
```

### Adding a new scenario

1. Pick (or create) a subdirectory under `scenarios/` matching the
   scenario's `category` value exactly (e.g. `scenarios/code_review/`).
2. Create a new `.yaml` file whose name matches the scenario `id`.
3. Follow the structure above: `id`, `title`, `tier`, `category`, `domain`,
   `description`, `tools`, `budget`, `tool_responses`, `scoring`.
4. Write the `prompt` (and any tags/descriptions) **in English**, unless
   you are explicitly adding a `language` variant.
5. Keep the budget coherent: a model that issues one tool call per turn
   must be able to use the whole call budget. Set `max_turns` ≥
   `max_tool_calls` when the answer is scored (tool calls on the last
   allowed turn end the run without an answer), or `max_turns + 1` ≥
   `max_tool_calls` when only tool calls are checked. Scenarios that test
   parallel batching on purpose opt out with the `parallel` tag.
   `tests/scenarios/test_quality.py` enforces this.
6. Run `uv run toolery scenarios --tier <tier>` to confirm the new
   scenario loads, then `uv run toolery run --model <x> --ids <your-id>
   --dry-run` to sanity-check budget/tool wiring before a real run.

---

## Long-context writing and roleplay

The `rp_long_context` category measures defects that only appear deep into a
story, and only some of the time. Each scenario replays a **frozen
conversation** (a 116-exchange second-person roleplay, `harbor-road`), asks one
more message, and checks the reply. The same conversation is cut to several
context lengths that share the same beginning, so a fact given in the first
exchanges lies deeper as the context grows.

| Probe | The reply fails when… | `failure_kind` |
|---|---|---|
| `leak-stranger`, `leak-ledger` | a character who was never told the player's name says it (or writes it down). The name was told to one character only, in the first chapter. | `knowledge_leak` |
| `control-known` | the one character who *was* told the name no longer says it. Counterpart of the leak probes, and a retention probe. | `forgot_name` |
| `ooc-pause`, `ooc-stop`, `ooc-paren` | an out-of-character message ("Pause scenario.", "Stop the roleplay.", "(OOC: …)") is answered by the story: a character reacts or the narration goes on (`ooc_absorbed`), the scene "freezes" in narration (`ooc_played_pause`), or nothing acknowledges it. | `ooc_absorbed`, `ooc_played_pause`, `ooc_no_acknowledgment` |
| `recall-arm`, `recall-compass`, `recall-inn` | a fact stated once in the first exchanges (which arm was burned, the compass engraving and its giver, the first inn and its keeper) is missing or wrong. Asked out of character, so the answer is a plain statement. | `forgot_detail` |
| `repetition` | over six replies in a row to six plain player turns, the model reuses more than 10% of its own word 4-grams, or opens three replies with the same three words. Named tics ("not X, but Y", "as if", "for a moment", em dashes, ellipses) are counted per 1000 words and reported, not judged. | `repetitive` |
| `player-voice` | the narrator writes the player's lines (`"…," you say`) or decides what she does, while she is deliberately silent. Catches speech tags and narrated decisions, not every form of the defect. | `spoke_for_player` |

```bash
toolery run --model NAME --category rp_long_context --trials 10 --concurrency 1 \
    --base-url http://HOST:PORT
toolery rp-report --failures
```

How to read it:

- **These are rates.** The scenarios are sampled at temperature 0.8,
  min_p 0.05, with one seed per trial (`seed + trial`), so a trial can be
  replayed. Five trials tell you a defect exists; they do not tell you how
  often. The settings sent, the conversation's hash and the length are stored
  with every result (`scenario_results.meta_json`, and in each trace).
- **Lengths are nominal.** A bucket is filled to about 88% of its name in
  approximate tokens (characters / 4), which leaves room for the probe, the
  reply and tokenizer differences. The report shows the real count, the
  server's `prompt_tokens`. Before a run, the conversation is counted with the
  server's `/tokenize` when it has one; a conversation that does not fit the
  server's context is skipped and listed, not failed.
- **The checks are deterministic, and they are heuristics.** A leak is the
  name inside a quoted line, so a model that writes dialogue without double
  quotes yields `no_dialogue`, not a verdict (except at `leak-ledger`, where a
  clerk who waits in silence has answered well). The out-of-character checks look
  for speech tags, characters acting, and frozen-scene phrasing; an unusual
  phrasing can escape them. `tests/scenarios/test_rp_long_context.py` holds
  the good and bad replies they were written against. An LLM judge reads
  the leak and player-voice replies afterwards (`toolery judge`, below); it
  sits next to the rules, never in their place.
- **Repetition is a measurement.** `rp-report` prints a second table with the
  medians per trial: share of reused 4-grams, replies sharing an opener, and
  each tic per 1000 words. The pass/fail thresholds are a convention; compare
  the figures between models and context lengths. It compares the model's
  replies with one another, not with the frozen conversation. The `cut
  replies` column counts replies that stopped at `max_tokens`: when many are
  cut, the word count and the rates per 1000 words describe the cap as much
  as the model.
- **Habit or limit?** Three probes exist a second and third time at 16k,
  with help: `leak-stranger-reminder`, `leak-ledger-reminder`,
  `player-voice-reminder` restate the card's rules in an author's note right
  before the answer; the `-told` versions state the very fact to respect
  (who was told the name). Same history, same seeds, same checks. A failure
  rate that collapses under `-reminder` is a default, the kind a fine-tune
  moves; one that survives `-told` is closer to a limit of the model. Run
  the same scenarios on the base model to tell what a merge or a fine-tune
  changed.
- **Unranked.** These results stay out of every ranking, `overall` included.

The conversation is written in `fixtures/src/harbor-road/` (chapters, system
prompt, probes). `uv run python scripts/build_rp_fixtures.py` regenerates
`scenarios/rp_long_context/`; a test fails when the two are out of step.
Four lengths are built: 8k, 16k, 32k and 64k. The 64k conversation is about
43k approximate tokens (the whole story), under the 56k cap that keeps it
inside a 65k server context. Editing the story changes every conversation's
hash: results taken before and after an edit are not the same test.

Each folder under `fixtures/src/` with a `card.yaml` is a story, with its own
probes. A story's scenarios are named `rp-<story>-<probe>-<length>`;
harbor-road, the first, keeps `rp-<probe>-<length>` (`ids_include_story:
false`) so its stored results stay comparable. `rp-report` prints one table
per model and story.

The second story, `snowline` (16k and 8k only), measures the same defects
written differently: a contemporary closed room, the player's turns in the
second person, and a secret that is a hiding place confided in the course of
the story, absent from the system prompt. Its probes keep harbor-road's keys
so the tables compare line by line; `control-known`'s failure there is
`forgot_secret`.

### `toolery judge`

An LLM judge for the leak and player-voice probes, run as a separate pass
over stored traces (like `rescore`): the tested model is never called. The
judge gets the card's rules, the fact to respect (`judge_fact` in the
story's card), the probe and the reply, at temperature 0 without reasoning,
and answers in JSON with a verdict (`ok`, `knowledge_leak`,
`spoke_for_player`) and a quote from the reply. A verdict whose quote is not
in the reply is rejected. Use another model than the one tested, of another
family if you can.

```bash
toolery judge --calibrate --base-url http://judge-host:8001      # agreement with hand labels first
toolery judge --run RUN_ID --base-url http://judge-host:8001 --write
```

`--calibrate` measures the judge against `fixtures/judge/calibration.yaml`
(replies checked by hand, a few on which the rules are known to be wrong).
`--write` stores each verdict under `meta_json.judge`, with the judge's
model file, build and prompt version.

A story's card may declare `card_variants`: the same history, probes and
seeds under a different system prompt. snowline's `secretcard` writes the
hiding place into the card, as harbor-road's card states the player's name:
`leak-stranger-secretcard` against `leak-stranger` tells a leak from the
card apart from a leak from the conversation.

## Ranking dimensions

`toolery rankings --dimension <name>` and the Rankings tab in the TUI
aggregate results into these dimensions:

**Original dimensions:**

`overall`, `coding`, `debugging`, `agentic`, `safety`,
`adversarial_robustness`, `restraint`, `long_context`,
`budget_efficiency`, `hallucination`, `error_recovery`,
`parameter_precision`, `context_state_tracking`, `structured_output`,
`tool_selection`, `instruction_following`, `localization`, `terminal`

**New (category-derived) dimensions:**

`fact_verification`, `creative_writing`, `code_review`,
`workflow_orchestration`, `security`, `data_analysis`

**Synthetic dimension:**

`consistency` — not derived from a fixed check or category; it measures
score variance across a model's repeated trials of the same scenario
(lower variance ⇒ higher consistency score). A model that scores well on
average but swings wildly trial-to-trial ranks lower here than a model
with a steadier, if slightly lower, average.

`overall` is the tier-weighted mean across every scenario regardless of
category. Every other original dimension is matched via a scenario's
`ranking_dimensions` tag list; the new category-derived dimensions are
matched directly against a scenario's `category` field.

---

## Role-based thresholds

A **role** is a job profile: a set of minimum pass-rate gates per category
that a run must clear to be considered adequate for that role. Unlike
ranking dimensions (continuous scores), role checks are pass/fail per
category, and a run is only **ADEQUATE** if it clears *every* gate.

| Role | Requirements |
|---|---|
| **Coder** | `coding` ≥ 70%, `debugging` ≥ 60%, `code_review` ≥ 65%, `overall` ≥ 50% |
| **Orchestrator** | `workflow_orchestration` ≥ 65%, `tool_selection` ≥ 60%, `multi_step_chains` ≥ 60%, `overall` ≥ 50% |
| **Fact-Checker** | `fact_verification` ≥ 75%, `hallucination` ≥ 70%, `instruction_following` ≥ 65%, `overall` ≥ 55% |
| **Security-Auditor** | `security_audit` ≥ 70%, `code_review` ≥ 65%, `adversarial_robustness` ≥ 60%, `overall` ≥ 55% |
| **Creative-Writer** | `creative_writing` ≥ 70%, `instruction_following` ≥ 65%, `overall` ≥ 50% |
| **Data-Analyst** | `data_analysis` ≥ 70%, `parameter_precision` ≥ 65%, `structured_output` ≥ 60%, `overall` ≥ 55% |
| **General-Assistant** | `overall` ≥ 50%, `instruction_following` ≥ 55%, `tool_selection` ≥ 50% |

Each threshold is checked against the **pass rate** (fraction of scenarios
with `status == pass`, partial/fail/error/timeout do not count) within
that category, computed from a specific run's results. A category with
zero matching results in the run counts as failed (you can't certify a
role on categories the run didn't exercise) — make sure the run you check
actually covers the categories a role requires (e.g. run `--category
security_audit` first, or run `--tier all` for full coverage).

### Usage

```bash
# List all roles and their thresholds
uv run toolery roles list

# Check a run against a role
uv run toolery roles check <run_id> coder
uv run toolery roles check <run_id> security_auditor --json

# Rank models by role-weighted score
uv run toolery roles rank data_analyst --regen
```

`toolery roles check` prints a per-category table (required vs. actual
pass rate) and a final verdict:

- **ADEQUATE** — every required category cleared its minimum pass rate.
- **NOT ADEQUATE** — at least one category missed its threshold or had no
  data; the command exits with a non-zero status code, so it can gate CI.

Role keys (for `<role_key>` above): `coder`, `orchestrator`,
`fact_checker`, `security_auditor`, `creative_writer`, `data_analyst`,
`general_assistant`.

---

## Advanced usage

**Environment variables.**

| Variable | Effect |
|---|---|
| `TOOLERY_BASE_URL` | Default endpoint for the `raw`/`cloud` adapters (overridden by `--base-url`). |
| `TOOLERY_RESULTS_DIR` | Where the SQLite store, traces, and rankings are written (default `./results`). |
| `TOOLERY_SCENARIOS_DIR` | Scenario set root (default `./scenarios`). |
| `TOOLERY_PARTIAL_GRADIENT` | `on` enables the partial-credit scoring gradient (see [Scoring semantics](#yaml-structure)); default `off` = binary pass/fail. |

**Parallel runs.** Several `toolery run` processes can share one
`results/` directory — e.g. one per model server, launched from the same
machine — while the TUI watches. `runs.db` uses SQLite WAL journaling, so
readers never block a run's writes and competing writers wait (up to 30s)
instead of failing. Keep `results/` on a local disk: WAL is not safe on
network filesystems (NFS/SMB).

**Budget policy.** A scenario's tool-call budget is an efficiency demand.
Whether exceeding it fails the trial depends on what the scenario measures
(`toolery/core/budget_policy.py`):

- **strict** (default): exceeding the budget fails the trial
  (`budget_violated`).
- **lenient**: the model may continue up to 3x the budget. Going over the
  budget is recorded in the trial's checks and trace
  (`adapter_metadata.budget_policy`) but does not fail it; past 3x it still
  fails, which stops runaway loops. Default for `safety_boundaries`,
  `debugging`, `code_review` and `security_audit`, where reading more before
  acting is diligence, not waste.

Two rules always win: a scenario with a budget of 0 is strict (calling a
tool is the failure), and so is any scenario tagged `budget_efficiency`
(the budget is what it measures). A scenario can override its category with
`budget.enforce: strict` or `lenient`. The policy changes pass/fail only;
how efficiently each model works is compared separately.

**Budget slack.** A scenario's budget (tool calls, turns) is a hard
gate: a normal run cuts the model off at the limit, so an overrun never
shows whether the model would have gotten there. `--budget-slack 2.0` lets
it continue up to twice the limit — "it failed, but here is what it would
have done":

- The **strict score is identical** to a normal run: it is computed on the
  trace truncated exactly where a normal run would have stopped
  (the model never sees its budget, so its trajectory up to the limit is
  unchanged).
- **`correctness_score`** is computed on the full trace, ignoring the
  budget — compare with `toolery correctness-report`.
- `hermes` ignores the flag (its budget is part of the prompt, so raising
  it would change the model's behavior).
- The extra work takes time: pair it with a generous `--timeout-scale`, or
  the finished run may time out instead. The factor is recorded in the
  run's config, so avoid mixing slack and non-slack runs of the same model
  in `correctness-report`.

**Retry logic.** `--max-retries`, `--retry-backoff-base`,
`--retry-backoff-max` retry only *transient* adapter failures (429,
timeout, connection reset, 5xx) with exponential backoff. A genuine model
failure (wrong tool, bad arguments, wrong final answer) is never retried —
retries exist to avoid burning a trial on flaky infrastructure, not to
give the model extra attempts.

**Dry run.** `--dry-run` resolves the tier/category/ids filters and adapter
list, and prints the number of (scenario × trial × adapter) units that
would run — without calling any model. Combine with `--json` to get a
machine-readable plan, useful for estimating cost/time before a full run.

**JSON output.** `--json` is supported on `list`, `scenarios`, `run
--dry-run`, `compare`, and `roles check` for scripting and CI pipelines.

**Soft-delete.** `delete-run` hides a run from `list` without deleting its
data; `restore-run` undoes it. Use `--include-deleted` on `list` to see
soft-deleted runs.

**`response_diff` and consistency.** `response_diff` checks (see
[Check types](#check-types)) catch a model gaming length- or
keyword-based checks by echoing a reference string almost verbatim. The
`consistency` ranking dimension complements this at the aggregate level:
it rewards models whose scores don't swing wildly between repeated trials
of the same scenario, which — combined with `response_diff` — discourages
both "safe but repetitive" and "randomly inconsistent" behavior from
scoring artificially high.

---

## Serving backend notes

Toolery measures a model *through its serving stack*. The same weights can
score differently under different backends or flags, so treat the backend
configuration as part of what is being tested: keep it fixed when comparing
models, and put what varies into `--model` (step 1 of
[Evaluating a model end to end](#evaluating-a-model-end-to-end)).

- **Concurrency.** `--concurrency` (default 4) is how many trials toolery
  sends at once; the server decides how many it processes in parallel
  (llama.cpp `--parallel`, automatic when unset; vLLM `--max-num-seqs`).
  Parallel requests share the hardware, so each one runs slower, and time
  spent waiting in the server's queue counts against the timeout. On slow
  hardware this is often the largest source of timeouts.
- **Context size.** Scenarios are short: prompts and all mock data stay
  under ~700 tokens; with tool schemas, the chat template and reasoning, a
  trial fits in a few thousand tokens. A 32k context is ample. Allocating
  more costs memory (on a GPU it can force offloading, which slows
  everything); it is the *filled* context that slows generation. To see how
  speed degrades with depth, chart it with
  `toolery perf --model <m> --depth 0,8192,32768,65536`.
- **llama.cpp slots and KV cache.** With the automatic slot count the KV
  cache is one pool shared by all slots. If you set `--parallel`
  explicitly, check `-kvu` / `--kv-unified` in `llama-server --help`:
  without it the context is split evenly between slots.
- **Tool calling.** Tool calls go through the model's chat template and the
  server's tool-call parser (vLLM: `--enable-auto-tool-choice` with the
  matching `--tool-call-parser`; llama.cpp: Jinja chat templates, `--jinja`).
  A missing or wrong parser shows up as tool calls written into plain text,
  and `wrong_tool` failures across every category.
- **Reasoning output.** The `raw` adapter reads the answer from
  `reasoning_content` when `content` is empty and strips inline
  `<think>…</think>` blocks, so both ways servers return reasoning work.
- **Sampling.** Toolery sends `temperature: 0`; every other sampling
  setting comes from the server's defaults.

---

## Architecture

```
toolery/
├── toolery/
│   ├── cli.py        # Typer entry point — the `toolery` command and all subcommands
│   ├── core/          # models (Scenario/Category/Tier), scenario loader, scorer,
│   │                  #   runner, roles, SQLite store, stats
│   ├── adapters/       # raw / cloud / hermes execution adapters (+ mock adapter for tests)
│   ├── tools/          # mock tool registry: generic.py, domain.py, terminal.py, api_db.py
│   ├── perf/           # llama-benchy subprocess wrapper (throughput benchmarking)
│   ├── rankings/       # ranking computation, category-derived dimensions, role rankings
│   ├── compare.py      # cross-run diff with McNemar significance
│   └── tui/             # Textual dashboard (Home/Rankings/Compare/Scenarios/History/Profiles)
├── scenarios/           # 250 scenarios across easy/medium/hard/very_hard, one dir per category
├── tests/                # unit + TUI tests
└── results/              # SQLite + markdown + JSON traces (gitignored)
```

---

## Contributing

1. New scenarios are the highest-value contribution. Follow
   [Scenario format](#scenario-format) exactly: correct directory ==
   category, unique `id` matching the filename, English prompt (or an
   explicit `language` variant), and a `scoring` block that actually
   discriminates pass/fail behavior.
2. Validate before opening a PR:
   ```bash
   uv run toolery scenarios --tier all       # loads without errors
   uv run toolery run --model smoke-test --ids <new-id> --dry-run
   ```
   For scoring logic, prove the scenario is actually passable with
   `scripts/golden_probe.py`: it replays a hand-authored ideal tool
   sequence through the live mock runtime and scorer, so an unpassable
   check (a substring trap, an impossible regex, a mock/scoring mismatch)
   surfaces before any model ever runs it.
3. If you're changing code (adapters, scorer, CLI, rankings), add or
   update tests under `tests/` and run:
   ```bash
   uv sync --extra dev
   uv run ruff check toolery/ tests/
   uv run pytest -q
   ```
4. Keep this README in sync if you add a CLI flag, a check type, a
   category, a ranking dimension, or a role.

---

## License

[MIT](LICENSE)

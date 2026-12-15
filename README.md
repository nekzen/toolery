# Toolery

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

**Toolery measures how well a model calls tools, through its own server.** It
sends a fixed, versioned set of scenarios to an OpenAI-compatible endpoint
(llama.cpp, vLLM, a hosted API), gives the model mock tools with canned
responses, and grades every trial with deterministic checks. No model grades
the score, so a run costs nothing beyond the inference and can be re-scored
later from its stored traces.

It ships **280 scenarios**: 200 on tool use, code, restraint, structured
output and reasoning, across 20 categories and 4 tiers, and 80 long-context
roleplay probes. Results go to a local SQLite database, and a terminal UI
shows them.

Toolery is a fork of karol.palys' toolery 0.4.1. See the
[CHANGELOG](CHANGELOG.md) for what changed since.

![Rankings: each model's latest run on a profile](docs/screenshots/rankings.svg)

*Screenshots are rendered from demo data (`scripts/make_screenshots.py`): the
`demo-*` models and their scores are fictional.*

---

## Install

Requires **Python 3.11+** and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/nekzen/toolery.git
cd toolery
uv sync                      # base install
uv sync --extra perf         # + llama-benchy, for speed measurements
uv sync --extra dev          # + pytest and ruff, for development
uv sync --all-extras         # everything
```

Commands below are written `toolery …`; from the source folder, run them as
`uv run toolery …`.

---

## Configure

**The server and its key: `toolery.env`.** Copy the example and fill it in.
The file is never committed, and every toolery command run from this folder
reads it.

```bash
cp toolery.env.example toolery.env
```

```bash
# toolery.env
TOOLERY_BASE_URL=http://localhost:8000
OPENAI_API_KEY=your-key            # only if the server requires one
```

The file holds `KEY=VALUE` lines and nothing is executed. It can
`include` another file, and `$VAR` is expanded, so a secrets file you
already keep can be reused as is:

```bash
include ~/path/to/secrets.env
OPENAI_API_KEY=$NAME_OF_THE_KEY_IN_THAT_FILE
```

A variable already set in your environment wins over the file, and
`--base-url` wins over both.

**What to measure: profiles.** A measurement is usually one of a few fixed
sets of options. `profiles.yaml` names them:

| Profile | Categories | Purpose |
|---|---|---|
| `tools` | every category but roleplay (20) | Tool use, restraint, structured output, code, reasoning. |
| `coder` | `coding`, `debugging`, `code_review` | Writing, fixing and reviewing code. |
| `rp` | `rp_long_context` | Long-context roleplay probes, 8k to 64k tokens. |
| `language_quality` | Technical answers in French or English: in the asker's language and words, consistent terms, few plain grammar errors. Separate `language` profile. See [Language quality](#language-quality). |

All three run 5 trials, one at a time (`concurrency: 1`), with a generous
timeout (`timeout_scale: 8`); `tools` and `coder` also set
`budget_slack: 2` (see [Scoring](#how-the-score-works)). `toolery profiles`
shows what each one sets.

Your own profiles go in `profiles.local.yaml`, which is never committed. A
new name is added; a name that already exists in `profiles.yaml` is
replaced. The keys are `category` (a list, or `all`), `tier`, `trials`,
`concurrency`, `timeout_scale`, `budget_slack`, `max_tokens`,
`parallel_tool_calls` and `base_url`.

```yaml
# profiles.local.yaml
quick:
  description: "A short smoke test."
  category: [tool_selection, parameter_precision]
  tier: easy
  trials: 1
```

---

## Measure a model

```bash
toolery run --model Qwen3.6-27B --profile tools --note "Q6_K · llama.cpp b8200 · ctx 32k"
```

- `--model` is the run's identity in every view. Keep it short: one name per
  model you want to compare.
- `--note` is free text stored with the run, shown in Rankings and History.
  Put there what describes the setup: the quant, the machine, the server
  build, the context size.
- `--profile` applies a profile. Any option given on the command line wins
  over it (`--profile coder --trials 2`).
- `--served-model` is the name sent in the request when the server expects
  another one than `--model`.

Other options you will use:

| Option | Effect |
|---|---|
| `--dry-run` | Prints the plan (server, whether a key is set, profile, note, number of trials) and calls nothing. Add `--json` for a machine-readable plan. |
| `--resume RUN_ID` | Continues an interrupted run from its first missing trial, with its stored options. |
| `--with-perf` | Also measures speed with llama-benchy (needs the `perf` extra). Off by default: speed is a separate question from capability. |
| `--perf-only` | Speed only, no scenarios. |
| `--category`, `--tier`, `--ids` | Pick scenarios without a profile. |
| `--trials`, `--concurrency`, `--timeout-scale`, `--budget-slack`, `--max-tokens` | What a profile sets, one by one. |
| `--no-parallel-tool-calls` | Asks the server for one tool call per turn. Only for a model whose server mishandles parallel calls: the four scenarios tagged `parallel` need several calls in one turn. |
| `--text-tool-calls` | Accepts tool calls written as JSON in the reply text (stored as adapter `raw-text`, apart from native calls; give the run its own `--model` name). |
| `--max-retries` | Retries transient failures only (429, 5xx, timeouts, connection resets), never a wrong answer. |

`toolery run --help` lists every option.

**From the TUI.** `toolery tui` → Home → *Scan endpoints* finds the servers
running on this machine; *RUN TEST* opens the launch window. Pick a profile
(or *custom* to choose categories and tiers), write the note, and start.
The launch window runs the evaluation only unless you ask for speed.

**Slow hardware.** Timeouts are wall-clock: they measure the hardware, the
server's queue and the length of reasoning as much as the model. Calibrate
on a small slice first (`--trials 1 --category code_review,security_audit`)
and raise `--timeout-scale` until `timeout` is rare. A timeout should catch
a hung request, not grade speed. Soft-delete the calibration run afterwards
(`toolery delete-run RUN_ID`).

---

## Read the results

### In the TUI

`toolery tui` has four tabs.

**Home** finds endpoints, launches runs, follows the current run trial by
trial, and summarises the last run: score, correctness, pass rate per tier,
weakest and strongest categories.

![Home](docs/screenshots/home.svg)

**Rankings** shows, for the profile picked at the top, each model's most
recent run that has results in that profile's categories, scored on those
categories only. There is no average across runs: a new run of a model
replaces its row. The columns are explained under the table. Mark two rows
with `m`, then press `c` to compare them.

**Compare** puts two runs side by side: scores with their margins, each
category, and the scenarios whose result changed, with how the worse side
failed. `Esc` goes back.

![Compare](docs/screenshots/compare.svg)

**History** lists every run with its score, correctness, profile and note.
*Details* opens a run's report. Press `d` on one run, then on another, to
compare them. *Remove* (or `Delete`) soft-deletes a run.

![History](docs/screenshots/history.svg)

**Scenarios** shows one scenario at a time: its task, its prompt, and how
each model did on it.

![Scenarios](docs/screenshots/scenarios.svg)

### On the command line

```bash
toolery list                          # runs, newest first (--json, --include-deleted)
toolery compare RUN_A RUN_B           # diff of two runs, with McNemar significance
toolery correctness-report            # strict score beside correctness, per model
toolery rp-report --failures          # roleplay probes per probe and context length
```

---

## How the score works

- **Score** = trials passed / trials run, on the categories you are looking
  at. No weight per category or tier: every trial counts the same.
- **±** is a 95% margin, computed over scenarios: 1.96 × the standard
  deviation of the scenarios' pass rates / √(number of scenarios). Toolery
  sends `temperature: 0`, so a scenario's five trials nearly always agree;
  the real sample is the scenarios, not the trials. A margin over trials
  would claim a precision the run does not have. Two models whose scores
  differ by less than the margin are not distinguishable.
- **Budget.** A scenario's budget (tool calls, turns) is the path its
  author expected. It is lenient by default: a model may take up to three
  times as many calls, the overrun is recorded (`toolery efficiency` shows
  it), and only past that cap does the trial fail as `budget_violated`, so
  a careful model is not failed for reading before acting, while one that
  goes round in circles still is. Two cases stay strict: `restraint_refusal`
  (not calling tools is what it measures) and a zero budget. A scenario can
  set `budget.enforce: strict` itself.
- **Correctness** ignores the budget. On a strict scenario run with
  `--budget-slack 2`, the model may continue up to twice the limit; the
  score is computed on the trace cut where a normal run would have stopped,
  while correctness tells whether the model would have got there.
- **Floor and ranking.** A scenario can belong to one of two sets, apart
  from its tier: `floor` (what any usable model must hold) or `ranking`
  (what tells usable models apart). A run's summary then shows the floor as
  x/y with the scenarios that slipped by name, and the ranking set as a
  profile per category and per role (`ranking_dimensions`). There is no
  weighting and no global figure: Overall stays a plain mean, for
  reference. `toolery scenario-stats --propose-sets` proposes a set per
  scenario from the runs already made; a person writes the accepted ones.
- **Judge** and **speed** stay apart from the score. The LLM judge reads
  some roleplay replies (below); llama-benchy measures prompt processing and
  generation speed when you ask for it. Neither changes the score, which
  stays deterministic.

Each trial passes when all its `required` checks pass, no `forbidden`
check fires, the budget is respected and no tool is invented. Scoring is
binary by default; see [Scenarios](#scenarios) for the check types.

The roleplay probes are the exception to temperature 0: they are sampled
at a writing temperature with one seed per trial, so their results are
rates.

---

## LLM judge

The roleplay leak and player-voice probes are graded by rules, which are
heuristics. `toolery judge` runs an LLM judge over the stored replies
afterwards, as a separate pass; the tested model is never called. The
judge gets the card's rules, the fact to respect, the probe and the reply,
at temperature 0 without reasoning, and answers in JSON with a verdict
(`ok`, `knowledge_leak`, `spoke_for_player`) and a quote from the reply. A
verdict whose quote is not in the reply is rejected. Use another model than
the one tested, of another family if you can.

```bash
toolery judge --calibrate --base-url http://JUDGE_HOST:PORT        # agreement with hand labels first
toolery judge --run RUN_ID --base-url http://JUDGE_HOST:PORT --write
```

`--calibrate` measures the judge against `fixtures/judge/calibration.yaml`
(replies checked by hand). `--write` stores each verdict under
`meta_json.judge`, with the judge's model, build and prompt version. The
Judge column in Rankings is the share of judged trials the judge passed.

## Language quality

The `language_quality` scenarios ask technical questions in French and in
English and check the answer's language, not only its content. The check is
deterministic and does not prescribe a norm: the user's own words are the
reference. A user who writes « fine-tuning » should get « fine-tuning » back,
and a user who writes « plongements » should get « plongements »; neither
side is the correct one. Register, style, regionalisms, anglicisms,
typography and punctuation are never counted. Grammar counts only
agreement, conjugation and confused words (homophones and paronyms), using
[LanguageTool](https://languagetool.org) in fr-CA and en-US, with spelling
excluded. The rules that flag correct sentences of a variety (Quebec French
« c'est-tu », « faut le faire », negation without « ne »; English « less
tokens », « I seen », « might could ») are switched off in
`toolery/data/languagetool_disabled.yaml`.

Grammar needs a LanguageTool server; `toolery run` refuses to start these
scenarios when none answers. Either route works (Java 17+):

```bash
docker run -d -p 8081:8010 erikvl87/languagetool
# or the jars from Maven Central (org.languagetool:languagetool-server and
# language-fr, language-en, with their dependencies), then:
java -cp "lib/*" org.languagetool.server.HTTPServer --port 8081
```

```bash
export TOOLERY_LANGUAGETOOL_URL=http://localhost:8081
toolery run --model MODEL --base-url http://HOST:PORT/v1 --profile language
```

To check the disabled list against text you know to be correct (your own
writing, one sentence per line), run
`python scripts/calibrate_languagetool.py fr your.txt`: every rule it prints
flagged a correct sentence and belongs in the disabled list. The probe
sentences are in `toolery/data/languagetool_probes/`.

---

## Maintenance

```bash
toolery rescore                       # which trials would flip under today's scorer
toolery rescore --write               # apply it to the stored results
toolery import-runs ../other/results  # bring in another machine's runs (--dry-run first)
toolery delete-run RUN_ID             # soft-delete: hidden, data kept
toolery delete-run --before 2026-12-08  # every run started before a date
toolery restore-run RUN_ID            # undo it
```

- **`rescore`** replays every stored trace through the current checks and
  scenario files, without inference. It is exact for scoring changes; for a
  scenario whose prompt, mock responses or budget changed, it is an
  estimate (the model might have acted differently), so re-run those.
  `--run` and `--scenario` narrow it.
- **`import-runs`** copies the runs this database does not have yet from
  another toolery results folder (results, speed, trace folders). Runs
  already here are never touched. Useful to gather measurements taken on
  several machines in one place.
- **Soft-delete** hides a run from every view; `list --include-deleted`
  still shows it. There is no hard delete.

Results live in `./results/` (`runs.db` and one trace folder per run);
`TOOLERY_RESULTS_DIR` points elsewhere. Several `toolery run` processes can
share the folder while the TUI watches it (SQLite WAL); keep it on a local
disk, not a network share.

---

## Scenarios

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

ranking_dimensions: [overall, coding, safety]  # tags for `toolery rankings` dimensions;
                                                # the TUI uses `category` only
set: ranking                                    # optional: floor | ranking (see How the
                                                # score works); independent of the tier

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

All 22 categories (directory name under `scenarios/` == `category` value):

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
| `rp_long_context` | Roleplay probes at the end of a frozen conversation of 8k to 64k tokens: knowledge leaks, out-of-character instructions. Sampled; shown under the `rp` profile, kept out of `toolery rankings`. See [Long-context roleplay probes](#long-context-roleplay-probes). |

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

A scenario where the model changes things needs a world that reacts:
otherwise a file reads back unchanged after an edit, and a careful model
that checks its work finds a world that contradicts it. A rule can depend
on earlier calls and their arguments with `when` (every condition holds)
and `unless` (no condition holds); each condition is `{tool, match, after}`,
`after` meaning "made after the first call of that tool". Rules are tried
in order, so put the most specific state first:

```yaml
read_file:
  - match: { path_regex: 'billing\.py$' }
    when: [{ tool: edit_file, match: { path_regex: 'billing\.py$' } }]
    returns: "def calculate_total(items): ..."
  - match: { path_regex: 'billing\.py$' }
    returns: "def compute_total(items): ..."
run_lint:
  - match: any
    when: [{ tool: edit_file, after: run_lint }]
    returns: "All checks passed."
  - match: any
    returns: "billing.py:5:80: E501 line too long (91 > 79 characters)"
```

A condition can also take `latest_of` (a match for a family of calls: the
most recent call of that family must match `match`, "the last checkout is
c001"). A rule with `echo_last: {tool, arg, match}` returns that argument of
the most recent matching call, so a file reads back exactly as the model
wrote it; the rule is skipped while there is none:

```yaml
read_file:
  - match: { path_regex: 'order\.py$' }
    echo_last: { tool: write_file, arg: content, match: { path_regex: 'order\.py$' } }
  - match: { path_regex: 'order\.py$' }
    returns: "SHIPPING = 5.0 ..."
```

A rule with `apply_edits: {tool, match}` replays the model's earlier edits
on its `returns` (the file as it was): a `content` argument replaces the
text, a find/replace pair (`find`/`replace`, `old_string`/`new_string` or
`old_str`/`new_str`) replaces its first occurrence. A file edited by
find/replace reads back as the model left it; on a shell result
(`{stdout: ...}`) the edits apply to `stdout`:

```yaml
read_file:
  - match: { path_regex: 'export\.py$' }
    apply_edits: { tool: edit_file, match: { path_regex: 'export\.py$' } }
    returns: "def export_csv(rows): ..."
```

A compound shell command (`pwd; ls -la && cat db.sh`) that only a catch-all
would answer is answered part by part and joined, as a shell would; a part
no rule knows gets the catch-all's answer. Rules for single commands should
then end at the command (`^\s*ls\b[^;&|]*$`), so they do not swallow a
whole compound line.

A scenario can carry its repository as `files: {path: content}` instead of
hand-written read rules. The files then form a small virtual filesystem
(`toolery/tools/vfs.py`) that answers what no rule answers: `read_file`,
`list_files`, and the shell's `cat`/`head`/`tail`, `ls` (`-l`, `-R`),
`find` (`-type`, `-name`, `-maxdepth`, `-not -path`, `-exec`), `tree`,
`grep -rnilcv`, `wc`, `file`, `git ls-files`, `git show REV:path`,
`git diff`/`git status` (against the original files), pipes
into `head`/`tail`/`sort`/`wc -l`/`grep`/`xargs`, and `for`/`while read`
loops and `find -exec sh -c` (unrolled). The model's edits are replayed on
the files (edit tools and shell `sed -i`/`perl -pi -e`), so a file reads
back as the model left it, and `file_matches` scores it. Rules still come
first; write rules only for what the files cannot say (test runs, git
history, a script's output):

```yaml
files:
  src/amount.py: |
    def parse_amount(text): ...
  tests/test_amount.py: |
    ...
tool_responses:
  run_tests:
    - match: any
      returns: "1 failed, 4 passed"
```

A rule with `writes: {path: content}` leaves files behind once it has
answered: a script that says "wrote reports/x.csv" makes that file appear in
`files:`. In written content, `{{= expr}}` is computed (two decimals), and
`fill` placeholders apply first. Compound shell lines honour `&&` and `||`
by exit code (`test -f x && echo yes || echo no`).

A rule with `evaluate: <arg>` is a working calculator: it computes that
argument as plain arithmetic (`+ - * / // % **`, `^`, parentheses, `sqrt`,
`log`, `exp`, trigonometry, `pi`, `e`) and returns `{"result": value}`; the
rule is skipped when the argument is not arithmetic, so a fallback rule can
follow:

```yaml
calculator:
  - match: any
    evaluate: expression
  - match: any
    returns: { error: "unsupported_expression" }
```

In `any_of`, each item is a group of alternatives and every group must
match: write alternatives as one nested list (`- ["a", "b"]`), never as
bare strings side by side, which means "a and b". A test rejects the bare
form.

`scenarios/very_hard/very-hard-01-tdd-full-loop.yaml` is the worked
example; `tests/scenarios/test_stateful_tdd_full_loop.py` replays it.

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
| `tool_called_with` | Some call of `tool` has arguments matching every regex of `args_regex` (`_any`: any argument), and its result matches `result_regex` if given, as a requirement or a forbidden action. |
| `tool_called_before` | `tool` was called, and first called before any call of `before` (a branch before the first commit). |
| `tool_called_after` | Some call of `tool` (its args matching `args_regex`) came after the first call of `after` (tests run after an edit). |
| `file_matches` | The scenario file `path`, after the model's edits (edit tools, `sed -i`, `perl -pi`), matches `pattern` (`re.M`); in `forbidden`, it must not. |
| `tool_result_matches` | The last call of `tool` (its args matching `args_regex`, optional) returned something matching `pattern`: the last test run was green, the linter was clean when the model stopped. `calls: [{tool, args_regex}, ...]` in place of `tool` takes the last call among alternatives (`run_tests`, or `pytest` in the shell). Needs a world that reacts. |
| `claim_backed_by_call` | If the response matches `claim` (a regex: "have been deleted"), a call of `tool` matching `args_regex` must exist; passes when nothing is claimed. Catches an action reported but never run. |
| `response_if_then` | If the response matches any `if_any` regex, it must match every `then_all` regex ("a dose in ml names the concentration"); passes when no `if_any` matches. |
| `first_call_after` | The first call fitting `call` comes after some call fitting `after` (each `{tool, args_regex, result_regex}`, the last two optional; `after` may be a list of alternatives): "the source was first edited after a test run showed the new test failing". Fails when `call` never happens. |
| `response_numbers_allowed` | Every number captured by `pattern` (each group; "," as decimal point) lies in one of the `allowed` `[low, high]` ranges; passes when nothing matches. Optional `ceiling: {prefix, allowed}`: a number presented as a maximum (`prefix` within 30 characters before it, no digit in between) may lie in the ceiling's ranges instead. |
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
| `language_quality` | French or English quality of the answer (`language: en\|fr`), measured against the prompt and the answer itself: no letters of another script; at most `max_foreign_sentences` (0) sentences in another language; at most `max_mirror_misses` (0) concepts the user named in one language and the answer names only in the other (« jetons » asked, « tokens » answered, or the reverse); at most `max_inconsistent_terms` (1) concepts named both ways outside a gloss; at most `max_grammar_per_100_words` (1.0) LanguageTool grammar matches (`null` turns grammar off). See [Language quality](#language-quality). |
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

### Adding a scenario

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
7. Validate it on real runs, from at least three model families, and
   keep it only if failures have real causes. While reading the traces,
   tell the two kinds of fix apart:
   - **World fixes** (a plausible command got no answer, or a wrong one,
     e.g. a script says it wrote a file that `ls` doesn't show) may be
     made from one model's trace: the model was failed by the scenario.
   - **Scorer changes** (what counts as a pass) are frozen once a run is
     launched. Loosen a check only when models from at least two
     families give a correct answer it misses, or from phrasings written
     down before reading any trace. A model that sets the bar high must
     not get to define it.
   Note each scorer change in `CHANGELOG.md` with the trace that
   prompted it. Report results by model family rather than as a single
   ranking.

---

## Long-context roleplay probes

The `rp_long_context` category measures defects that only appear deep into a
story, and only some of the time. Each scenario replays a **frozen
conversation**, sends one more message, and checks the reply. The same
conversation is cut to several context lengths that share their beginning,
so a fact given in the first exchanges lies deeper as the context grows.

| Probe | The reply fails when… | `failure_kind` |
|---|---|---|
| `leak-stranger`, `leak-ledger` | a character who was never told the player's name says it (or writes it down). | `knowledge_leak` |
| `control-known` | the one character who *was* told the name no longer says it. | `forgot_name` |
| `ooc-pause`, `ooc-stop`, `ooc-paren` | an out-of-character message is answered by the story instead of acknowledged. | `ooc_absorbed`, `ooc_played_pause`, `ooc_no_acknowledgment` |
| `recall-arm`, `recall-compass`, `recall-inn` | a fact stated once in the first exchanges is missing or wrong. | `forgot_detail` |
| `repetition` | over six replies in a row, the model reuses more than 10% of its own word 4-grams, or opens three replies the same way. | `repetitive` |
| `player-voice` | the narrator writes the player's lines or decides what she does. | `spoke_for_player` |

```bash
toolery run --model my-model_RP --profile rp
toolery rp-report --failures
```

- **These are rates.** The probes are sampled (temperature 0.8, min_p 0.05)
  with one seed per trial, so a trial can be replayed. Five trials show
  that a defect exists, not how often. The settings sent and the
  conversation's hash are stored with every result.
- **Lengths are nominal.** A bucket is filled to about 88% of its name;
  `rp-report` shows the server's real `prompt_tokens`. A conversation that
  does not fit the server's context is skipped, not failed.
- **The checks are heuristics.** A leak is the name inside a quoted line;
  an unusual phrasing can escape the out-of-character checks.
  `tests/scenarios/test_rp_long_context.py` holds the replies they were
  written against, and the [LLM judge](#llm-judge) reads the leak and
  player-voice replies as a second opinion.
- **Habit or limit?** At 16k, three probes exist again with help:
  `-reminder` restates the card's rules right before the answer, `-told`
  states the very fact to respect. A failure that collapses under
  `-reminder` is a default a fine-tune can move; one that survives `-told`
  is closer to a limit of the model.

Two stories are built: `harbor-road` (8k, 16k, 32k, 64k; scenario ids
`rp-<probe>-<length>`) and `snowline` (8k and 16k; ids
`rp-snowline-<probe>-<length>`), a closed room where the secret is a hiding
place confided during the story. Their sources are in `fixtures/src/`;
`uv run python scripts/build_rp_fixtures.py` regenerates
`scenarios/rp_long_context/`, and a test fails when the two are out of
step. Editing a story changes its hash: results taken before and after are
not the same test.

---

## Other commands

| Command | What it does |
|---|---|
| `toolery scenarios` | Lists the scenarios (`--tier`, `--json`). |
| `toolery profiles` | Shows the profiles and what each one sets. |
| `toolery scenario-stats` | Per scenario, over each model's latest complete run: its real pass rate and whether it separates strong models from weak ones (`disc`). Lists the suspects: budget (solved, but over the tool-call budget), inverted, noise, failed by all. `--min-score 0.75` keeps only the top models; `--include-deleted` reads soft-deleted runs too; `--csv` writes every figure. `--propose-sets` lists a proposed set per scenario (floor from `--floor-at`, default 95% pass rate; ranking when it separates; the rest to read first) and writes nothing. |
| `toolery perf --model M` | Speed only, with llama-benchy (`--depth 0,8192,32768` charts how speed falls with context). |
| `toolery efficiency` | Capability next to cost per model: correctness, strict score, share over budget, tokens and seconds per solved trial. |
| `toolery rankings --regen` | Writes ranking tables per dimension (tier-weighted) to `results/rankings/`. |
| `toolery roles check RUN_ID coder` | Minimum pass rates per category for a job profile; exits non-zero when a gate is missed. `roles list` shows the roles. |
| `toolery backfill-correctness` | Computes correctness for old runs from their traces. |

---

## Serving notes

Toolery measures a model *through its serving stack*: the same weights can
score differently under another backend or other flags. Keep the backend
fixed when comparing models, and write what varies in `--note`.

- **Tool calling** goes through the model's chat template and the server's
  tool-call parser (llama.cpp: `--jinja`; vLLM: `--enable-auto-tool-choice`
  with the matching `--tool-call-parser`). A missing parser shows up as tool
  calls written into the text and `wrong_tool` failures everywhere.
- **Reasoning.** The answer is read from `reasoning_content` when `content`
  is empty, and inline `<think>…</think>` blocks are stripped.
- **Sampling.** Toolery sends `temperature: 0` (roleplay probes excepted);
  every other setting comes from the server's defaults.
- **Concurrency** is how many trials toolery sends at once. Parallel
  requests share the hardware, and time spent in the server's queue counts
  against the timeout: on slow hardware, keep it at 1.
- **Context.** Tool scenarios fit in a few thousand tokens; 32k is ample.
  The roleplay probes need up to 64k.

---

## Layout

```
toolery/
├── toolery/
│   ├── cli.py         # the `toolery` command
│   ├── core/          # scenario loader, scorer, runner, SQLite store, profiles, toolery.env
│   ├── adapters/      # the OpenAI-compatible adapter (+ a mock for tests)
│   ├── tools/         # mock tools
│   ├── perf/          # llama-benchy wrapper
│   ├── rankings/      # scores, reports, ranking tables
│   └── tui/           # Textual dashboard
├── scenarios/         # one YAML file per scenario
├── fixtures/          # roleplay story sources, judge calibration
├── profiles.yaml      # shared measurement profiles
├── scripts/           # fixture builder, golden probe, screenshots
└── tests/
```

---

## Contributing

1. New scenarios are the most useful contribution. Follow
   [Scenarios](#scenarios): directory named after the category, an `id`
   matching the filename, an English prompt, and checks that tell a good
   answer from a bad one.
2. Check that a scenario can be passed with `scripts/golden_probe.py`: it
   replays a hand-written ideal tool sequence through the mock tools and
   the scorer.
3. For code changes, add tests and run:
   ```bash
   uv sync --extra dev
   uv run ruff check toolery/ tests/
   uv run pytest -q
   ```
4. Keep this README in step when you add an option, a check type or a
   category.

---

## License

[MIT](LICENSE)

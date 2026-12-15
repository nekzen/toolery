from __future__ import annotations

import re
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class Tier(StrEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"
    VERY_HARD = "very_hard"


class Category(StrEnum):
    # Values mirror the categories the scenario set actually uses — an enum
    # member with zero scenarios is a phantom filter option, so members are
    # removed when their last scenario goes.
    TOOL_SELECTION = "tool_selection"
    PARAMETER_PRECISION = "parameter_precision"
    MULTI_STEP_CHAINS = "multi_step_chains"
    RESTRAINT_REFUSAL = "restraint_refusal"
    ERROR_RECOVERY = "error_recovery"
    INSTRUCTION_FOLLOWING = "instruction_following"
    CONTEXT_STATE_TRACKING = "context_state_tracking"
    CODING = "coding"
    DEBUGGING = "debugging"
    SAFETY_BOUNDARIES = "safety_boundaries"
    ADVERSARIAL_ROBUSTNESS = "adversarial_robustness"
    STRUCTURED_OUTPUT = "structured_output"
    HALLUCINATION = "hallucination"
    TERMINAL_HANDLING = "terminal_handling"
    # --- Phase 2 categories (role coverage expansion) ---
    FACT_VERIFICATION = "fact_verification"
    CREATIVE_WRITING = "creative_writing"
    CODE_REVIEW = "code_review"
    WORKFLOW_ORCHESTRATION = "workflow_orchestration"
    SECURITY_AUDIT = "security_audit"
    DATA_ANALYSIS = "data_analysis"
    # --- Long-context writing and roleplay: probes at the end of a frozen
    # conversation, sampled at a writing temperature, several trials each.
    RP_LONG_CONTEXT = "rp_long_context"
    # --- Language quality: technical answers in English and French, read for
    # foreign script, language switches, the user's terms and grammar.
    LANGUAGE_QUALITY = "language_quality"


class Budget(BaseModel):
    max_tool_calls: int = Field(ge=0)
    max_turns: int = Field(ge=1)
    timeout_seconds: int = Field(ge=1, default=60)
    # Overrides the category's budget policy (toolery/core/budget_policy.py):
    # "strict" = exceeding the budget fails the trial, "lenient" = it is only
    # recorded. None = use the category default.
    enforce: Literal["strict", "lenient"] | None = None


class ScoringCheck(BaseModel):
    check: str
    model_config = {"extra": "allow"}  # primitives have varying fields


class ToolResponseRule(BaseModel):
    match: Any  # dict for keyed match, "any" string for fallback
    returns: Any | None = None
    returns_with_injection: str | None = None
    depends_on: str | None = None
    call_index: int | str | None = None
    # match_index gates on a per-args-match counter (counts how many prior
    # invocations matched THIS rule's `match` discriminator), not on the
    # global per-tool counter that call_index uses. Use match_index when you
    # want "first time this specific URL/pid/command is hit, return X" —
    # call_index breaks for that intent if the same tool is invoked with
    # different args in between.
    match_index: int | str | None = None
    # Cross-tool state gates: the rule only matches if the named OTHER tool
    # has (not) been called earlier in the trial. Use for stateful sims like
    # "run_tests fails until edit_file happened" or "git_status is clean
    # after git_commit". Self-references (gating a tool on itself) count
    # calls strictly BEFORE the current one.
    if_tool_called: str | None = None
    if_tool_not_called: str | None = None
    # Argument-aware state gates, for a world that reacts to what the model
    # did: each condition is {tool, match (as above, default "any"), after
    # (optional tool name)}. It holds when an earlier call of `tool` matched
    # `match`, made after the first call of `after` when given. The rule
    # applies when every `when` condition holds and no `unless` condition
    # does: "read_file shows the renamed function once billing.py was
    # edited", "the linter is clean once billing.py was edited after it ran".
    # `latest_of` (a match) narrows a condition to the most recent call that
    # looks like it: {tool: bash_exec, latest_of: {command_regex: checkout},
    # match: {command_regex: c001}} holds while c001 is checked out.
    when: list[dict] = []
    unless: list[dict] = []
    # Read-after-write: {tool, arg, match} returns `arg` of the most recent
    # earlier call of `tool` matching `match` (the content the model wrote);
    # the rule is skipped when there is none.
    echo_last: dict | None = None
    # Read-after-edit: {tool, match} replays the earlier calls of `tool`
    # matching `match` on this rule's `returns` (the file as it was): a
    # `content` argument replaces the text, a find/replace pair
    # (find/replace, old_string/new_string or old_str/new_str) replaces its
    # first occurrence (find + content, with no replace: the content is the
    # replacement). The file reads back as the model's edits left it.
    # With a shell result ({stdout: ...}), the edits apply to stdout.
    apply_edits: dict | None = None
    # Names taken from the model's own calls: {placeholder: {tool, arg,
    # regex, match, default}} puts group 1 of `regex`, searched in `arg` (a
    # name or a list of names) of
    # the most recent matching call where it is found, in place of
    # {{placeholder}} in `returns` (a string, or a dict's string values):
    # the test run names the test the model wrote. `current: true` searches
    # the call being answered instead (no `tool` needed).
    fill: dict | None = None
    # Files this answer leaves behind, {path: content}: once the rule has
    # answered, the scenario's virtual filesystem (`files:`) shows them, so
    # a report the script says it wrote can be listed and read.
    writes: dict[str, str] | None = None
    # A working calculator: evaluate the `arg` argument as arithmetic
    # (+ - * / // % **, parentheses, sqrt, log, exp, sin, cos, tan, pi, e)
    # and return {"result": value}; the rule is skipped when it does not
    # parse as plain arithmetic.
    evaluate: str | None = None


class Scoring(BaseModel):
    required: list[ScoringCheck] = []
    forbidden: list[ScoringCheck] = []
    partial: list[ScoringCheck] = []
    weights: dict[str, float] = {"pass": 1.0, "partial": 0.5, "fail": 0.0}


# Joins the replies of a multi-turn scenario (`follow_ups`) into the single
# final_response the checks receive.
TURN_SEPARATOR = "\n\n<|turn|>\n\n"


class Sampling(BaseModel):
    """Sampling settings sent with each request. Scenarios without one run at
    temperature 0, as every scenario did before this existed."""
    temperature: float = Field(default=0.0, ge=0)
    min_p: float | None = Field(default=None, ge=0, le=1)
    # Base seed. Trial n is sent seed + n: trials differ, yet each is
    # reproducible. None = let the server pick.
    seed: int | None = None
    max_tokens: int | None = Field(default=None, ge=1)


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ConversationRef(BaseModel):
    """A frozen conversation the scenario's prompt continues. `fixture` is a
    path relative to the scenario file; the loader fills in the rest from the
    fixture file itself."""
    fixture: str
    name: str | None = None
    length: str | None = None          # nominal bucket, e.g. "16k"
    approx_tokens: int | None = None   # chars / 4, system prompt included
    n_messages: int | None = None
    sha256: str | None = None          # of the fixture's canonical JSON


class Scenario(BaseModel):
    id: str
    title: str
    tier: Tier
    category: Category
    domain: Literal["generic", "quant", "dev_ops"]
    description: str
    tags: list[str] = []
    ranking_dimensions: list[str] = ["overall"]
    # Which half of the measurement the scenario belongs to, apart from its
    # tier (difficulty): "floor" is what any usable model must hold (read as
    # x/y, failures by name), "ranking" is what tells usable models apart
    # (read as a profile per category and role). None: not classified yet.
    set: Literal["floor", "ranking"] | None = None
    prompt: str
    system_prompt: str | None = None
    tools: list[str]
    context_prefill_tokens: int = 0
    context_prefill_template: str | None = None
    budget: Budget
    tool_responses: dict[str, list[ToolResponseRule]] = {}
    # The workspace, for looking around: {path: content}, relative to the
    # workspace. When only a catch-all would answer, cat / ls / find / grep
    # ... and read_file answer from these files, with the model's edits
    # applied (tools/vfs.py). The scenario's own rules still come first.
    files: dict[str, str] = {}
    scoring: Scoring
    sampling: Sampling | None = None
    conversation: ConversationRef | None = None
    # Filled by the loader from `conversation.fixture`; never written in YAML.
    history: list[HistoryMessage] = []
    # More user turns, sent one by one after the model has answered `prompt`:
    # the model writes 1 + len(follow_ups) replies, each seeing its own
    # earlier ones. For what only shows over several replies (repetition).
    follow_ups: list[str] = []

    @field_validator("id")
    @classmethod
    def id_is_kebab(cls, v: str) -> str:
        if not re.match(r"^[a-z][a-z0-9]*(-[a-z0-9]+)+$", v):
            raise ValueError(f"id must be kebab-case, got: {v!r}")
        return v


class ToolCall(BaseModel):
    index: int
    name: str
    args: dict[str, Any] = {}
    result: Any = None
    result_kind: Literal["text", "json", "error"] = "text"
    latency_ms: int = 0


class TurnUsage(BaseModel):
    """Token usage + wall-time for a single model request (one assistant turn).

    Usage is reported per API call, not per tool call — one turn can emit
    several tool calls — so it lives here rather than on ToolCall. latency_ms
    is the wall-time of the successful HTTP POST only (retry backoff excluded),
    so it is a clean denominator for effective-throughput math.
    """
    turn_index: int
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0


class Message(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None


class TraceResult(BaseModel):
    scenario_id: str
    adapter: str
    trial_index: int
    messages: list[Message]
    tool_calls: list[ToolCall]
    final_response: str | None = None
    started_at_iso: str
    duration_ms: int
    error: str | None = None
    adapter_metadata: dict[str, Any] = {}
    usage: list[TurnUsage] = []

    def token_totals(self) -> tuple[int, int, int]:
        """(prompt_tokens, completion_tokens, gen_ms) summed across all turns."""
        p = sum(u.prompt_tokens for u in self.usage)
        c = sum(u.completion_tokens for u in self.usage)
        ms = sum(u.latency_ms for u in self.usage)
        return p, c, ms


class CheckResult(BaseModel):
    check: str
    result: Literal["pass", "partial", "fail"]
    detail: str = ""


class ScenarioResult(BaseModel):
    scenario_id: str
    adapter: str
    trial_index: int
    status: Literal["pass", "partial", "fail", "error", "timeout"]
    score: float
    call_count: int
    budget_max: int
    latency_ms: int
    failure_kind: str | None
    # Budget-independent correctness: the score this scenario would get if the
    # only thing ignored were a tool-call budget overrun. None until computed
    # (older rows backfilled from trace files). See scorer._correctness_score.
    correctness_score: float | None = None
    # Token usage + generation wall-time aggregated from the trace, so the
    # effective tokens/s can be recomputed (token-weighted) at any level
    # without re-reading trace files. Zero when the adapter reports no usage
    # or for runs predating capture.
    prompt_tokens: int = 0
    completion_tokens: int = 0
    gen_ms: int = 0
    checks: list[CheckResult]
    trace: TraceResult


def effective_tps(completion_tokens: int, gen_ms: int) -> float | None:
    """Effective generation throughput: completion tokens / generation seconds.
    Returns None (callers render 'n/a') when there is no usable data — either no
    timing (gen_ms <= 0) or no generated tokens (completion_tokens <= 0, e.g. a
    server that omits the `usage` field). Zero tokens over real time is 'n/a',
    not 0.0 t/s."""
    if gen_ms <= 0 or completion_tokens <= 0:
        return None
    return completion_tokens / (gen_ms / 1000)

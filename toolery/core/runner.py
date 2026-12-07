from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from toolery.adapters.base import Adapter
from toolery.core.budget_policy import LENIENT_CAP, budget_policy
from toolery.core.models import Budget, CheckResult, Scenario, ScenarioResult, TraceResult
from toolery.core.scorer import evaluate

ResultCallback = Callable[[ScenarioResult], Awaitable[None] | None]
StartCallback = Callable[[str, str, int, str], Awaitable[None] | None]
EndCallback = Callable[[str, str, int], Awaitable[None] | None]

_log = logging.getLogger(__name__)

# Sentinel returned by a unit that was gated off by should_stop() before it
# started. Distinct from None (a valid-ish callback return) so the gather loop
# can tell "skipped, never ran" apart from a real ScenarioResult.
_SKIP = object()

# Substrings that identify a TRANSIENT adapter failure — rate limiting,
# timeouts, connection resets, and 5xx server errors. These are infra hiccups,
# not genuine model failures (bad tool call, wrong answer, malformed output),
# and are safe to retry without inflating a model's apparent capability.
# Deliberately conservative: anything not matched here is treated as a real
# failure and is never retried.
_TRANSIENT_ERROR_MARKERS = (
    "429", "rate limit", "too many requests",
    "timeout", "timed out",
    "connection reset", "connection refused", "connection aborted",
    "connection error", "broken pipe",
    "server error", "bad gateway", "service unavailable", "gateway timeout",
    "500", "502", "503", "504",
)


def is_transient_error(error: str) -> bool:
    """True if `error` looks like a transient adapter failure worth retrying.

    NEVER matches genuine model failures — e.g. "unknown tool", schema
    validation failures, or any error string that doesn't mention rate
    limiting / timeouts / connection issues / 5xx."""
    e = error.lower()
    if "malformed tool call" in e:      # the model's broken call: a retry repeats it
        return False
    return any(marker in e for marker in _TRANSIENT_ERROR_MARKERS)


async def _maybe_call(cb, *args) -> None:
    if cb is None:
        return
    try:
        out = cb(*args)
        if asyncio.iscoroutine(out):
            await out
    except Exception:
        _log.exception("callback %s failed", getattr(cb, "__name__", cb))


def _with_budget_slack(scenario: Scenario, slack: float) -> Scenario:
    """The scenario as the adapter sees it under budget slack: tool-call and
    turn limits scaled by ``slack`` (rounded up). Zero-budget scenarios stay
    at zero — calling a tool there is itself the failure being measured."""
    b = scenario.budget
    return scenario.model_copy(update={"budget": b.model_copy(update={
        "max_tool_calls": math.ceil(b.max_tool_calls * slack),
        "max_turns": math.ceil(b.max_turns * slack),
    })})


def strict_view(trace: TraceResult, budget: Budget) -> TraceResult:
    """The trace a normal (slack-free) run would have produced from the same
    trajectory. Mirrors the raw adapter's cutoff exactly: requests are turn
    indices 0..max_turns, and the run stops right after the
    (max_tool_calls + 1)-th call, even mid-turn. Tool calls on the last
    allowed turn also end the run without a final answer.

    A cut trace keeps only the calls made before the cutoff and has no final
    answer and no error — everything after the cutoff, an error included,
    never happened in the strict run. An uncut trace is returned as is.
    """
    kept = []
    cut = False
    for call in trace.tool_calls:
        if call.index > budget.max_turns:
            cut = True
            break
        kept.append(call)
        if len(kept) > budget.max_tool_calls:
            cut = True
            break
    if not cut and any(call.index == budget.max_turns for call in kept):
        cut = True
    if not cut:
        return trace
    return trace.model_copy(update={"tool_calls": kept, "final_response": None, "error": None})


def _evaluate_with_slack(scenario: Scenario, trace: TraceResult, slack: float) -> ScenarioResult:
    """Strict status/score from the strict view (identical to a normal run);
    correctness_score from the full, uncut trace — "it failed, but here is
    what it would have done without the restriction". The stored trace is the
    full one, annotated so the TUI and reports can tell the two apart."""
    strict_trace = strict_view(trace, scenario.budget)
    strict = evaluate(scenario, strict_trace)
    full = evaluate(scenario, trace)
    annotated = trace.model_copy(update={"adapter_metadata": {
        **trace.adapter_metadata,
        # cut=True: a normal run would have been stopped by the budget here,
        # so correctness_score reflects work the strict score never saw.
        "budget_slack": {"factor": slack, "cut": strict_trace is not trace},
    }})
    return strict.model_copy(update={
        "correctness_score": full.correctness_score,
        "trace": annotated,
    })


def _lenient_signal(scenario: Scenario, trace: TraceResult, cap: Budget) -> dict:
    """How far a lenient trial went past its budget, within the cap."""
    calls = strict_view(trace, cap).tool_calls
    last_turn = max((c.index for c in calls), default=-1)
    return {
        "policy": "lenient",
        "calls": len(calls),
        "budget_calls": scenario.budget.max_tool_calls,
        "cap_calls": cap.max_tool_calls,
        "over_budget": (len(calls) > scenario.budget.max_tool_calls
                        or last_turn >= scenario.budget.max_turns),
    }


def score_trace(scenario: Scenario, trace: TraceResult, run_factor: float = 1.0) -> ScenarioResult:
    """Score a trial — the single scoring path for the runner and `rescore`.

    run_factor: the multiple of the scenario budget the adapter actually ran
    with (1.0 = the scenario budget; > 1 under --budget-slack or a lenient
    policy). Strict scenarios score on strict_view at the scenario budget,
    exactly as a normal run. Lenient scenarios (core/budget_policy.py) score
    against LENIENT_CAP x the budget: going over the budget only records an
    efficiency signal, going over the cap still fails as budget_violated.
    correctness_score always comes from the full trace.
    """
    lenient = budget_policy(scenario) == "lenient"
    if lenient and run_factor < LENIENT_CAP:
        ran = _with_budget_slack(scenario, run_factor)
        if strict_view(trace, ran.budget) is not trace:
            # Stopped by the adapter before the cap (a run made when this
            # scenario was strict): what the model would have done next is
            # unknown, so the trial stays failed on its budget.
            return evaluate(ran, trace).model_copy(update={"budget_max": scenario.budget.max_tool_calls})
    if lenient:
        cap_scenario = _with_budget_slack(scenario, LENIENT_CAP)
        if run_factor > 1.0:
            result = _evaluate_with_slack(cap_scenario, trace, run_factor)
        else:
            result = evaluate(cap_scenario, trace)
        signal = _lenient_signal(scenario, trace, cap_scenario.budget)
        checks = list(result.checks)
        if signal["over_budget"] and result.failure_kind != "budget_violated":
            checks.append(CheckResult(
                check="budget_respected", result="fail",
                detail=(f"lenient budget: {signal['calls']} calls for a budget of "
                        f"{signal['budget_calls']} (allowed up to {signal['cap_calls']}) "
                        "— recorded, does not fail the trial"),
            ))
        trace_out = result.trace.model_copy(update={"adapter_metadata": {
            **result.trace.adapter_metadata, "budget_policy": signal}})
        return result.model_copy(update={
            "checks": checks, "trace": trace_out,
            "budget_max": scenario.budget.max_tool_calls,
        })
    if run_factor > 1.0:
        return _evaluate_with_slack(scenario, trace, run_factor)
    return evaluate(scenario, trace)


@dataclass
class Runner:
    adapters: dict[str, Adapter]
    trials: int = 1
    model: str = "model"
    concurrency: int = 4
    skip: set[tuple[str, str, int]] | None = None
    on_start: StartCallback | None = None
    on_end: EndCallback | None = None
    # Multiplier on each scenario's timeout_seconds. The per-scenario budgets
    # were tuned for fast local serving at low concurrency; the MiMo-V2.5 audit
    # (2026-06-12) showed reasoning models killed mid-first-answer at scale 1.0
    # (37 trials, zero messages in trace, passes of the same scenarios landing
    # at 96-100% of the limit). Default is 2.0 since then; bump higher for
    # slow reasoning endpoints (e.g. 4.0).
    timeout_scale: float = 2.0
    # Retry policy for transient adapter failures (429 / timeout / connection
    # reset / 5xx). Genuine model failures (bad tool call, wrong answer, a
    # clean non-transient error) are NEVER retried — retrying those would
    # silently inflate a model's apparent reliability. max_retries=0 disables
    # retry entirely (single attempt, current behavior).
    max_retries: int = 0
    retry_backoff_base: float = 1.0
    retry_backoff_max: float = 30.0
    # Budget slack (> 1.0): adapters that never show the budget to the model
    # (see `supports_budget_slack`) keep going past the scenario's
    # tool-call/turn limits up to limit × slack. The strict score is computed
    # on strict_view(), so it is identical to a slack-free run; the
    # budget-independent correctness_score sees the finished run. 1.0 = off.
    budget_slack: float = 1.0

    async def _run_one(self, scenario: Scenario, adapter_name: str, adapter: Adapter,
                       trial_index: int) -> ScenarioResult:
        started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        await _maybe_call(self.on_start, scenario.id, adapter_name, trial_index, started_at)
        eff_timeout = int(scenario.budget.timeout_seconds * self.timeout_scale)
        # How far past the scenario budget the adapter may run: lenient
        # scenarios need room up to the cap, --budget-slack gives room to see
        # what the model would have done. Only adapters that never show the
        # budget to the model can be extended without changing its behavior.
        run_factor = 1.0
        if getattr(adapter, "supports_budget_slack", False):
            run_factor = self.budget_slack
            if budget_policy(scenario) == "lenient":
                run_factor = max(run_factor, LENIENT_CAP)
        run_scenario = _with_budget_slack(scenario, run_factor) if run_factor > 1.0 else scenario
        if scenario.sampling and scenario.sampling.seed is not None:
            # One seed per trial: trials differ, each stays reproducible.
            run_scenario = run_scenario.model_copy(update={"sampling": scenario.sampling.model_copy(
                update={"seed": scenario.sampling.seed + trial_index})})
        try:
            attempt = 0
            while True:
                try:
                    trace = await asyncio.wait_for(
                        adapter.run_scenario(run_scenario, self.model, eff_timeout),
                        timeout=eff_timeout + 5,
                    )
                except TimeoutError:
                    from toolery.core.models import TraceResult
                    trace = TraceResult(
                        scenario_id=scenario.id, adapter=adapter_name, trial_index=trial_index,
                        messages=[], tool_calls=[], final_response=None,
                        started_at_iso=started_at,
                        duration_ms=eff_timeout * 1000,
                        error="timeout",
                    )
                if attempt < self.max_retries and trace.error and is_transient_error(trace.error):
                    delay = min(self.retry_backoff_base * (2 ** attempt), self.retry_backoff_max)
                    await asyncio.sleep(delay)
                    attempt += 1
                    continue
                break
            trace = trace.model_copy(update={"adapter": adapter_name, "trial_index": trial_index})
            return score_trace(scenario, trace, run_factor)
        finally:
            await _maybe_call(self.on_end, scenario.id, adapter_name, trial_index)

    async def run(self, scenarios: Iterable[Scenario],
                  on_result: ResultCallback | None = None,
                  should_stop: Callable[[], bool] | None = None,
                  ) -> list[ScenarioResult]:
        """Execute all (scenario × adapter × trial) units concurrently.

        If on_result is provided, it is invoked for each ScenarioResult as soon as
        the unit completes (in completion order, not submission order). The
        callback may be sync or async. Exceptions in the callback are swallowed
        so a single bad observer cannot abort the whole run.

        If should_stop is provided, it is consulted after a unit acquires its
        concurrency slot but before it starts running. Once it returns True, no
        further units begin — yet units already in flight finish normally and
        record their results. This is the graceful-pause path: it drains rather
        than cancels, so a paused run can resume from the next not-yet-run unit.
        """
        sem = asyncio.Semaphore(self.concurrency)

        async def bounded(coro):
            async with sem:
                if should_stop is not None and should_stop():
                    # Stop scheduling new work: discard the not-yet-started
                    # coroutine (so on_start never fires / no in_flight row)
                    # and signal skip. In-flight units past this gate keep
                    # running to completion.
                    coro.close()
                    return _SKIP
                return await coro

        skip = self.skip or set()
        tasks: list[asyncio.Task[ScenarioResult]] = []
        for s in scenarios:
            for adapter_name, adapter in self.adapters.items():
                for t in range(self.trials):
                    if (s.id, adapter_name, t) in skip:
                        continue
                    tasks.append(asyncio.create_task(
                        bounded(self._run_one(s, adapter_name, adapter, t))))

        results: list[ScenarioResult] = []
        for fut in asyncio.as_completed(tasks):
            r = await fut
            if r is _SKIP:
                continue
            results.append(r)
            await _maybe_call(on_result, r)
        return results

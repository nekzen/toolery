"""Which scenarios tell models apart, measured on the runs already made.

For each scenario of a profile, over each model's latest complete run:

- p: its pass rate, the mean of the models' pass rates on it;
- c: its correctness, the same without the tool-call budget (the work the
  model would have done uncut). c well above p: the budget, not the task,
  is what fails the models;
- disc (discrimination): the correlation, across models, between passing
  this scenario and the model's score on the *other* scenarios. Near +1: the
  stronger models pass it and the weaker fail it. Near 0: it says nothing
  about strength. Negative: the weaker models pass it more than the strong
  ones, usually a scorer defect or an ambiguous task.

A scenario every model passes, or every model fails, has no disc: it cannot
change any ranking. `min_score` keeps only the models at or above a score, to
see which scenarios still separate the models at the top.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from toolery.core.store import Store
from toolery.rankings.latest import RunScore, run_score


@dataclass
class ScenarioStat:
    scenario_id: str
    category: str
    tier: str
    models: int                    # models that ran it
    p: float                       # mean pass rate over those models
    c: float | None                # mean correctness (budget-free), when recorded
    disc: float | None             # None when every model scored the same
    failures: Counter = field(default_factory=Counter)   # failure kind -> models

    @property
    def verdict(self) -> str:
        if self.p == 1.0:
            return "all pass"
        if self.c is not None and self.c - self.p >= 0.3:
            return "budget"
        if self.p == 0.0:
            return "all fail"
        if self.disc is None:
            return "flat"
        if self.disc < -0.2:
            return "inverted"
        if self.disc < 0.1:
            return "noise"
        return "separates"


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / math.sqrt(sxx * syy)


def complete_runs(store: Store, categories: set[str] | None, expected: int,
                  min_coverage: float = 0.9, include_deleted: bool = False) -> list[RunScore]:
    """Each model's most recent finished run that ran at least `min_coverage`
    of the `expected` scenarios: a partial rerun (only the timeouts, say)
    would skew every scenario it skips. `include_deleted` also reads
    soft-deleted runs: off the rankings, still data about the scenarios."""
    runs = sorted((r for r in store.fetch_all_runs(include_deleted=include_deleted)
                   if r.get("status") == "done"),
                  key=lambda r: r["started_at"] or "", reverse=True)
    out: dict[str, RunScore] = {}
    for run in runs:
        if run["model"] in out:
            continue
        s = run_score(store, run, categories)
        if s is not None and s.scenarios >= min_coverage * expected:
            out[run["model"]] = s
    return sorted(out.values(), key=lambda s: -(s.score or 0))


def scenario_stats(runs: list[RunScore], meta: dict[str, tuple[str, str]]) -> list[ScenarioStat]:
    """One ScenarioStat per scenario in `meta` (id -> (category, tier)) that
    at least one run holds."""
    out = []
    for sid, (cat, tier) in meta.items():
        xs, rest, cs = [], [], []
        failures: Counter = Counter()
        for r in runs:
            if sid not in r.by_scenario:
                continue
            passed, trials, failure = r.by_scenario[sid]
            if r.trials == trials:
                continue
            xs.append(passed / trials)
            rest.append((r.passed - passed) / (r.trials - trials))
            if failure:
                failures[failure] += 1
            if sid in r.correct_by_scenario:
                cs.append(r.correct_by_scenario[sid])
        if not xs:
            continue
        out.append(ScenarioStat(scenario_id=sid, category=cat, tier=tier, models=len(xs),
                                p=sum(xs) / len(xs), c=sum(cs) / len(cs) if cs else None,
                                disc=_pearson(xs, rest), failures=failures))
    return out


def summarise(stats: list[ScenarioStat], key: str) -> list[tuple[str, int, float, int, int, float | None]]:
    """Per tier or category: (name, scenarios, mean p, all pass, all fail,
    mean disc of those with one)."""
    groups: dict[str, list[ScenarioStat]] = defaultdict(list)
    for s in stats:
        groups[getattr(s, key)].append(s)
    rows = []
    for name, xs in groups.items():
        discs = [s.disc for s in xs if s.disc is not None]
        rows.append((name, len(xs), sum(s.p for s in xs) / len(xs),
                     sum(s.p == 1.0 for s in xs), sum(s.p == 0.0 for s in xs),
                     sum(discs) / len(discs) if discs else None))
    return rows


def propose_set(s: ScenarioStat, floor_at: float = 0.95) -> tuple[str | None, str]:
    """A proposal only, for a person to accept or not: ("floor" | "ranking" |
    None, why). Floor: every model, or nearly, holds it. Ranking: it
    separates the stronger models from the weaker. None: read the scenario
    before classifying it (a budget or scorer suspicion, nobody passes, or it
    says little about strength)."""
    if s.p >= floor_at:
        return "floor", f"pass rate {s.p:.0%}"
    v = s.verdict
    if v == "separates":
        return "ranking", f"disc {s.disc:+.2f}, pass rate {s.p:.0%}"
    if v == "budget":
        return None, f"the budget fails it, not the task (c {s.c:.0%} vs p {s.p:.0%})"
    if v == "inverted":
        return None, f"weaker models pass it more (disc {s.disc:+.2f}): scorer or task suspect"
    if v == "all fail":
        return None, "no model passes it: check it, or keep it for stronger models"
    if v == "flat":
        return None, f"every model scores the same ({s.p:.0%}): it separates nobody here"
    return None, f"says little about strength (disc {s.disc:+.2f}, pass rate {s.p:.0%})"


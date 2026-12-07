"""What the TUI shows: a run's score on a profile's categories, plain.

- score: trials passed / trials run, no weight per category or tier;
- margin: a 95% half-width computed over scenarios, not trials. At
  temperature 0 a scenario's trials are nearly always identical, so the
  sample is the scenarios; a margin over trials would claim a precision the
  run does not have;
- correctness: the budget-independent score, beside the strict one;
- judge (roleplay probes): the share of judged trials the LLM judge passed,
  apart from the score, which stays deterministic;
- speed: llama-benchy's figures, when the run measured them.

`latest_by_model` gives each model's most recent run on a profile: a run
counts for a profile when it holds results in at least one of its
categories, and is scored on those categories only.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass, field

from toolery.core.store import Store


@dataclass
class RunScore:
    run_id: str
    model: str
    started_at: str
    note: str = ""
    profile: str | None = None
    trials: int = 0
    passed: int = 0
    scenarios: int = 0
    margin: float | None = None          # 95% half-width, over scenarios
    correctness: float | None = None
    judge: float | None = None           # share of judged trials the judge passed
    judged: int = 0
    pp_tps: float | None = None
    tg_tps: float | None = None
    by_category: dict[str, tuple[int, int]] = field(default_factory=dict)   # cat -> (passed, trials)
    by_scenario: dict[str, tuple[int, int, str | None]] = field(default_factory=dict)  # id -> (passed, trials, failure)
    correct_by_scenario: dict[str, float] = field(default_factory=dict)  # id -> mean correctness, when recorded

    @property
    def score(self) -> float | None:
        return self.passed / self.trials if self.trials else None


def _margin(per_scenario: list[float]) -> float | None:
    """1.96 standard errors of the mean of the scenarios' pass rates."""
    n = len(per_scenario)
    if n < 2:
        return None
    mean = sum(per_scenario) / n
    var = sum((x - mean) ** 2 for x in per_scenario) / (n - 1)
    return 1.96 * math.sqrt(var / n)


def run_score(store: Store, run: dict, categories: set[str] | None = None) -> RunScore | None:
    """The run's score on `categories` (all of them when None); None when the
    run has no result there."""
    rows = [r for r in store.fetch_results_for_run(run["run_id"])
            if categories is None or r["category"] in categories]
    if not rows:
        return None
    cfg = {}
    try:
        cfg = json.loads(run.get("config_json") or "{}")
    except (TypeError, ValueError):
        pass
    s = RunScore(run_id=run["run_id"], model=run["model"], started_at=run["started_at"] or "",
                 note=cfg.get("note") or "", profile=cfg.get("profile"))
    cat: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    scen: dict[str, list] = defaultdict(lambda: [0, 0, None])
    scen_corr: dict[str, list[float]] = defaultdict(list)
    corr_sum, corr_n, judged_ok = 0.0, 0, 0
    for r in rows:
        ok = r["status"] == "pass"
        s.trials += 1
        s.passed += ok
        cat[r["category"]][0] += ok
        cat[r["category"]][1] += 1
        sc = scen[r["scenario_id"]]
        sc[0] += ok
        sc[1] += 1
        if not ok and sc[2] is None:
            sc[2] = r["failure_kind"] or r["status"]
        if r.get("correctness_score") is not None:
            corr_sum += r["correctness_score"]
            corr_n += 1
            scen_corr[r["scenario_id"]].append(r["correctness_score"])
        try:
            verdict = (json.loads(r.get("meta_json") or "{}").get("judge") or {})
        except (TypeError, ValueError):
            verdict = {}
        if verdict.get("valid"):
            s.judged += 1
            judged_ok += verdict.get("verdict") == "ok"
    s.scenarios = len(scen)
    s.margin = _margin([p / t for p, t, _ in scen.values()])
    s.correctness = corr_sum / corr_n if corr_n else None
    s.judge = judged_ok / s.judged if s.judged else None
    s.by_category = {k: (v[0], v[1]) for k, v in cat.items()}
    s.by_scenario = {k: (v[0], v[1], v[2]) for k, v in scen.items()}
    s.correct_by_scenario = {k: sum(v) / len(v) for k, v in scen_corr.items()}
    perf = store.fetch_perf_for_run(run["run_id"])
    if perf:
        s.pp_tps = max((p.get("pp_tps") or 0) for p in perf) or None
        s.tg_tps = max((p.get("tg_tps") or 0) for p in perf) or None
    return s


def latest_by_model(store: Store, categories: set[str] | None = None) -> list[RunScore]:
    """Each model's most recent finished run that holds results in the
    profile's categories, scored on them; best score first."""
    runs = sorted((r for r in store.fetch_all_runs() if r.get("status") == "done"),
                  key=lambda r: r["started_at"] or "", reverse=True)
    out: dict[str, RunScore] = {}
    for run in runs:
        if run["model"] in out:
            continue
        s = run_score(store, run, categories)
        if s is not None:
            out[run["model"]] = s
    return sorted(out.values(), key=lambda s: (s.score is None, -(s.score or 0)))


def flips(a: RunScore, b: RunScore) -> list[tuple[str, tuple, tuple]]:
    """Scenarios whose pass rate differs between two runs (both ran them):
    (scenario, (passed, trials, failure) in a, same in b), biggest change first."""
    common = set(a.by_scenario) & set(b.by_scenario)
    rows = []
    for sid in common:
        pa, ta, _ = a.by_scenario[sid]
        pb, tb, _ = b.by_scenario[sid]
        if pa / ta != pb / tb:
            rows.append((sid, a.by_scenario[sid], b.by_scenario[sid]))
    return sorted(rows, key=lambda x: -abs(x[1][0] / x[1][1] - x[2][0] / x[2][1]))

from __future__ import annotations

import statistics
from collections import defaultdict
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from toolery.core.models import ScenarioResult
from toolery.core.scenario import display_name

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_env = Environment(loader=FileSystemLoader(_TEMPLATES_DIR), autoescape=select_autoescape())
# Strip the historical tier prefix from scenario ids in all rendered markdown
# (summary / scenario / compare). The tier column is the source of truth for
# difficulty; the raw prefix would read as a contradiction next to it. The id
# itself stays unchanged as a stable key — only presentation drops the prefix.
_env.filters["display_name"] = display_name


def _pct(x: float) -> str:
    return f"{x*100:.1f}%"


def _tier_breakdown(results: list[ScenarioResult], tier_lookup: dict[str, str]) -> dict:
    by_adapter_tier: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    by_adapter_overall: dict[str, list[float]] = defaultdict(list)
    for r in results:
        tier = tier_lookup.get(r.scenario_id, "easy")
        by_adapter_tier[r.adapter][tier].append(r.score)
        by_adapter_overall[r.adapter].append(r.score)

    def avg(xs):
        # A tier the run did not touch reads "—", not 0.0%.
        return _pct(sum(xs) / len(xs)) if xs else "—"
    out = {}
    for a in by_adapter_overall:
        out[a] = {
            "overall": avg(by_adapter_overall[a]),
            "easy": avg(by_adapter_tier[a].get("easy", [])),
            "medium": avg(by_adapter_tier[a].get("medium", [])),
            "hard": avg(by_adapter_tier[a].get("hard", [])),
            "very_hard": avg(by_adapter_tier[a].get("very_hard", [])),
        }
    return out


def _set_breakdown(results: list[ScenarioResult], set_meta: dict[str, dict]) -> dict:
    """Per adapter: the floor (scenarios held in every trial, x/y, and the
    ones that slipped, by name) and the ranking profile (mean score per
    category and per ranking dimension, over the ranking scenarios). No
    weights and no global figure: the profile is read row by row.

    `set_meta`: scenario id -> {"set", "category", "dims"}. Scenarios without
    a set are left out; with none classified, the result is empty."""
    trials: dict[str, dict[str, list[ScenarioResult]]] = defaultdict(lambda: defaultdict(list))
    for r in results:
        if (set_meta.get(r.scenario_id) or {}).get("set"):
            trials[r.adapter][r.scenario_id].append(r)
    out = {}
    for a, by_sid in trials.items():
        floor = {sid: rs for sid, rs in by_sid.items() if set_meta[sid]["set"] == "floor"}
        held = [sid for sid, rs in floor.items() if all(r.status == "pass" for r in rs)]
        slipped = sorted(
            ((sid, sum(r.status == "pass" for r in rs), len(rs)) for sid, rs in floor.items() if sid not in held),
            key=lambda x: (x[1] / x[2], x[0]))
        cats: dict[str, list[float]] = defaultdict(list)
        dims: dict[str, list[float]] = defaultdict(list)
        for sid, rs in by_sid.items():
            if set_meta[sid]["set"] != "ranking":
                continue
            score = sum(r.score for r in rs) / len(rs)
            cats[set_meta[sid]["category"]].append(score)
            for d in set_meta[sid]["dims"]:
                if d != "overall":
                    dims[d].append(score)
        out[a] = {
            "floor_held": len(held), "floor_n": len(floor),
            "floor_slipped": [{"scenario_id": sid, "passed": p, "trials": n} for sid, p, n in slipped],
            "by_category": sorted(((c, _pct(sum(v) / len(v)), len(v)) for c, v in cats.items()),
                                  key=lambda x: x[0]),
            "by_dimension": sorted(((d, _pct(sum(v) / len(v)), len(v)) for d, v in dims.items()),
                                   key=lambda x: x[0]),
        }
    return out


def render_summary(*, run_id, model, adapters, trials, duration_s, results,
                   perf_rows, tier_lookup: dict[str, str] | None = None,
                   set_meta: dict[str, dict] | None = None) -> str:
    tier_lookup = tier_lookup or {}
    overall = _tier_breakdown(results, tier_lookup)
    sets = _set_breakdown(results, set_meta or {})
    top_failures = [
        {"scenario_id": r.scenario_id, "adapter": r.adapter,
         "failure_kind": r.failure_kind, "detail": ""}
        for r in results if r.status == "fail"
    ][:5]
    tmpl = _env.get_template("summary.md.j2")
    return tmpl.render(
        run_id=run_id, model=model, adapters=list(adapters), trials=trials,
        scenarios_n=len({r.scenario_id for r in results}),
        duration_s=duration_s, results=results, overall=overall,
        top_failures=top_failures, perf_rows=perf_rows, sets=sets,
    )


def render_scenario(*, scenario_id, results, title, tier, category) -> str:
    by_adapter: dict[str, list[ScenarioResult]] = defaultdict(list)
    for r in results:
        if r.scenario_id == scenario_id:
            by_adapter[r.adapter].append(r)

    per_adapter = []
    for a, rs in by_adapter.items():
        per_adapter.append({
            "adapter": a, "total": len(rs),
            "pass_n": sum(1 for r in rs if r.status == "pass"),
            "partial_n": sum(1 for r in rs if r.status == "partial"),
            "fail_n": sum(1 for r in rs if r.status == "fail"),
            "score": sum(r.score for r in rs) / len(rs),
            "median_calls": int(statistics.median(r.call_count for r in rs)),
            "median_latency": int(statistics.median(r.latency_ms for r in rs)),
        })

    checks_by_adapter = {a: rs[-1].checks for a, rs in by_adapter.items()}
    failures = [r for rs in by_adapter.values() for r in rs if r.status != "pass"]

    tmpl = _env.get_template("scenario.md.j2")
    return tmpl.render(
        scenario_id=scenario_id, title=title, tier=tier, category=category,
        trials=sum(len(rs) for rs in by_adapter.values()) // max(len(by_adapter), 1),
        per_adapter=per_adapter, checks_by_adapter=checks_by_adapter, failures=failures,
    )

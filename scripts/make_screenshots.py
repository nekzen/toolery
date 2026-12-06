"""Render the README's TUI screenshots (docs/screenshots/*.svg) from demo data.

Seeds a throwaway results folder with fictional `demo-*` models, opens the TUI
on it and saves each tab, plus the Compare view, as SVG. No model is called.

    uv run python scripts/make_screenshots.py
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"
SIZE = (170, 56)

# model, skill (0-1), note, with speed, roleplay run, roleplay judge pass rate
MODELS = [
    ("demo-alpha-35B-A3B", 0.88, "Q6_K · ctx 32k", (2900, 118.0), True, 0.86),
    ("demo-beta-27B", 0.82, "Q5_K_M · ctx 32k", (1450, 41.5), True, 0.78),
    ("demo-gamma-24B", 0.71, "IQ4_XS · ctx 32k", None, False, None),
    ("demo-delta-12B", 0.55, "Q8_0 · ctx 16k", (3600, 74.0), False, None),
]
TIER_DIFFICULTY = {"easy": 0.25, "medium": 0.0, "hard": -0.15, "very_hard": -0.3}
FAILURES = ["wrong_tool", "wrong_answer", "budget_violated", "forbidden_call", "bad_arguments"]
RP_FAILURES = ["knowledge_leak", "ooc_absorbed", "forgot_detail", "spoke_for_player"]


def seed(results: Path) -> None:
    from toolery.core.models import ScenarioResult, TraceResult
    from toolery.core.profiles import load_profiles
    from toolery.core.scenario import load_all_scenarios
    from toolery.core.store import Store

    store = Store(results / "runs.db")
    store.init_schema()
    scenarios = load_all_scenarios(ROOT / "scenarios")
    tools_cats = set(load_profiles()["tools"]["category"])
    tools = [s for s in scenarios if s.category.value in tools_cats]
    rp = [s for s in scenarios if s.category.value == "rp_long_context" and "-16k" in s.id][:18]

    def write_run(run_id, model, started, note, profile, scen, skill, judge=None):
        rng = random.Random(run_id)
        store.create_run(run_id=run_id, model=model, base_url="http://localhost:8000",
                         started_at=started, config_json=json.dumps({"note": note, "profile": profile}),
                         scenarios_hash="demo")
        store.upsert_adapter(run_id, "raw", "0.1")
        for s in scen:
            # One coin per scenario, repeated over trials: at temperature 0 the
            # trials of a scenario nearly always agree.
            # A scenario is about as hard for every model; each run adds a little noise.
            hard = random.Random(s.id).uniform(-0.25, 0.25)
            p = skill + TIER_DIFFICULTY.get(s.tier.value, 0) + hard + rng.uniform(-0.08, 0.08)
            base_ok = rng.random() < p
            fail = rng.choice(RP_FAILURES if profile == "rp" else FAILURES)
            for t in range(5):
                ok = base_ok if rng.random() > 0.06 else not base_ok
                tr = TraceResult(scenario_id=s.id, adapter="raw", trial_index=t, messages=[],
                                 tool_calls=[], final_response="", started_at_iso=started,
                                 duration_ms=rng.randint(2000, 40000))
                r = ScenarioResult(
                    scenario_id=s.id, adapter="raw", trial_index=t, status="pass" if ok else "fail",
                    score=1.0 if ok else 0.0, call_count=rng.randint(1, 4), budget_max=4,
                    latency_ms=tr.duration_ms, failure_kind=None if ok else fail, checks=[], trace=tr,
                    correctness_score=1.0 if ok or (fail == "budget_violated" and rng.random() < 0.7) else 0.0,
                    prompt_tokens=rng.randint(600, 3000), completion_tokens=rng.randint(80, 900),
                    gen_ms=tr.duration_ms)
                store.write_scenario_result(run_id=run_id, result=r, tags=[], ranking_dims=[],
                                            scenario_hash="demo", category=s.category.value,
                                            tier=s.tier.value, trace_path="demo.json")
        if judge is not None:
            with store.conn() as c:
                ids = [row[0] for row in c.execute(
                    "SELECT result_id FROM scenario_results WHERE run_id=?", (run_id,))]
            for rid in ids:
                store.set_meta(rid, "judge", {"valid": True,
                                              "verdict": "ok" if rng.random() < judge else "knowledge_leak"})
        store.finish_run(run_id, finished_at=started, duration_s=rng.uniform(1800, 9000))

    day = 1
    for model, skill, note, perf, has_rp, judge in MODELS:
        if model == "demo-beta-27B":     # an earlier run of the same model, other quant
            write_run(f"2026-11-0{day}T09-00-00_{model}", model, f"2026-11-0{day}T09:00:00",
                      "IQ4_XS · ctx 32k", "tools", tools, skill - 0.06)
        day += 1
        rid = f"2026-11-{10 + day}T21-14-03_{model}"
        write_run(rid, model, f"2026-11-{10 + day}T21:14:03", note, "tools", tools, skill)
        if perf:
            store.write_perf(rid, 0, pp_tps=perf[0], tg_tps=perf[1])
        if has_rp:
            rrid = f"2026-11-0{day + 3}T08-33-11_{model}_RP"
            write_run(rrid, f"{model}_RP", f"2026-11-0{day + 3}T08:33:11", note, "rp", rp, skill - 0.1,
                      judge=judge)


async def shoot(results: Path) -> None:
    from textual.widgets import DataTable, TabbedContent

    from toolery.tui.app import TooleryApp

    OUT.mkdir(parents=True, exist_ok=True)
    app = TooleryApp()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause(0.5)
        for tab in ("home", "rankings", "scenarios", "history"):
            app.query_one(TabbedContent).active = tab
            await pilot.pause(0.6)
            app.save_screenshot(filename=f"{tab}.svg", path=str(OUT))
        # Compare: mark the first two models of Rankings, then open the view.
        app.query_one(TabbedContent).active = "rankings"
        await pilot.pause(0.4)
        app.query_one("#rank-matrix", DataTable).focus()
        await pilot.press("m", "down", "m", "c")
        await pilot.pause(0.6)
        app.save_screenshot(filename="compare.svg", path=str(OUT))


def main() -> None:
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["TOOLERY_RESULTS_DIR"] = tmp
        seed(Path(tmp))
        asyncio.run(shoot(Path(tmp)))
    print(f"wrote {', '.join(sorted(p.name for p in OUT.glob('*.svg')))} in {OUT}")


if __name__ == "__main__":
    main()

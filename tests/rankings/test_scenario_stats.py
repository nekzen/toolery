"""scenario-stats: real difficulty and discrimination per scenario."""
from toolery.core.models import ScenarioResult, TraceResult
from toolery.core.store import Store
from toolery.rankings.scenario_stats import complete_runs, scenario_stats, summarise


def _seed(store, run_id, model, started, results):
    store.create_run(run_id=run_id, model=model, base_url="x", started_at=started,
                     config_json="{}", scenarios_hash="h")
    store.upsert_adapter(run_id, "raw", "0.1")
    for i, (sid, ok) in enumerate(results):
        tr = TraceResult(scenario_id=sid, adapter="raw", trial_index=i, messages=[], tool_calls=[],
                         final_response="", started_at_iso="2026-01-01T00:00:00Z", duration_ms=1)
        r = ScenarioResult(scenario_id=sid, adapter="raw", trial_index=i, status="pass" if ok else "fail",
                           score=1.0 if ok else 0.0, call_count=1, budget_max=1, latency_ms=1,
                           failure_kind=None if ok else "wrong_answer", checks=[], trace=tr)
        store.write_scenario_result(run_id=run_id, result=r, tags=[], ranking_dims=[], scenario_hash="h",
                                    category="coding", tier="easy", trace_path="x.json")
    store.finish_run(run_id, finished_at=started, duration_s=1.0, status="done")


# Four models, strongest first. "core" scenarios set their strength;
# "good" follows it, "flip" goes against it, "easy" all pass, "wall" all fail.
CORE = [f"core{i}" for i in range(6)]
SKILL = {"m1": 6, "m2": 4, "m3": 2, "m4": 1}
META = {sid: ("coding", "medium") for sid in [*CORE, "good", "flip", "easy", "wall"]}
META["easy"] = ("coding", "easy")
META["flip"] = ("coding", "easy")


def _store(tmp_path):
    store = Store(tmp_path / "runs.db")
    store.init_schema()
    for day, (m, k) in enumerate(SKILL.items(), start=1):
        res = [(sid, i < k) for i, sid in enumerate(CORE)]
        res += [("good", k >= 4), ("flip", k < 4), ("easy", True), ("wall", False)]
        _seed(store, f"r-{m}", m, f"2026-01-0{day}", res)
    return store


def test_verdicts(tmp_path):
    runs = complete_runs(_store(tmp_path), {"coding"}, expected=len(META))
    assert [r.model for r in runs] == ["m1", "m2", "m3", "m4"]
    by = {s.scenario_id: s for s in scenario_stats(runs, META)}
    assert by["good"].verdict == "separates" and by["good"].disc > 0.8
    assert by["flip"].verdict == "inverted" and by["flip"].disc < -0.8
    assert by["easy"].verdict == "all pass" and by["easy"].disc is None
    assert by["wall"].verdict == "all fail" and by["wall"].failures["wrong_answer"] == 4
    tiers = {row[0]: row for row in summarise(list(by.values()), "tier")}
    assert tiers["easy"][1:5] == (2, 0.75, 1, 0)       # flip at 50%, easy at 100%


def test_partial_rerun_is_skipped(tmp_path):
    store = _store(tmp_path)
    _seed(store, "r-m1-rerun", "m1", "2026-02-01", [("wall", True)])   # only one scenario
    runs = complete_runs(store, {"coding"}, expected=len(META))
    assert {r.run_id for r in runs if r.model == "m1"} == {"r-m1"}


def test_budget_verdict_when_correctness_is_far_above_pass():
    from toolery.rankings.latest import RunScore
    from toolery.rankings.scenario_stats import scenario_stats as stats
    runs = []
    for i, ok in enumerate([1, 1, 0, 0]):
        r = RunScore(run_id=f"r{i}", model=f"m{i}", started_at="", trials=10, passed=5 + ok)
        r.by_scenario = {"tight": (0, 2, "budget_violated"), "other": (ok * 2, 2, None)}
        r.correct_by_scenario = {"tight": 1.0, "other": float(ok)}
        runs.append(r)
    by = {s.scenario_id: s for s in stats(runs, {"tight": ("coding", "hard"), "other": ("coding", "hard")})}
    assert by["tight"].p == 0.0 and by["tight"].c == 1.0
    assert by["tight"].verdict == "budget"              # nobody passes, everybody solves it
    assert by["other"].c == 0.5


def test_deleted_runs_only_on_request(tmp_path):
    store = _store(tmp_path)
    store.delete_run("r-m4")
    assert len(complete_runs(store, {"coding"}, expected=len(META))) == 3
    assert len(complete_runs(store, {"coding"}, expected=len(META), include_deleted=True)) == 4


def test_propose_sets(tmp_path):
    from toolery.rankings.scenario_stats import propose_set
    runs = complete_runs(_store(tmp_path), {"coding"}, expected=len(META))
    by = {s.scenario_id: s for s in scenario_stats(runs, META)}
    assert propose_set(by["easy"])[0] == "floor"
    assert propose_set(by["good"])[0] == "ranking"
    # Suspects are not classified: they are read first.
    assert propose_set(by["flip"])[0] is None and "suspect" in propose_set(by["flip"])[1]
    assert propose_set(by["wall"])[0] is None
    # The floor threshold is the caller's: at 50%, a scenario half the models pass is floor.
    assert propose_set(by["good"], floor_at=0.5)[0] == "floor"

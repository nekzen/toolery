"""The TUI's score: plain pass rate, margin over scenarios, latest run per model."""
from toolery.core.models import ScenarioResult, TraceResult
from toolery.core.store import Store
from toolery.rankings.latest import flips, latest_by_model, run_score


def _seed(store, run_id, model, started, results, cfg='{"note": "Q5", "profile": "tools"}'):
    store.create_run(run_id=run_id, model=model, base_url="x", started_at=started,
                     config_json=cfg, scenarios_hash="h")
    store.upsert_adapter(run_id, "raw", "0.1")
    for i, (sid, cat, ok) in enumerate(results):
        tr = TraceResult(scenario_id=sid, adapter="raw", trial_index=i, messages=[], tool_calls=[],
                         final_response="", started_at_iso="2026-01-01T00:00:00Z", duration_ms=1)
        r = ScenarioResult(scenario_id=sid, adapter="raw", trial_index=i, status="pass" if ok else "fail",
                           score=1.0 if ok else 0.0, call_count=1, budget_max=1, latency_ms=1,
                           failure_kind=None if ok else "wrong_answer", checks=[], trace=tr)
        store.write_scenario_result(run_id=run_id, result=r, tags=[], ranking_dims=[], scenario_hash="h",
                                    category=cat, tier="easy", trace_path="x.json")
    store.finish_run(run_id, finished_at=started, duration_s=1.0, status="done")


def test_score_margin_categories_and_latest(tmp_path):
    store = Store(tmp_path / "runs.db")
    store.init_schema()
    _seed(store, "old", "m", "2026-01-01", [("a", "coding", True), ("b", "coding", True)])
    _seed(store, "new", "m", "2026-02-01",
          [("a", "coding", True), ("b", "coding", False), ("c", "rp_long_context", True)])
    rows = latest_by_model(store, {"coding"})
    assert [r.run_id for r in rows] == ["new"]                 # most recent, not an average
    assert rows[0].score == 0.5 and rows[0].scenarios == 2 and rows[0].note == "Q5"
    assert rows[0].margin is not None and rows[0].margin > 0.5
    assert latest_by_model(store, {"tool_selection"}) == []
    full = run_score(store, store.fetch_run("new"))
    assert full.by_category == {"coding": (1, 2), "rp_long_context": (1, 1)}
    old = run_score(store, store.fetch_run("old"), {"coding"})
    assert [f[0] for f in flips(old, rows[0])] == ["b"]

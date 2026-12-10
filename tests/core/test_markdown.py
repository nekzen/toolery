from toolery.core.markdown import render_scenario, render_summary
from toolery.core.models import CheckResult, Message, ScenarioResult, TraceResult


def _result(adapter="raw", status="pass", score=1.0):
    tr = TraceResult(
        scenario_id="easy-01-x", adapter=adapter, trial_index=0,
        messages=[Message(role="user", content="hi")],
        tool_calls=[], final_response="ok",
        started_at_iso="2026-05-23T18:00:00Z", duration_ms=42, error=None,
    )
    return ScenarioResult(
        scenario_id="easy-01-x", adapter=adapter, trial_index=0,
        status=status, score=score, call_count=0, budget_max=1,
        latency_ms=42, failure_kind=None,
        checks=[CheckResult(check="tool_called", result="pass", detail="get_weather called")],
        trace=tr,
    )


def test_render_summary_has_score_table():
    results = [_result("raw"), _result("hermes", status="fail", score=0.0)]
    md = render_summary(
        run_id="2026-05-23T18-00_x", model="x", adapters=["raw", "hermes"],
        trials=1, duration_s=10.0, results=results, perf_rows=[],
    )
    assert "# Run: 2026-05-23T18-00_x" in md
    assert "raw" in md and "hermes" in md
    assert "Overall" in md


def test_render_scenario_per_adapter_block():
    results = [_result("raw"), _result("hermes")]
    md = render_scenario(scenario_id="easy-01-x", results=results, title="t",
                         tier="easy", category="tool_selection")
    assert "easy-01-x" in md
    assert "raw" in md and "hermes" in md


def _res(sid, status, trial=0, score=None):
    r = _result(status=status, score=1.0 if status == "pass" else 0.0 if score is None else score)
    return r.model_copy(update={"scenario_id": sid, "trial_index": trial})


def test_summary_floor_and_ranking_profile():
    results = [_res("f-ok", "pass"), _res("f-ok", "pass", 1),
               _res("f-slip", "pass"), _res("f-slip", "fail", 1),
               _res("r-a", "pass"), _res("r-a", "fail", 1), _res("r-b", "pass"),
               _res("free", "fail")]
    meta = {"f-ok": {"set": "floor", "category": "coding", "dims": ["overall"]},
            "f-slip": {"set": "floor", "category": "coding", "dims": ["overall"]},
            "r-a": {"set": "ranking", "category": "coding", "dims": ["overall", "coder"]},
            "r-b": {"set": "ranking", "category": "debugging", "dims": ["overall", "coder"]},
            "free": {"set": None, "category": "coding", "dims": ["overall"]}}
    md = render_summary(run_id="r", model="m", adapters=["raw"], trials=2, duration_s=1.0,
                        results=results, perf_rows=[], set_meta=meta)
    assert "## Floor (raw): 1/2 held" in md
    assert "f-slip: 1/2 trials passed" in md
    assert "| coding | 50.0% | 1 |" in md and "| debugging | 100.0% | 1 |" in md
    assert "| coder | 75.0% | 2 |" in md
    assert "free" not in md.split("## Top failures")[0]


def test_summary_without_sets_has_no_floor_section():
    md = render_summary(run_id="r", model="m", adapters=["raw"], trials=1, duration_s=1.0,
                        results=[_result()], perf_rows=[], set_meta={"easy-01-x": {"set": None}})
    assert "Floor" not in md and "Ranking profile" not in md


def test_summary_omits_an_empty_floor():
    meta = {"easy-01-x": {"set": "ranking", "category": "coding", "dims": ["overall"]}}
    md = render_summary(run_id="r", model="m", adapters=["raw"], trials=1, duration_s=1.0,
                        results=[_result()], perf_rows=[], set_meta=meta)
    assert "Floor" not in md and "Ranking profile (raw)" in md

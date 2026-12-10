"""Rescore saved runs with the current scenarios and scorer.

    uv run python scripts/rescore_runs.py <results_dir>

<results_dir> holds runs/*/traces/*.json. Writes <results_dir>/scored.json
and prints the outcome counts per scenario. Useful after a scorer change,
to see what it does to traces already collected.
"""
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.scenarios.test_scenario_plays import SCENARIOS  # noqa: E402
from toolery.core.budget_policy import LENIENT_CAP, budget_policy  # noqa: E402
from toolery.core.models import TraceResult  # noqa: E402
from toolery.core.runner import score_trace  # noqa: E402


def main(root: Path) -> None:
    out = []
    for f in sorted(root.glob("runs/*/traces/*.json")):
        d = json.loads(f.read_text())
        run = f.parts[-3]
        model = (d.get("adapter_metadata") or {}).get("model") or run
        t = TraceResult.model_validate(d)
        sc = SCENARIOS[t.scenario_id]
        r = score_trace(sc, t, LENIENT_CAP if budget_policy(sc) == "lenient" else 1.0)
        fails = [(c.check, c.detail) for c in r.checks if c.result == "fail"]
        out.append(dict(run=run, model=model, sid=t.scenario_id, trial=t.trial_index,
                        status=r.status, kind=r.failure_kind, n=len(t.tool_calls),
                        fails=fails, path=str(f)))
    (root / "scored.json").write_text(json.dumps(out, indent=1))
    by: dict[tuple[str, str], collections.Counter] = collections.defaultdict(collections.Counter)
    for o in out:
        by[(o["sid"], o["model"])][o["status"] if o["status"] == "pass" else f'{o["status"]}:{o["kind"]}'] += 1
    for (sid, model), c in sorted(by.items()):
        print(f"{sid}  {model}  {dict(c.most_common())}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))

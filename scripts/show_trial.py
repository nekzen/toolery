"""Show one rescored trial: failed checks, tool calls, final answer.

    uv run python scripts/show_trial.py <scored.json> <model> <scenario_id> [trial]

<scored.json> comes from scripts/rescore_runs.py; <model> may be part of
the model or run name.
"""
import json
import sys


def main(scored: str, model: str, sid: str, trial: int) -> None:
    for o in json.load(open(scored)):
        if (model in o["model"] or model in o["run"]) and o["sid"] == sid and o["trial"] == trial:
            print("FAILS:", o["fails"])
            t = json.load(open(o["path"]))
            for c in t["tool_calls"]:
                args = json.dumps(c["args"], ensure_ascii=False)[:300]
                print("CALL", c["name"], args, "=>", str(c.get("result"))[:200])
            print("FINAL:", (t["final_response"] or "")[:1500])
            print("ERROR:", t.get("error"))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else 0)

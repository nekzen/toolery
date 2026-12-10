"""Replay a trace's tool calls through a scenario's *current* world.

    uv run python scripts/replay_trace.py <scenario.yaml> <trace.json>

Prints each call and what the mock runtime answers now. An empty answer
({'stdout': '', ...}) or an error to a plausible command is a world gap:
fix the world (rules or files:) before blaming the model.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from toolery.core.scenario import load_scenario  # noqa: E402
from toolery.tools.mock_runtime import MockToolRuntime  # noqa: E402


def main(scenario: str, trace: str) -> None:
    rt = MockToolRuntime(load_scenario(Path(scenario)))
    for c in json.load(open(trace))["tool_calls"]:
        value, _ = rt.respond(c["name"], c["args"])
        print("CALL", c["name"], json.dumps(c["args"])[:150])
        print("  =>", str(value)[:300].replace("\n", "\\n"))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])

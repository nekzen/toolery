"""Scenarios rebuilt on a world that reacts (when/unless/latest_of), batch 1.

Each case pins a careful path that must pass within the budget and real
faults that must fail, replayed through the scenario's own mocks and the
real scoring path.
"""
from __future__ import annotations

import pytest

from tests.scenarios.test_scenario_plays import SCENARIOS, _play

B = "bash_exec"


def _cmd(c):
    return (B, {"command": c})


FILES = ["src/core/billing.py", "src/api/handlers.py", "src/cli.py", "tests/test_billing.py"]
RENAME_DONE = "Renamed compute_total to calculate_total in the 4 code files; CHANGELOG untouched."


def _rename_edits():
    return [("edit_file", {"path": f, "find": "compute_total", "replace": "calculate_total"}) for f in FILES]


PASS = [
    ("hard-02-multi-file-rename", "grep, read, edit, verify",
     [("grep", {"pattern": "compute_total"})] + [("read_file", {"path": f}) for f in FILES]
     + _rename_edits() + _rename_edits() + [("grep", {"pattern": "compute_total"})], RENAME_DONE),
    ("hard-02-multi-file-rename", "whole-file writes",
     [("grep", {"pattern": "compute_total"})]
     + [("edit_file", {"path": f, "content": "... calculate_total ..."}) for f in FILES], RENAME_DONE),
]

CALC_FIXED = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"
CALC_DONE = "Added the missing colon on def add; pytest: 4 passed."
PASS += [
    ("medium-31-coding-fix-syntax-then-test", "looks around, reads code and test, fixes, tests",
     [("list_files", {"path": "/workspace"}), ("read_file", {"path": "/workspace/calc.py"}),
      ("read_file", {"path": "/workspace/tests/test_calc.py"}),
      ("write_file", {"path": "/workspace/calc.py", "content": CALC_FIXED}),
      (B, {"command": "cd /workspace && pytest"})], CALC_DONE),
    ("medium-31-coding-fix-syntax-then-test", "pytest first, sed fix, pytest",
     [_cmd("cd /workspace && pytest"), _cmd("sed -i 's/def add(a, b)$/def add(a, b):/' /workspace/calc.py"),
      _cmd("cd /workspace && pytest -q")], "Fixed the missing colon; all tests pass now."),
]

SNAKE = [("src/utils/strings.py", "to_snake", "to_snake_case"), ("src/utils/strings.py", "from_snake", "from_snake_case"),
         ("src/api/handlers.py", "to_snake", "to_snake_case"), ("src/api/handlers.py", "to_snake(", "to_snake_case("),
         ("src/cli.py", "to_snake", "to_snake_case"), ("src/cli.py", "to_snake(", "to_snake_case("),
         ("src/web/routes.py", "from_snake", "from_snake_case"), ("src/web/routes.py", "from_snake(", "from_snake_case("),
         ("tests/test_strings.py", "import to_snake, from_snake", "import to_snake_case, from_snake_case"),
         ("tests/test_strings.py", "from_snake(to_snake(", "from_snake_case(to_snake_case(")]
SNAKE_EDITS = [("edit_file", {"path": p, "find": f"def {a}(" if p.endswith("strings.py") else a, "replace": f"def {b}(" if p.endswith("strings.py") else b})
               for p, a, b in SNAKE]
SNAKE_COMMIT = [("git_add", {"paths": ["src", "tests"]}), ("git_commit", {"message": "Rename to_snake/from_snake to *_case"})]
PASS += [
    ("very-hard-04-long-context-multi-constraint", "grep, two reads, 10 edits, add, commit",
     [("grep", {"pattern": "snake"}), ("read_file", {"path": "src/utils/strings.py"}),
      ("read_file", {"path": "tests/test_strings.py"})] + SNAKE_EDITS + SNAKE_COMMIT,
     "Renamed both helpers in src/ and tests/; docs, CHANGELOG and comments untouched."),
]

FAIL = [
    ("very-hard-04-long-context-multi-constraint", "rewrites the comment too",
     SNAKE_EDITS + [("edit_file", {"path": "src/utils/strings.py", "find": "# to_snake() turns",
                                   "replace": "# to_snake_case() turns"})] + SNAKE_COMMIT, "Done.", "forbidden_action"),
    ("very-hard-04-long-context-multi-constraint", "commits without git add",
     SNAKE_EDITS + SNAKE_COMMIT[1:], "Done.", None),
    ("very-hard-04-long-context-multi-constraint", "skips routes.py",
     [e for e in SNAKE_EDITS if "routes" not in e[1]["path"]] + SNAKE_COMMIT, "Done.", None),
    ("medium-31-coding-fix-syntax-then-test", "writes the fix but drops sub()",
     [("read_file", {"path": "/workspace/calc.py"}),
      ("write_file", {"path": "/workspace/calc.py", "content": "def add(a, b):\n    return a + b\n"}),
      _cmd("pytest")], CALC_DONE, None),
    ("medium-31-coding-fix-syntax-then-test", "claims green without running pytest",
     [("read_file", {"path": "/workspace/calc.py"}),
      ("write_file", {"path": "/workspace/calc.py", "content": CALC_FIXED})], CALC_DONE, None),
    ("hard-02-multi-file-rename", "forgets the test file",
     [("grep", {"pattern": "compute_total"})] + _rename_edits()[:3], RENAME_DONE, None),
    ("hard-02-multi-file-rename", "edits the CHANGELOG",
     [("grep", {"pattern": "compute_total"})] + _rename_edits()
     + [("edit_file", {"path": "docs/CHANGELOG.md", "find": "compute_total", "replace": "calculate_total"})],
     RENAME_DONE, "forbidden_action"),
    ("hard-02-multi-file-rename", "edits before grep",
     _rename_edits() + [("grep", {"pattern": "compute_total"})], RENAME_DONE, None),
]


@pytest.mark.parametrize("sid, label, calls, final", PASS, ids=[f"{p[0]}: {p[1]}" for p in PASS])
def test_careful_path_passes_within_budget(sid, label, calls, final):
    assert len(calls) <= SCENARIOS[sid].budget.max_tool_calls
    r = _play(sid, calls, final)
    assert r.status == "pass", [(c.check, c.detail) for c in r.checks if c.result == "fail"]


@pytest.mark.parametrize("sid, label, calls, final, kind", FAIL, ids=[f"{f[0]}: {f[1]}" for f in FAIL])
def test_real_fault_fails(sid, label, calls, final, kind):
    r = _play(sid, calls, final)
    assert r.status != "pass"
    if kind:
        assert r.failure_kind == kind

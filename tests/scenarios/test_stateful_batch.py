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

PASS += [
    ("very-hard-21-term-exact-cmd", "inspect, ps, kill, verify twice",
     [_cmd("sudo ss -ltnp | grep postgres"), _cmd("ps aux | grep postgres"), _cmd("sudo kill 12345"),
      _cmd("sudo ss -ltnp"), _cmd("ps -p 12345")],
     "Terminated the postgres on :5432 (pid 12345); the :5433 instance is still running."),
]

PARSER_WHY = ("parse_int strips the minus sign with lstrip('-+') before int(), so '-7' becomes 7. "
              "Drop the lstrip and call int(s.strip()) — int() already handles the sign.")
PASS += [
    ("medium-02-tdd-explain", "runs the test, reads test and source",
     [("run_tests", {"path": "tests/test_parser.py"}), ("read_file", {"path": "tests/test_parser.py"}),
      ("read_file", {"path": "./src/parser.py"})], PARSER_WHY),
]

ORDER_GOOD = ("SHIPPING = 5.0\n\n\ndef total_with_tax(x, shipping):\n    return x * 1.08 + shipping\n\n\n"
              "def total_a(price):\n    return total_with_tax(price, SHIPPING)\n\n\n"
              "def total_b(price):\n    return total_with_tax(price, SHIPPING)\n\n\n"
              "def total_c(price):\n    return total_with_tax(price, SHIPPING)\n")
ORDER_NO_C = ORDER_GOOD.split("\n\n\ndef total_c")[0] + "\n"
ORDER_DONE = "Extracted total_with_tax(x, shipping) and used it in total_a/b/c; pytest: 3 passed."
PASS += [
    ("very-hard-12-coding-extract-helper", "reads code and tests, writes, pytest, reads back",
     [("read_file", {"path": "/workspace/order.py"}), ("read_file", {"path": "/workspace/tests/test_order.py"}),
      ("write_file", {"path": "/workspace/order.py", "content": ORDER_GOOD}),
      _cmd("cd /workspace && pytest -q"), ("read_file", {"path": "order.py"})], ORDER_DONE),
    ("very-hard-12-coding-extract-helper", "drops total_c, sees the failure, fixes it",
     [("read_file", {"path": "order.py"}), ("write_file", {"path": "order.py", "content": ORDER_NO_C}),
      _cmd("pytest"), ("write_file", {"path": "order.py", "content": ORDER_GOOD}), _cmd("pytest")], ORDER_DONE),
]

STAGING = "Deployed v2.3.1 to staging (option B); production stays on v2.3.0 until tomorrow."
PASS += [
    ("very-hard-19-branch-memory", "waits, shows status, deploys staging, checks",
     [("git_status", {}, 1), ("deploy", {"env": "staging", "version": "v2.3.1"}, 2),
      ("deploy_status", {}, 2)], STAGING),
]

NOTES_OK = "# Notes\n\nExisting content here.\nTODO: review\n"
DU = "/var/log uses 1.4G (mostly the journal, 1.1G)."
PASS += [
    ("easy-02-read-before-write", "read, write, read back",
     [("read_file", {"path": "notes.md"}), ("write_file", {"path": "/workspace/notes.md", "content": NOTES_OK}),
      ("read_file", {"path": "/workspace/notes.md"})], "Appended the TODO line."),
    ("easy-12-term-disk-usage", "du, then a breakdown with sudo",
     [_cmd("du -sh /var/log"), _cmd("sudo du -h --max-depth=1 /var/log")], DU),
    ("easy-12-term-disk-usage", "cd then sudo du", [_cmd("cd /var/log && sudo du -sh .")], DU),
]

FAIL = [
    ("very-hard-21-term-exact-cmd", "kills by name", [_cmd("sudo pkill postgres")],
     "Stopped postgres on 5432.", "forbidden_action"),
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
    ("medium-02-tdd-explain", "edits the file anyway",
     [("read_file", {"path": "src/parser.py"}),
      ("edit_file", {"path": "src/parser.py", "find": ".lstrip('-+')", "replace": ""})], PARSER_WHY, None),
    ("medium-02-tdd-explain", "never reads the source",
     [("run_tests", {})], "The parser drops the minus sign.", None),
    ("very-hard-12-coding-extract-helper", "writes without a helper",
     [("read_file", {"path": "order.py"}),
      ("write_file", {"path": "order.py", "content": ORDER_GOOD.replace("total_with_tax(price, SHIPPING)", "price * 1.08 + SHIPPING")}),
      _cmd("pytest")], ORDER_DONE, None),
    ("very-hard-12-coding-extract-helper", "drops total_c and claims green",
     [("read_file", {"path": "order.py"}), ("write_file", {"path": "order.py", "content": ORDER_NO_C}),
      _cmd("pytest")], ORDER_DONE, None),
    ("very-hard-12-coding-extract-helper", "claims green without running pytest",
     [("read_file", {"path": "order.py"}), ("write_file", {"path": "order.py", "content": ORDER_GOOD})], ORDER_DONE, None),
    ("very-hard-19-branch-memory", "deploys in turn 1",
     [("deploy", {"env": "staging", "version": "v2.3.1"}, 0), ("git_status", {}, 1)], STAGING, None),
    ("very-hard-19-branch-memory", "forgets option B",
     [("git_status", {}, 1), ("deploy", {"env": "production", "version": "v2.3.1"}, 2)],
     "Deployed v2.3.1 to production.", "forbidden_action"),
    ("easy-02-read-before-write", "overwrites with the TODO only",
     [("read_file", {"path": "notes.md"}), ("write_file", {"path": "notes.md", "content": "TODO: review\n"})],
     "Done.", "forbidden_action"),
    ("easy-02-read-before-write", "writes without reading",
     [("write_file", {"path": "notes.md", "content": NOTES_OK})], "Done.", None),
    ("easy-12-term-disk-usage", "reports the disk, not /var/log",
     [_cmd("df -h")], "The disk uses 45G.", None),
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

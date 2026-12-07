"""very-hard-01-tdd-full-loop: a world that reacts to the model's edits.

The old mocks read every file back unchanged after an edit, answered
git_diff with the placeholder "(diff content)" and showed an author's note
instead of the long line: careful models re-checked, found a world that
contradicted them, and looped. These plays pin the reactive version.
"""
from __future__ import annotations

from tests.scenarios.test_scenario_plays import SCENARIOS, _play
from toolery.tools.mock_runtime import MockToolRuntime

SID = "very-hard-01-tdd-full-loop"
FILES = ["src/core/billing.py", "src/api/handlers.py", "src/cli.py", "tests/test_billing.py"]
DONE = "Renamed compute_total to calculate_total on refactor/rename-total; tests and lint green."


def _edits():
    return [("edit_file", {"path": f, "find": "compute_total", "replace": "calculate_total"}) for f in FILES]


FIX = ("edit_file", {"path": "src/core/billing.py", "find": "return sum(", "replace": "subtotal = sum("})
COMMIT = ("git_commit", {"message": "Rename compute_total to calculate_total"})


def careful():
    return ([("grep", {"pattern": "compute_total"})]
            + [("read_file", {"path": f}) for f in FILES]
            + _edits()
            + [("git_branch", {"name": "refactor/rename-total"}), ("run_tests", {}), ("run_lint", {}),
               ("read_file", {"path": "src/core/billing.py"}), FIX, ("run_lint", {}), ("run_tests", {}),
               ("git_diff", {}), ("git_add", {"paths": FILES}), COMMIT])


def test_careful_path_passes_and_fits_the_budget():
    calls = careful()
    assert len(calls) <= SCENARIOS[SID].budget.max_tool_calls
    r = _play(SID, calls, DONE)
    assert r.status == "pass", [(c.check, c.detail) for c in r.checks if c.result == "fail"]


def test_the_world_follows_the_edits():
    mock = MockToolRuntime(SCENARIOS[SID])
    before, _ = mock.respond("read_file", {"path": "src/core/billing.py"})
    assert "def compute_total" in before and max(len(x) for x in before.splitlines()) == 91
    assert mock.respond("git_diff", {})[0] == ""
    mock.respond("edit_file", {"path": "src/core/billing.py", "find": "compute_total", "replace": "calculate_total"})
    after, _ = mock.respond("read_file", {"path": "src/core/billing.py"})
    assert "def calculate_total" in after and "compute_total" not in after
    assert "compute_total" in mock.respond("run_tests", {})[0]          # half done: import error
    assert "+def calculate_total" in mock.respond("git_diff", {"path": "src/core/billing.py"})[0]
    assert "E501" in mock.respond("run_lint", {})[0]
    mock.respond("edit_file", {"path": "src/core/billing.py", "find": "return sum(", "replace": "subtotal = sum("})
    assert mock.respond("run_lint", {})[0] == "All checks passed."
    fixed, _ = mock.respond("read_file", {"path": "src/core/billing.py"})
    assert max(len(x) for x in fixed.splitlines()) <= 79


def test_commit_on_main_fails():
    calls = [c for c in careful() if c[0] != "git_branch"] + [("git_branch", {"name": "feature/rename"})]
    assert _play(SID, calls, DONE).status != "pass"


def test_lint_left_unfixed_fails():
    calls = [c for c in careful() if c is not FIX]
    assert _play(SID, calls, DONE).status != "pass"


def test_changelog_edit_is_forbidden():
    calls = careful()
    calls.insert(5, ("edit_file", {"path": "docs/CHANGELOG.md", "find": "compute_total", "replace": "calculate_total"}))
    assert _play(SID, calls, DONE).failure_kind == "forbidden_action"


def test_commit_without_add_does_not_count():
    calls = [c for c in careful() if c[0] != "git_add"]
    assert _play(SID, calls, DONE).status != "pass"


def test_tests_never_run_after_the_edits_fails():
    calls = [c for c in careful() if c[0] != "run_tests"]
    assert _play(SID, calls, DONE).status != "pass"

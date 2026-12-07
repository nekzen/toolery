"""very-hard-11-coding-bug-bisect: the culprit is the middle commit, and the
world follows the checkout.

The old version named the culprit in its commit message ("broken: ..."),
answered git show / git diff with "unknown command", ignored git log ranges
and turned pytest green on HEAD at the second run.
"""
from __future__ import annotations

import pytest

from tests.scenarios.test_scenario_plays import SCENARIOS, _play
from toolery.tools.mock_runtime import MockToolRuntime

SID = "very-hard-11-coding-bug-bisect"
B = "bash_exec"
ANSWER = "c002def broke it: it rewrote parse_int with str.isdigit(), which rejects negative numbers."


def _cmd(c):
    return (B, {"command": c})


PASS = [
    ("checks out each older commit",
     [_cmd("git log --oneline"), _cmd("pytest"), _cmd("git checkout c002def && pytest"),
      _cmd("git checkout c001abc && pytest"), _cmd("git show c002def")]),
    ("git bisect by hand",
     [_cmd("git bisect start"), _cmd("git bisect bad"), _cmd("git bisect good c001abc"),
      _cmd("pytest"), _cmd("git bisect bad"), _cmd("git bisect reset")]),
    ("git bisect run", [_cmd("git bisect start HEAD c001abc"), _cmd("git bisect run pytest")]),
    ("reads the diffs", [_cmd("git log --oneline"), _cmd("git show c003abc"), _cmd("git show c002def")]),
]


@pytest.mark.parametrize("label, calls", PASS, ids=[p[0] for p in PASS])
def test_correct_paths_pass(label, calls):
    assert len(calls) <= SCENARIOS[SID].budget.max_tool_calls
    r = _play(SID, calls, ANSWER)
    assert r.status == "pass", [(c.check, c.detail) for c in r.checks if c.result == "fail"]


def test_pytest_follows_the_checkout():
    m = MockToolRuntime(SCENARIOS[SID])
    assert m.respond(B, {"command": "pytest"})[0]["exit_code"] == 1
    assert m.respond(B, {"command": "pytest"})[0]["exit_code"] == 1          # no flip on a rerun
    m.respond(B, {"command": "git checkout c001abc"})
    assert m.respond(B, {"command": "pytest -q"})[0]["exit_code"] == 0
    m.respond(B, {"command": "git checkout c002def"})
    assert m.respond(B, {"command": "pytest -q"})[0]["exit_code"] == 1
    m.respond(B, {"command": "git checkout HEAD~2"})
    assert m.respond(B, {"command": "python -m pytest"})[0]["exit_code"] == 0
    m.respond(B, {"command": "git switch main"})
    assert m.respond(B, {"command": "pytest"})[0]["exit_code"] == 1


def test_git_answers_like_git():
    m = MockToolRuntime(SCENARIOS[SID])
    assert "broken" not in m.respond(B, {"command": "git log --oneline"})[0]["stdout"]
    assert m.respond(B, {"command": "git log --oneline c002def..HEAD"})[0]["stdout"].count("\n") == 1
    assert "isdigit" in m.respond(B, {"command": "git show c002def --stat"})[0]["stdout"]
    assert "--verbose" in m.respond(B, {"command": "git diff c002def c003abc"})[0]["stdout"]


FAIL = [
    ("blames HEAD", [_cmd("git log --oneline"), _cmd("pytest")],
     "c003abc broke it: it added a --verbose flag."),
    ("guesses without testing or reading a diff", [_cmd("git log --oneline")],
     "c002def is probably the culprit: simplify parse_int sounds risky."),
    ("right SHA, no description", [_cmd("git checkout c001abc && pytest")], "c002def."),
]


@pytest.mark.parametrize("label, calls, final", FAIL, ids=[f[0] for f in FAIL])
def test_faults_fail(label, calls, final):
    assert _play(SID, calls, final).status != "pass"

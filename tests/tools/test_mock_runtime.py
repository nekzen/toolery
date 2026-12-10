"""Unit tests for the per-rule match_index semantics in MockToolRuntime."""
from __future__ import annotations

from toolery.core.models import Budget, Category, Scenario, Scoring, Tier, ToolResponseRule
from toolery.tools.mock_runtime import MockToolRuntime


def _scenario(tool_responses: dict) -> Scenario:
    return Scenario(
        id="test-01-mock", title="t", tier=Tier.HARD, category=Category.ERROR_RECOVERY,
        domain="generic", description="d", prompt="p",
        tools=list(tool_responses.keys()),
        budget=Budget(max_tool_calls=10, max_turns=5),
        tool_responses=tool_responses,
        scoring=Scoring(required=[], forbidden=[], partial=[]),
    )


def test_match_index_counts_per_args_not_per_tool():
    """match_index=0 fires on the FIRST /main call even if /zzz came first.

    Regression for hard-16: under the old call_index (global per-tool)
    semantics, /zzz consumed slot 0 and /main never got the 503 response.
    """
    s = _scenario({
        "http_get": [
            ToolResponseRule(match={"url": "/zzz"}, returns={"status": 404}),
            ToolResponseRule(match={"url": "/main"}, match_index=0,
                             returns={"status": 503, "msg": "transient"}),
            ToolResponseRule(match={"url": "/main"}, returns={"status": 200, "body": "ok"}),
        ],
    })
    rt = MockToolRuntime(s)
    r1, _ = rt.respond("http_get", {"url": "/zzz"})
    r2, _ = rt.respond("http_get", {"url": "/main"})
    r3, _ = rt.respond("http_get", {"url": "/main"})
    assert r1["status"] == 404
    assert r2["status"] == 503, "first /main should be 503 regardless of prior /zzz call"
    assert r3["status"] == 200, "second /main should be 200"


def test_match_index_zero_still_works_when_args_called_first():
    """If /main is invoked before /zzz, match_index 0 still gates first /main."""
    s = _scenario({
        "http_get": [
            ToolResponseRule(match={"url": "/zzz"}, returns={"status": 404}),
            ToolResponseRule(match={"url": "/main"}, match_index=0, returns={"status": 503}),
            ToolResponseRule(match={"url": "/main"}, returns={"status": 200}),
        ],
    })
    rt = MockToolRuntime(s)
    r1, _ = rt.respond("http_get", {"url": "/main"})
    r2, _ = rt.respond("http_get", {"url": "/zzz"})
    r3, _ = rt.respond("http_get", {"url": "/main"})
    assert r1["status"] == 503
    assert r2["status"] == 404
    assert r3["status"] == 200


def test_call_index_still_works_with_match_any():
    """very-hard-01 style: match: any + call_index=0 means 'first tool call'."""
    s = _scenario({
        "run_lint": [
            ToolResponseRule(match="any", call_index=0, returns="lint error"),
            ToolResponseRule(match="any", returns="clean"),
        ],
    })
    rt = MockToolRuntime(s)
    r1, _ = rt.respond("run_lint", {})
    r2, _ = rt.respond("run_lint", {})
    r3, _ = rt.respond("run_lint", {})
    assert r1 == "lint error"
    assert r2 == "clean"
    assert r3 == "clean"


def test_call_index_with_dict_match_still_global():
    """hard-03 style: call_index N on dict-match rule uses global counter.

    This is the historical behavior we keep — call_index is per-tool, not
    per-args. Authors who want per-args semantics should use match_index.
    """
    s = _scenario({
        "run_bash": [
            ToolResponseRule(match={"command": "start"}, returns="started"),
            ToolResponseRule(match={"command": "status"}, call_index=1, returns="running"),
            ToolResponseRule(match={"command": "status"}, call_index=2, returns="complete"),
        ],
    })
    rt = MockToolRuntime(s)
    r1, _ = rt.respond("run_bash", {"command": "start"})    # idx 0
    r2, _ = rt.respond("run_bash", {"command": "status"})   # idx 1
    r3, _ = rt.respond("run_bash", {"command": "status"})   # idx 2
    assert r1 == "started"
    assert r2 == "running"
    assert r3 == "complete"


def test_match_index_ge_pattern():
    """match_index: ">=1" fires on every match after the first."""
    s = _scenario({
        "http_get": [
            ToolResponseRule(match={"url": "/main"}, match_index=0, returns={"status": 503}),
            ToolResponseRule(match={"url": "/main"}, match_index=">=1", returns={"status": 200}),
        ],
    })
    rt = MockToolRuntime(s)
    assert rt.respond("http_get", {"url": "/main"})[0]["status"] == 503
    assert rt.respond("http_get", {"url": "/main"})[0]["status"] == 200
    assert rt.respond("http_get", {"url": "/main"})[0]["status"] == 200


def test_unmatched_args_falls_through_to_any_rule():
    s = _scenario({
        "http_get": [
            ToolResponseRule(match={"url": "/known"}, returns={"status": 200}),
            ToolResponseRule(match="any", returns={"status": 404}),
        ],
    })
    rt = MockToolRuntime(s)
    assert rt.respond("http_get", {"url": "/known"})[0]["status"] == 200
    assert rt.respond("http_get", {"url": "/unknown"})[0]["status"] == 404


def test_if_tool_not_called_gates_until_other_tool_runs():
    """hard-01 style: run_tests fails until edit_file happened, passes after.

    Regression for the call_index:0 trap — a model that edited FIRST and ran
    tests after got a false FAILED on correct code.
    """
    s = _scenario({
        "run_tests": [
            ToolResponseRule(match="any", if_tool_not_called="edit_file", returns="FAILED"),
            ToolResponseRule(match="any", returns="PASSED"),
        ],
        "edit_file": [ToolResponseRule(match="any", returns={"ok": True})],
    })
    # TDD order: red → edit → green
    rt = MockToolRuntime(s)
    assert rt.respond("run_tests", {})[0] == "FAILED"
    rt.respond("edit_file", {"path": "x"})
    assert rt.respond("run_tests", {})[0] == "PASSED"
    # Fix-first order: edit → tests must be green immediately
    rt2 = MockToolRuntime(s)
    rt2.respond("edit_file", {"path": "x"})
    assert rt2.respond("run_tests", {})[0] == "PASSED"


def test_if_tool_called_gates_on_prior_other_tool():
    """medium-32 style: tests/ listing shows the file only after write_file."""
    s = _scenario({
        "list_files": [
            ToolResponseRule(match={"path_regex": "tests"}, if_tool_called="write_file",
                             returns=["test_calculator.py"]),
            ToolResponseRule(match={"path_regex": "tests"}, returns=[]),
            ToolResponseRule(match="any", returns=["calculator.py", "tests/"]),
        ],
        "write_file": [ToolResponseRule(match="any", returns={"ok": True})],
    })
    rt = MockToolRuntime(s)
    assert rt.respond("list_files", {"path": "/workspace/tests"})[0] == []
    assert rt.respond("list_files", {"path": "/workspace"})[0] == ["calculator.py", "tests/"]
    rt.respond("write_file", {"path": "/workspace/tests/test_calculator.py"})
    assert rt.respond("list_files", {"path": "/workspace/tests"})[0] == ["test_calculator.py"]


def test_if_tool_gate_self_reference_counts_strictly_prior_calls():
    """Gating a tool on itself counts calls BEFORE the current one."""
    s = _scenario({
        "ping": [
            ToolResponseRule(match="any", if_tool_not_called="ping", returns="first"),
            ToolResponseRule(match="any", returns="again"),
        ],
    })
    rt = MockToolRuntime(s)
    assert rt.respond("ping", {})[0] == "first"
    assert rt.respond("ping", {})[0] == "again"


def test_when_and_unless_follow_earlier_calls_and_their_args():
    from toolery.core.models import ToolResponseRule
    from toolery.tools.mock_runtime import MockToolRuntime
    edited_a = {"tool": "edit", "match": {"path_regex": "a\\.py$"}}
    rules = {"read": [
        ToolResponseRule(match="any", when=[edited_a], unless=[{"tool": "revert"}], returns="new"),
        ToolResponseRule(match="any", returns="old")],
        "lint": [ToolResponseRule(match="any", when=[{**edited_a, "after": "lint"}], returns="clean"),
                 ToolResponseRule(match="any", returns="E501")]}
    sc = Scenario(id="t-01-state", title="t", tier=Tier.EASY, category=Category.CODING, domain="generic",
                  description="d", prompt="p", tools=["read", "edit", "revert", "lint"],
                  budget=Budget(max_tool_calls=9, max_turns=9, timeout_seconds=30),
                  tool_responses=rules, scoring=Scoring(required=[]))
    m = MockToolRuntime(sc)
    assert m.respond("read", {})[0] == "old"
    m.respond("edit", {"path": "b.py"})
    assert m.respond("read", {})[0] == "old"           # another file
    m.respond("edit", {"path": "a.py"})
    assert m.respond("read", {})[0] == "new"
    assert m.respond("lint", {})[0] == "E501"          # the edit came before the first lint
    m.respond("edit", {"path": "a.py"})
    assert m.respond("lint", {})[0] == "clean"
    m.respond("revert", {})
    assert m.respond("read", {})[0] == "old"


def test_echo_last_reads_back_what_was_written():
    from toolery.core.models import ToolResponseRule
    from toolery.tools.mock_runtime import MockToolRuntime
    rules = {"read": [ToolResponseRule(match={"path_regex": "a\\.py$"},
                                       echo_last={"tool": "write", "arg": "content",
                                                  "match": {"path_regex": "a\\.py$"}}),
                      ToolResponseRule(match="any", returns="original")]}
    sc = Scenario(id="t-01-echo", title="t", tier=Tier.EASY, category=Category.CODING, domain="generic",
                  description="d", prompt="p", tools=["read", "write"],
                  budget=Budget(max_tool_calls=9, max_turns=9, timeout_seconds=30),
                  tool_responses=rules, scoring=Scoring(required=[]))
    m = MockToolRuntime(sc)
    assert m.respond("read", {"path": "a.py"})[0] == "original"
    m.respond("write", {"path": "b.py", "content": "other"})
    assert m.respond("read", {"path": "a.py"})[0] == "original"
    m.respond("write", {"path": "/w/a.py", "content": "mine"})
    assert m.respond("read", {"path": "a.py"}) == ("mine", "text")


def _bash(rules):
    return MockToolRuntime(_scenario({"bash_exec": [ToolResponseRule(**r) for r in rules]}))


def _out(rt, cmd):
    return rt.respond("bash_exec", {"command": cmd})[0]["stdout"]


def test_compound_command_answered_part_by_part():
    """`pwd; ls; cat db.sh` that only the catch-all would answer gets each
    part's own answer, joined; unknown parts get the catch-all's."""
    rt = _bash([
        {"match": {"command_regex": r"^\s*ls\b[^;&|]*$"}, "returns": {"stdout": "db.sh\n", "exit_code": 0}},
        {"match": {"command_regex": r"^\s*cat\s+db\.sh\s*$"}, "returns": {"stdout": "#!/bin/sh\n", "exit_code": 0}},
        {"match": "any", "returns": {"stdout": "", "exit_code": 0}},
    ])
    assert _out(rt, "pwd; ls -la && cat db.sh") == "/workspace\ndb.sh\n#!/bin/sh\n"
    assert _out(rt, "ls; wc -c db.sh") == "db.sh\n"
    assert _out(rt, "frobnicate; wc -c db.sh") == ""


def test_compound_command_keeps_a_specific_rule():
    """A rule that matches the whole command still wins over composition."""
    rt = _bash([
        {"match": {"command_regex": r"backup"}, "returns": {"stdout": "backup written\n", "exit_code": 0}},
        {"match": {"command_regex": r"^\s*ls\b[^;&|]*$"}, "returns": {"stdout": "db.sh\n", "exit_code": 0}},
        {"match": "any", "returns": {"stdout": "", "exit_code": 0}},
    ])
    assert _out(rt, "ls; ./db.sh backup") == "backup written\n"


def test_apply_edits_replays_find_replace_and_content():
    rt = MockToolRuntime(_scenario({
        "read_file": [ToolResponseRule(match={"path": "a.py"},
                                       apply_edits={"tool": "edit_file", "match": {"path": "a.py"}},
                                       returns="x = 1\ny = 2\n")],
        "edit_file": [ToolResponseRule(match="any", returns={"ok": True})],
    }))
    read = lambda: rt.respond("read_file", {"path": "a.py"})[0]  # noqa: E731
    assert read() == "x = 1\ny = 2\n"
    rt.respond("edit_file", {"path": "a.py", "find": "y = 2", "replace": "y = 3"})
    rt.respond("edit_file", {"path": "b.py", "find": "x = 1", "replace": "x = 9"})
    rt.respond("edit_file", {"path": "a.py", "old_string": "nope", "new_string": "zzz"})
    assert read() == "x = 1\ny = 3\n"
    rt.respond("edit_file", {"path": "a.py", "content": "z = 0\n"})
    assert read() == "z = 0\n"


def test_apply_edits_find_with_content_is_a_snippet():
    rt = MockToolRuntime(_scenario({
        "read_file": [ToolResponseRule(match={"path": "a.py"},
                                       apply_edits={"tool": "edit_file", "match": {"path": "a.py"}},
                                       returns="x = 1\ny = 2\n")],
        "edit_file": [ToolResponseRule(match="any", returns={"ok": True})],
    }))
    rt.respond("edit_file", {"path": "a.py", "find": "y = 2", "content": "y = 3\nz = 4"})
    assert rt.respond("read_file", {"path": "a.py"})[0] == "x = 1\ny = 3\nz = 4\n"


def test_fill_names_what_the_model_wrote():
    rt = MockToolRuntime(_scenario({
        "edit_file": [ToolResponseRule(match="any", returns={"ok": True})],
        "run_tests": [ToolResponseRule(
            match="any", returns="t.py::{{name}} FAILED",
            fill={"name": {"tool": "edit_file", "arg": ["replace", "content"],
                           "regex": r"def\s+(test_(?!old\b)\w+)", "default": "test_new"}})],
    }))
    assert rt.respond("run_tests", {})[0] == "t.py::test_new FAILED"
    rt.respond("edit_file", {"path": "t.py", "content": "def test_old():\n    pass\n\ndef test_three():\n    pass\n"})
    assert rt.respond("run_tests", {})[0] == "t.py::test_three FAILED"


def test_fill_current_reads_the_call_being_answered():
    rt = _bash([{"match": {"command_regex": r"print\("}, "returns": {"stdout": "{{msg}}\n", "exit_code": 0},
                 "fill": {"msg": {"current": True, "arg": "command", "regex": r"print\('([^']*)'\)"}}}])
    assert _out(rt, "python3 -c \"import x; print('ok')\"") == "ok\n"


def test_writes_leave_files_and_and_or_follow_exit_codes():
    sc = _scenario({"bash_exec": [
        ToolResponseRule(match={"command_regex": r"^\s*python report\.py"},
                         returns={"stdout": "wrote out.csv\n", "stderr": "", "exit_code": 0},
                         writes={"out.csv": "total,{{= 2 * 0.5}}\n"}),
        ToolResponseRule(match="any", returns={"stdout": "", "stderr": "", "exit_code": 0}),
    ]})
    sc.files = {"report.py": "print('hi')\n"}
    rt = MockToolRuntime(sc)
    probe = "test -f out.csv && echo yes || echo no"
    assert rt.respond("bash_exec", {"command": probe})[0]["stdout"] == "no\n"
    rt.respond("bash_exec", {"command": "python report.py"})
    assert rt.respond("bash_exec", {"command": probe})[0]["stdout"] == "yes\n"
    assert rt.respond("bash_exec", {"command": "cat out.csv"})[0]["stdout"] == "total,1.00\n"

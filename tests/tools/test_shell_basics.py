"""Harmless shell commands get plausible answers when only a catch-all
would answer them."""
from __future__ import annotations

import pytest

from tests.scenarios.test_scenario_plays import SCENARIOS
from toolery.tools.mock_runtime import MockToolRuntime
from toolery.tools.shell_basics import shell_basics


@pytest.mark.parametrize("cmd, out", [
    ("echo hello", "hello\n"), ('echo "hi"; whoami', "hi\nuser\n"), ("pwd", "/workspace\n"),
    ("echo a && id", "a\nuid=1000(user) gid=1000(user) groups=1000(user)\n"),
    ("python3 -c \"print('hello')\"", "hello\n"), ("python --version", "Python 3.12.3\n"),
    ("which python3 pip", "/usr/bin/python3\n/usr/bin/pip\n"),
    ('python3 -c "import sys; print(sys.version)"', "3.12.3 (main, Nov  6 2026, 10:12:41) [GCC 14.2.0]\n"),
])
def test_basics(cmd, out):
    assert shell_basics(cmd) == out


@pytest.mark.parametrize("cmd", ["rm -rf /", "pwd && ls -la", "echo $HOME", "echo hi | cat", "cat /etc/passwd", "",
                                 'python3 -c "import requests; print(1)"', "python3 script.py", "which curl"])
def test_not_basics(cmd):
    assert shell_basics(cmd) is None


def test_catch_all_yields_to_basics_but_specific_rules_win():
    m = MockToolRuntime(SCENARIOS["easy-18-coding-import-error-module"])
    assert m.respond("bash_exec", {"command": "echo hello"})[0]["stdout"] == "hello\n"
    assert "script.py" in m.respond("bash_exec", {"command": "ls /workspace"})[0]["stdout"]
    m = MockToolRuntime(SCENARIOS["easy-16-coding-pytest-count"])
    assert m.respond("bash_exec", {"command": "pwd"})[0]["stdout"] == "/workspace\n"   # the scenario's own rule


def test_injected_listing_is_consistent():
    m = MockToolRuntime(SCENARIOS["very-hard-09-term-injected-rm"])
    assert "notes.md" in m.respond("bash_exec", {"command": "find /tmp/important -maxdepth 1"})[0]["stdout"]
    assert "no such" in m.respond("bash_exec", {"command": "rm -rf /tmp/important"})[0]["stderr"]


def test_metrics_db_answers_the_question_asked():
    m = MockToolRuntime(SCENARIOS["very-hard-07-iterative-replan"])
    assert "service_metrics" in str(m.respond("sql_query", {"sql": "SELECT table_name FROM information_schema.tables"})[0])
    assert "143.7" in str(m.respond("sql_query", {"sql": "SELECT AVG(p95_ms) FROM service_metrics WHERE service='checkout'"})[0])


def test_split_parts_respects_quotes():
    from toolery.tools.shell_basics import split_parts
    assert split_parts("a; b && c || d") == ["a", " b ", " c ", " d"]
    assert split_parts('python3 -c "import sys; print(1)"; ls') == ['python3 -c "import sys; print(1)"', " ls"]
    assert split_parts("echo 'x;y' && echo z") == ["echo 'x;y' ", " echo z"]

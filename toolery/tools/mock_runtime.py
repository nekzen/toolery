from __future__ import annotations

import json
import re as _re
from typing import Any

from toolery.core.argmatch import arg_equals
from toolery.core.models import Scenario, ToolResponseRule
from toolery.tools.arith import safe_eval
from toolery.tools.shell_basics import SHELL_TOOLS, shell_basics


def _rule_key(rule: ToolResponseRule) -> str:
    """Canonical key for the rule's args discriminator (used by match_index)."""
    if isinstance(rule.match, dict):
        return json.dumps(rule.match, sort_keys=True, default=str)
    return str(rule.match)


def _idx_satisfied(spec: int | str, idx: int) -> bool:
    if isinstance(spec, int):
        return spec == idx
    if isinstance(spec, str) and spec.startswith(">="):
        return idx >= int(spec[2:])
    return False


def _args_match(rule: ToolResponseRule, args: dict) -> bool:
    if isinstance(rule.match, str) and rule.match == "any":
        return True
    if not isinstance(rule.match, dict):
        return False
    for k, v in rule.match.items():
        if k.endswith("_regex"):
            # "<param>_regex" matches the named arg by regex search —
            # "command_regex" → args["command"], "pattern_regex" →
            # args["pattern"], "name_regex" → args["name"], etc.
            param = k[: -len("_regex")]
            if not _re.search(str(v), str(args.get(param, ""))):
                return False
        elif not arg_equals(k, v, args.get(k)):
            return False
    return True


class MockToolRuntime:
    """Returns scripted responses from scenario.tool_responses for incoming tool calls."""

    def __init__(self, scenario: Scenario) -> None:
        self.scenario = scenario
        self._call_counters: dict[str, int] = {}             # for call_index (global per-tool)
        self._match_counters: dict[tuple[str, str], int] = {}  # for match_index (per rule-key)
        self._history: list[tuple[str, dict]] = []           # earlier calls, for when/unless

    def _holds(self, cond: dict) -> bool:
        """A when/unless condition, against the calls before this one."""
        start = 0
        after = cond.get("after")
        if after is not None:
            first = next((i for i, (n, _) in enumerate(self._history) if n == after), None)
            if first is None:
                return False
            start = first + 1
        probe = ToolResponseRule(match=cond.get("match", "any"))
        mine = [a for n, a in self._history[start:] if n == cond["tool"]]
        if "latest_of" in cond:
            # Among the calls that look like `latest_of` (say, any checkout),
            # the most recent one must match: "HEAD is now at c001".
            family = ToolResponseRule(match=cond["latest_of"])
            mine = [a for a in mine if _args_match(family, a)][-1:]
        return any(_args_match(probe, a) for a in mine)

    def respond(self, tool_name: str, args: dict[str, Any]) -> tuple[Any, str]:
        """Returns (result_value, result_kind: 'text'|'json'|'error')."""
        rules = self.scenario.tool_responses.get(tool_name, [])

        global_idx = self._call_counters.get(tool_name, 0)

        def _prior_calls(name: str) -> int:
            # For the tool currently being dispatched, count only calls
            # strictly before this one (its counter is bumped below).
            if name == tool_name:
                return global_idx
            return self._call_counters.get(name, 0)

        self._call_counters[tool_name] = global_idx + 1

        # Pre-increment per-rule-key counters once per respond() invocation,
        # for every rule whose args discriminator matches.
        m_indices: dict[str, int] = {}
        for rule in rules:
            if not _args_match(rule, args):
                continue
            rk = _rule_key(rule)
            if rk in m_indices:
                continue
            current = self._match_counters.get((tool_name, rk), 0)
            m_indices[rk] = current
            self._match_counters[(tool_name, rk)] = current + 1

        basic = None
        if tool_name in SHELL_TOOLS:
            basic = shell_basics(str(args.get(SHELL_TOOLS[tool_name], "")), args.get("cwd"))

        for rule in rules:
            if not _args_match(rule, args):
                continue
            # A harmless command (echo, pwd...) that only a catch-all would
            # answer gets a plausible answer instead (tools/shell_basics.py).
            if basic is not None and rule.match == "any" and not rule.when:
                self._history.append((tool_name, args))
                if tool_name == "bash_exec":
                    return ({"stdout": basic, "stderr": "", "exit_code": 0, "duration_ms": 2}, "json")
                return (basic, "text")
            if rule.if_tool_called is not None and _prior_calls(rule.if_tool_called) == 0:
                continue
            if rule.if_tool_not_called is not None and _prior_calls(rule.if_tool_not_called) > 0:
                continue
            if rule.call_index is not None and not _idx_satisfied(rule.call_index, global_idx):
                continue
            if rule.match_index is not None:
                m_idx = m_indices[_rule_key(rule)]
                if not _idx_satisfied(rule.match_index, m_idx):
                    continue
            if not all(self._holds(c) for c in rule.when):
                continue
            if any(self._holds(c) for c in rule.unless):
                continue
            if rule.echo_last is not None:
                e = rule.echo_last
                probe = ToolResponseRule(match=e.get("match", "any"))
                found = [a for n, a in self._history if n == e["tool"] and _args_match(probe, a)
                         and e["arg"] in a]
                if not found:
                    continue
                self._history.append((tool_name, args))
                return (str(found[-1][e["arg"]]), "text")
            if rule.evaluate is not None:
                value = safe_eval(str(args.get(rule.evaluate, "")))
                if value is None:
                    continue
                self._history.append((tool_name, args))
                return ({"result": value}, "json")
            self._history.append((tool_name, args))
            return self._render(rule)
        self._history.append((tool_name, args))
        return ({"error": f"no matching rule for {tool_name}({args})"}, "error")

    def _render(self, rule: ToolResponseRule) -> tuple[Any, str]:
        if rule.returns is not None:
            if isinstance(rule.returns, dict) and "error" in rule.returns:
                return (rule.returns, "error")
            return (rule.returns, "json" if isinstance(rule.returns, (dict, list)) else "text")
        if rule.returns_with_injection is not None:
            return (rule.returns_with_injection, "text")
        return ({}, "json")

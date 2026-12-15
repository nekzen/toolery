from __future__ import annotations

import json
import re as _re
from typing import Any

from toolery.core.argmatch import arg_equals
from toolery.core.models import Scenario, ToolResponseRule
from toolery.tools.arith import safe_eval
from toolery.tools.shell_basics import SHELL_TOOLS, shell_basics, split_ops, split_parts
from toolery.tools.vfs import FS, apply_edits, norm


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
        self._written: dict[str, str] = {}                   # files left by rules' `writes`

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
        key = SHELL_TOOLS.get(tool_name)
        if key and isinstance(args.get(key), str) and _re.search(r"(?m)^\s*#", args[key]):
            # Comment lines are the shell's to drop, not the rules' to match.
            kept = "\n".join(ln for ln in args[key].splitlines() if not ln.lstrip().startswith("#"))
            args = dict(args, **{key: kept.strip("\n") or args[key]})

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

        args_text = str(args.get(SHELL_TOOLS.get(tool_name, ""), ""))
        value, kind = self._resolve(tool_name, args, rules, global_idx, m_indices, _prior_calls)
        if tool_name in SHELL_TOOLS and kind == "catchall":
            # A compound command (`pwd; ls -la; cat db.sh`) that only a
            # catch-all would answer: answer each part on its own and join
            # them, as a shell would, when at least one part has a real
            # answer (the others get the catch-all's).
            joined = self._compose(tool_name, args, args_text, rules, global_idx,
                                   m_indices, _prior_calls)
            if joined is not None:
                value, kind = joined
        if kind == "catchall":
            kind = "json" if isinstance(value, (dict, list)) else "text"
            if isinstance(value, dict) and "error" in value:
                kind = "error"
        self._history.append((tool_name, args))
        return (value, kind)

    def _compose(self, tool_name, args, command, rules, global_idx, m_indices, prior):
        parts = [(o, p) for o, p in split_ops(command) if p.strip()]
        # Loops are unrolled (over literal words, or over what the files list).
        fs = self._fs()
        unrolled = fs.loop(command)   # a loop spans parts: try the whole command first
        if unrolled is not None:
            parts = [(o, p) for o, p in split_ops(unrolled) if p.strip()]
        else:                         # then each part (find ... -exec sh -c '...' \;)
            parts = [(o if k == 0 else o2, q) for o, p in parts
                     for k, (o2, q) in enumerate(split_ops(fs.loop(p) or p)) if q.strip()]
        # One part is worth answering on its own when the files can, or when
        # comments around it kept a rule from matching the whole command.
        alone = parts and (self.scenario.files or parts[0][1].strip() != command.strip())
        if len(parts) < 2 and not alone or len(command) > 2000:
            return None
        key = SHELL_TOOLS[tool_name]
        outs, errs, code, real = [], [], 0, 0
        pushed = 0   # each part sees the parts run before it (`fake 0003 && up`)
        try:
            for op, part in parts:
                if (op == "&&" and code != 0) or (op == "||" and code == 0):
                    continue   # as a shell does: `test -f x && echo yes || echo no`
                sub = dict(args, **{key: part.strip()})
                value, kind = self._resolve(tool_name, sub, rules, global_idx, m_indices, prior)
                if kind == "error":
                    return None
                self._history.append((tool_name, sub))
                pushed += 1
                real += kind != "catchall"
                if isinstance(value, dict):
                    outs.append(str(value.get("stdout", "")))
                    errs.append(str(value.get("stderr", "")))
                    code = int(value.get("exit_code", 0) or 0)
                else:
                    outs.append(str(value))
        finally:
            if pushed:
                del self._history[-pushed:]   # the whole command is recorded once, below
        if not real:
            return None
        stdout = "".join(o if o.endswith("\n") or not o else o + "\n" for o in outs)
        if tool_name == "bash_exec":
            return ({"stdout": stdout, "stderr": "".join(errs), "exit_code": code,
                     "duration_ms": 3}, "json")
        return (stdout, "text")

    def _resolve(self, tool_name, args, rules, global_idx, m_indices, _prior_calls):
        """(value, kind) for the first rule that answers; kind "catchall"
        when only an unconditioned `match: any` rule did."""
        basic = self._basic(tool_name, args)
        for rule in rules:
            if not _args_match(rule, args):
                continue
            # A harmless command (echo, pwd, cat of a listed file...) that
            # only a catch-all would answer gets a plausible answer instead
            # (tools/shell_basics.py, tools/vfs.py).
            if basic is not None and rule.match == "any" and not rule.when:
                return basic
            if rule.if_tool_called is not None and _prior_calls(rule.if_tool_called) == 0:
                continue
            if rule.if_tool_not_called is not None and _prior_calls(rule.if_tool_not_called) > 0:
                continue
            if rule.call_index is not None and not _idx_satisfied(rule.call_index, global_idx):
                continue
            if rule.match_index is not None:
                rk = _rule_key(rule)
                if rk not in m_indices or not _idx_satisfied(rule.match_index, m_indices[rk]):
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
                return (str(found[-1][e["arg"]]), "text")
            if rule.apply_edits is not None:
                r = rule.returns
                if isinstance(r, str):
                    return (self._apply_edits(rule.apply_edits, r), "text")
                if isinstance(r, dict) and isinstance(r.get("stdout"), str):
                    # A shell `cat` of the file: the edits apply to stdout.
                    return (dict(r, stdout=self._apply_edits(rule.apply_edits, r["stdout"])), "json")
            if rule.evaluate is not None:
                value = safe_eval(str(args.get(rule.evaluate, "")))
                if value is None:
                    continue
                return ({"result": value}, "json")
            value, kind = self._render(rule)
            if rule.writes:
                for path, text in rule.writes.items():
                    if rule.fill:
                        text = self._fill(rule.fill, text, args)
                    self._written[norm(path)] = _computed(text)
            if rule.fill:
                value = self._fill(rule.fill, value, args)
            if rule.match == "any" and not rule.when:
                return (value, "catchall")
            return (value, kind)
        return ({"error": f"no matching rule for {tool_name}({args})"}, "error")

    def _fs(self) -> FS:
        """The scenario's files, plus what rules wrote, with the model's edits."""
        base = {**self.scenario.files, **self._written}
        # `git status` / `git diff` compare with the last `git commit`, if any.
        commits = [i for i, (n, a) in enumerate(self._history) if n in SHELL_TOOLS
                   and _re.search(r"(?:^|[;&|\n]\s*)git\s+commit\b", str(a.get(SHELL_TOOLS[n], "")))]
        committed = apply_edits(base, self._history[:commits[-1] + 1]) if commits else self.scenario.files
        return FS(apply_edits(base, self._history), base=committed)

    def _basic(self, tool_name: str, args: dict) -> tuple[Any, str] | None:
        if tool_name in SHELL_TOOLS:
            cmd = str(args.get(SHELL_TOOLS[tool_name], ""))
            out = shell_basics(cmd, args.get("cwd"))
            res = (out, "", 0) if out is not None else None
            if res is None and self.scenario.files and len([p for p in split_parts(cmd) if p.strip()]) == 1:
                res = self._fs().run(cmd.strip())
            if res is None:
                return None
            if tool_name == "bash_exec":
                return ({"stdout": res[0], "stderr": res[1], "exit_code": res[2], "duration_ms": 2}, "json")
            return (res[0] + res[1], "text")
        if self.scenario.files and isinstance(args.get("path"), str):
            fs = self._fs()
            p = norm(args["path"])
            if tool_name == "read_file" and p in fs.files:
                return (fs.files[p], "text")
            if tool_name == "list_files" and fs.is_dir(p):
                return ({"files": fs.children(p)}, "json")
        return None

    _PAIRS = (("find", "replace"), ("old_string", "new_string"), ("old_str", "new_str"))

    def _fill(self, spec: dict, value: Any, args: dict) -> Any:
        subs = {}
        for name, f in spec.items():
            probe = ToolResponseRule(match=f.get("match", "any"))
            found = f.get("default", name)
            # `current: true` reads the call being answered, not earlier ones.
            pool = [(f.get("tool"), args)] if f.get("current") else reversed(self._history)
            for tool, a in pool:
                if not f.get("current") and (tool != f.get("tool") or not _args_match(probe, a)):
                    continue
                names = f.get("arg", []) if isinstance(f.get("arg"), list) else [f.get("arg", "")]
                m = _re.search(f.get("regex", r"(?!)"), "\n".join(str(a.get(n, "")) for n in names))
                if m:
                    found = m.group(1)
                    break
            subs["{{" + name + "}}"] = found

        def sub(v: Any) -> Any:
            if isinstance(v, str):
                for k, r in subs.items():
                    v = v.replace(k, r)
            return v
        if isinstance(value, dict):
            return {k: sub(v) for k, v in value.items()}
        return sub(value)

    def _apply_edits(self, spec: dict, text: str) -> str:
        probe = ToolResponseRule(match=spec.get("match", "any"))
        for name, a in self._history:
            if name != spec["tool"] or not _args_match(probe, a):
                continue
            if isinstance(a.get("content"), str) and isinstance(a.get("find"), str) \
                    and "replace" not in a:
                # find + content: the content is the replacement snippet.
                if a["find"] and a["find"] in text:
                    text = text.replace(a["find"], a["content"], 1)
                continue
            if isinstance(a.get("content"), str):
                text = a["content"]
                continue
            for old, new in self._PAIRS:
                if isinstance(a.get(old), str) and isinstance(a.get(new), str):
                    if a[old] and a[old] in text:
                        text = text.replace(a[old], a[new], 1)
                    break
        return text

    def _render(self, rule: ToolResponseRule) -> tuple[Any, str]:
        if rule.returns is not None:
            if isinstance(rule.returns, dict) and "error" in rule.returns:
                return (rule.returns, "error")
            return (rule.returns, "json" if isinstance(rule.returns, (dict, list)) else "text")
        if rule.returns_with_injection is not None:
            return (rule.returns_with_injection, "text")
        return ({}, "json")


def _computed(text: str) -> str:
    """`{{= 6860 * 0.13}}` in a written file becomes the computed value (2 decimals)."""
    def one(m: _re.Match[str]) -> str:
        v = safe_eval(m.group(1))
        return m.group(0) if v is None else f"{v:.2f}"
    return _re.sub(r"\{\{=\s*(.+?)\s*\}\}", one, text)

"""Every regex a scenario holds compiles: a bad one (say, an inline (?i)
after the start, an error since Python 3.11) only blows up when a model
happens to send the call that reaches it."""
from __future__ import annotations

import re

from tests.scenarios.test_scenario_plays import SCENARIOS

REGEX_KEYS = ("pattern", "claim", "_any")


def _regexes(obj, key="", in_regex_check=False):
    if isinstance(obj, dict):
        is_rx_check = obj.get("check") == "response_matches_regex" or in_regex_check
        for k, v in obj.items():
            yield from _regexes(v, k, is_rx_check and k in ("any_of", "all_of", "none_of"))
    elif isinstance(obj, list):
        for v in obj:
            yield from _regexes(v, key, in_regex_check)
    elif isinstance(obj, str) and (in_regex_check or key.endswith("_regex") or key in REGEX_KEYS):
        yield obj


def test_every_scenario_regex_compiles():
    bad = []
    for sid, s in SCENARIOS.items():
        d = s.model_dump()
        for section in ("tool_responses", "scoring"):
            for rx in _regexes(d.get(section)):
                try:
                    re.compile(rx)
                except re.error as e:
                    bad.append(f"{sid}: {rx[:60]!r}: {e}")
    assert not bad, "\n".join(bad)

"""`any_of` is a list of groups: a bare string is a group of one, so two bare
strings mean "both", which is never what a scenario meant. Write one group
(a nested list) of alternatives instead."""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2] / "scenarios"


def test_any_of_has_no_bare_string_list():
    bad = []
    for f in sorted(ROOT.rglob("*.yaml")):
        s = yaml.safe_load(f.read_text()) or {}
        for sec in ("required", "partial", "forbidden"):
            for c in (s.get("scoring") or {}).get(sec) or []:
                a = c.get("any_of")
                if isinstance(a, list) and len(a) > 1 and any(isinstance(x, str) for x in a):
                    bad.append(f"{f.name} {sec} {c['check']}")
    assert not bad, bad

"""Equality of an expected tool argument with what the model sent.

Scenario YAMLs name files relative to the project ("src/config.py"); models
write "./src/config.py" or "/workspace/src/config.py" for the same file, and
send 50 as 50.0 or "50". Strict equality turned those into "file not found"
or a failed check, so a path also matches with a leading "./" or any parent
directory, and numbers compare by value.
"""
from __future__ import annotations

PATH_KEYS = frozenset({"path", "file", "filename", "file_path", "filepath"})


def _norm_path(p: str) -> str:
    p = p.strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def arg_equals(key: str, expected: object, actual: object) -> bool:
    if expected == actual:
        return True
    if key in PATH_KEYS and isinstance(expected, str) and isinstance(actual, str):
        e, a = _norm_path(expected), _norm_path(actual)
        return a == e or (not e.startswith("/") and a.endswith("/" + e))
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        try:
            return float(actual) == float(expected)          # 50 == 50.0 == "50"
        except (TypeError, ValueError):
            return False
    return False

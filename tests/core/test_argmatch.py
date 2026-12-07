import pytest

from toolery.core.argmatch import arg_equals


@pytest.mark.parametrize("key, expected, actual, ok", [
    ("path", "src/config.py", "src/config.py", True),
    ("path", "src/config.py", "./src/config.py", True),
    ("path", "src/config.py", "/workspace/src/config.py", True),
    ("path", "src/config.py", "/workspace/other/src/config.py", True),
    ("path", "src/config.py", "mysrc/config.py", False),
    ("path", "src/config.py", "src/config.pyc", False),
    ("path", "/workspace/notes.md", "notes.md", False),
    ("qty", 50, 50.0, True), ("qty", 50, "50", True), ("qty", 50, 51, False),
    ("side", "buy", "BUY", False),
    ("flag", True, 1, True),
])
def test_arg_equals(key, expected, actual, ok):
    assert arg_equals(key, expected, actual) is ok

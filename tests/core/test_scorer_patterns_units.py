"""A number with its unit glued on still states the number."""
import pytest

from toolery.core.scorer import _pattern_found


@pytest.mark.parametrize("text, pattern, found", [
    ("890ms", "890", True), ("890 ms", "890", True), ("3GB", "3", True), ("710.49", "710", True),
    ("8901", "890", False), ("1890", "890", False), ("890_1", "890", False),
    ("the 890th request", "890", False),
])
def test_number_with_glued_unit(text, pattern, found):
    assert _pattern_found(text, pattern) is found

"""safe_eval: plain arithmetic only."""
from __future__ import annotations

import pytest

from toolery.tools.arith import safe_eval


@pytest.mark.parametrize("expr, value", [
    ("250 * 175.43", 43857.5), ("2^8", 256), ("sqrt(18671107)", 4321.0076),
    ("math.sqrt(2)", 1.4142), ("7*11*1867", 143759), ("(1 + 2) / 4", 0.75), ("-3 ** 2", -9),
])
def test_arithmetic(expr, value):
    assert safe_eval(expr) == value


@pytest.mark.parametrize("expr", ["__import__('os')", "1/0", "9**99999", "marie curie", "", "x + 1",
                                  "open('f')", "(1).__class__"])
def test_not_arithmetic(expr):
    assert safe_eval(expr) is None

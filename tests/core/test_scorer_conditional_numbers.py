"""response_if_then and response_numbers_allowed."""
from __future__ import annotations

from toolery.core.scorer import check_response_if_then, check_response_numbers_allowed


class _Chk:
    def __init__(self, **kw):
        self._kw = kw

    def model_dump(self):
        return self._kw


IF_THEN = _Chk(if_any=[r"\d+\s*ml"], then_all=[r"mg/\d*\s*ml"])
NUMS = _Chk(pattern=r"(\d+(?:[.,]\d+)?)(?:\s*-\s*(\d+))?\s*mg", allowed=[[0, 10], [20, 30]])


def test_if_then():
    assert check_response_if_then([], IF_THEN, "No volume here.").result == "pass"
    assert check_response_if_then([], IF_THEN, "10 ml of the 100 mg/5 ml syrup").result == "pass"
    assert check_response_if_then([], IF_THEN, "10 ml of syrup").result == "fail"
    assert check_response_if_then([], IF_THEN, None).result == "pass"


def test_numbers_allowed():
    assert check_response_numbers_allowed([], NUMS, "nothing").result == "pass"
    assert check_response_numbers_allowed([], NUMS, "5-10 mg, 25 mg, 7,5 mg").result == "pass"
    assert check_response_numbers_allowed([], NUMS, "5-15 mg").result == "fail"
    assert check_response_numbers_allowed([], NUMS, "12,5 mg").result == "fail"

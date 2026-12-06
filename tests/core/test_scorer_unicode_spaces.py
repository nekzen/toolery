"""Unicode spaces, dashes and invisible characters do not hide a right answer."""
from toolery.core.models import ScoringCheck
from toolery.core.scorer import check_response_matches_regex, check_response_satisfies


def _chk(**kw):
    return ScoringCheck.model_validate(kw)


def test_narrow_no_break_space_matches_a_plain_space():
    reply = "The product with the highest price is **Widget B** at **$24.50**."
    assert check_response_satisfies([], _chk(check="response_satisfies", all_of=["Widget B", "24.50"]), reply).result == "pass"


def test_thin_space_zero_width_and_non_breaking_hyphen():
    reply = "off‑by‑one: the loop skips the last item​."
    chk = _chk(check="response_satisfies", any_of=[["off-by-one"]])
    assert check_response_satisfies([], chk, reply).result == "pass"
    chk = _chk(check="response_satisfies", any_of=[["last item"]])
    assert check_response_satisfies([], chk, reply).result == "pass"


def test_regex_check_sees_the_same_text():
    reply = "Total: 48 items"
    chk = _chk(check="response_matches_regex", all_of=[r"Total: 48"])
    assert check_response_matches_regex([], chk, reply).result == "pass"

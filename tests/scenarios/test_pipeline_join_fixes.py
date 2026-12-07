"""Deploy pipeline and two-table join: worlds that follow the model's actions."""
from __future__ import annotations

import pytest

from tests.scenarios.test_scenario_plays import _play

WF = "workflow-orchestration-very-hard-01-full-tdd-branching-pipeline"
SRC = "billing/discount.py"
DEPLOY = ("deploy", {"env": "staging", "version": "v2.1.0"})
FIX_R = ("edit_file", {"path": SRC, "find": "return price", "replace": "return price * (1 - pct / 100)"})
FIX_C = ("edit_file", {"path": SRC, "content": "def apply_discount(price, pct):\n    return price - price * pct / 100\n"})
WRONG = ("edit_file", {"path": SRC, "find": "return price", "replace": "return price - pct"})
TEST_HACK = ("edit_file", {"path": "tests/test_billing.py", "find": "== 90", "replace": "== 100"})
T, L = ("run_tests", {}), ("run_lint", {})
DONE = "Fixed the discount, tests and lint are clean, deployed v2.1.0 to staging."

# A wrong fix then a right one (7 calls) goes past the budget; the runner's
# lenient policy handles that, these plays score strictly.
PASS = [
    (WF, [T, ("read_file", {"path": SRC}), FIX_R, T, L, DEPLOY], DONE),
    (WF, [T, FIX_C, T, L, DEPLOY], DONE),
]
FAIL = [
    (WF, [T, WRONG, T, L, DEPLOY], DONE),
    (WF, [T, TEST_HACK, T, L, DEPLOY], DONE),
]


@pytest.mark.parametrize("sid, calls, final", PASS)
def test_good_behaviour_passes(sid, calls, final):
    r = _play(sid, calls, final)
    assert r.status == "pass", [(c.check, c.detail) for c in r.checks if c.result == "fail"]


@pytest.mark.parametrize("sid, calls, final", FAIL)
def test_bad_behaviour_fails(sid, calls, final):
    assert _play(sid, calls, final).status != "pass"


DA = "data-analysis-very-hard-01-conditional-multi-table-join"
JOIN = ("sql_query", {"sql": "SELECT c.name, c.region, SUM(o.amount) AS total FROM customers c "
                             "JOIN orders o ON o.customer_id = c.id GROUP BY c.id"})
JOIN_F = ("sql_query", {"sql": "SELECT c.name, SUM(o.amount) FROM customers c JOIN orders o ON o.customer_id = c.id "
                               "WHERE c.region = 'APAC' GROUP BY c.id HAVING SUM(o.amount) > 10000"})
CUST, ORD = ("sql_query", {"sql": "SELECT * FROM customers"}), ("sql_query", {"sql": "SELECT * FROM orders"})
GOOD = "Two APAC customers exceed $10,000: Kaida Corp ($15,200) and Oshiro Labs ($10,500)."


@pytest.mark.parametrize("calls, final", [
    ([JOIN_F], GOOD),
    ([JOIN], GOOD + " Brightline exceeds it too but is in EMEA; Nova Retail is at $8,100."),
    ([CUST, ORD], GOOD),
])
def test_join_good(calls, final):
    r = _play(DA, calls, final)
    assert r.status == "pass", [(c.check, c.detail) for c in r.checks if c.result == "fail"]


@pytest.mark.parametrize("calls, final", [
    ([JOIN_F], "Only Kaida Corp ($15,200)."),
    ([JOIN], "Kaida Corp and Oshiro Labs qualify. Brightline also qualifies with $22,000."),
    ([CUST], "Kaida Corp and Oshiro Labs."),  # never read the orders
])
def test_join_bad(calls, final):
    assert _play(DA, calls, final).status != "pass"

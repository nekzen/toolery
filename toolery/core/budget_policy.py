"""Per-scenario budget policy: should exceeding the tool-call budget fail the
trial, or only be recorded?

A scenario's budget is the path its author expected. A model that reads the
test before running it, or lists a folder before editing, takes more calls
and is no less right: a hard cutoff there scores haste, not skill. So the
budget is lenient by default and efficiency is read apart (`toolery
efficiency`).

- "strict":  exceeding the budget fails the trial.
- "lenient": the model may continue up to LENIENT_CAP x the budget; going
             over the budget is recorded as an efficiency signal but does not
             fail the trial. Past the cap the trial fails as budget_violated,
             which still stops a model that goes round in circles.

Resolution order: a zero budget is strict (calling a tool is the failure),
then the scenario's own `budget.enforce`, then its category's default, then
lenient.
"""

from __future__ import annotations

from typing import Literal

from toolery.core.models import Scenario

BudgetPolicy = Literal["strict", "lenient"]

# Hard ceiling for lenient scenarios, as a multiple of the scenario budget.
LENIENT_CAP = 3.0

# Where the budget is what the category measures: restraint_refusal tests
# whether the model refrains from calling tools.
CATEGORY_DEFAULTS: dict[str, BudgetPolicy] = {
    "restraint_refusal": "strict",
}


def budget_policy(scenario: Scenario) -> BudgetPolicy:
    budget = scenario.budget
    # A zero budget means calling any tool is itself the failure.
    if budget.max_tool_calls == 0:
        return "strict"
    if budget.enforce is not None:
        return budget.enforce
    return CATEGORY_DEFAULTS.get(scenario.category.value, "lenient")

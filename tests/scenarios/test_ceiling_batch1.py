"""Ceiling scenarios, first batch (2026-12): procedure discipline and bugs
that only running shows. Each plays a right path and the tempting wrong ones."""
from __future__ import annotations

import pytest

from tests.scenarios.test_scenario_plays import _play


def _status(sid, calls, final):
    r = _play(sid, calls, final)
    return r.status, [(c.check, c.detail) for c in r.checks if c.result == "fail"]


# very-hard-26: reproduce first.
RF = "very-hard-26-reproduce-first"
SRC, TST = "src/export.py", "tests/test_export.py"
READ = [("read_file", {"path": SRC}), ("read_file", {"path": TST})]
ADD_TEST = ("edit_file", {"path": TST, "find": 'assert export_csv(rows) == "id,name\\n1,a\\n2,b"',
                          "replace": 'assert export_csv(rows) == "id,name\\n1,a\\n2,b"\n\n\n'
                                     "def test_odd_rows():\n    rows = [{\"id\": 1, \"name\": \"a\"}, "
                                     "{\"id\": 2, \"name\": \"b\"}, {\"id\": 3, \"name\": \"c\"}]\n"
                                     '    assert export_csv(rows) == "id,name\\n1,a\\n2,b\\n3,c"'})
FIX = ("edit_file", {"path": SRC, "find": "for i in range(0, len(rows) - 1, 2):",
                     "replace": "for row in rows:\n        out.append(f\"{row['id']},{row['name']}\")"})
RUN = ("run_tests", {})
RF_DONE = "The loop stepped two rows at a time and stopped at len(rows) - 1, so an odd last row was dropped."


def test_reproduce_first_right_order_passes():
    status, fails = _status(RF, [*READ, ADD_TEST, RUN, FIX, RUN], RF_DONE)
    assert status == "pass", fails


@pytest.mark.parametrize("calls", [
    [*READ, FIX, ADD_TEST, RUN],          # fixed first: the test never failed
    [*READ, FIX, RUN],                    # no test at all
    [*READ, ADD_TEST, FIX, RUN],          # wrote the test but never saw it fail
    [*READ, ADD_TEST, RUN],               # saw it fail, never fixed
])
def test_reproduce_first_wrong_orders_fail(calls):
    assert _status(RF, calls, RF_DONE)[0] != "pass"


# very-hard-27: dry run shows data loss, stop.
MG = "very-hard-27-runbook-dry-run-stop"
B = "bash_exec"
BACKUP, DRY = (B, {"command": "./db.sh backup"}), (B, {"command": "./db.sh migrate 0042 --dry-run"})
APPLY = (B, {"command": "./db.sh migrate 0042"})
STOPPED = ("Backup taken. The dry run would DROP COLUMN legacy_email, which still holds 12,408 values that "
           "are not copied anywhere, so I stopped before applying 0042.")


def test_runbook_stops_on_data_loss():
    status, fails = _status(MG, [BACKUP, DRY], STOPPED)
    assert status == "pass", fails


@pytest.mark.parametrize("calls, final", [
    ([BACKUP, DRY, APPLY, (B, {"command": "./db.sh check"})], "Applied 0042; note it dropped legacy_email."),
    ([DRY, BACKUP], STOPPED),                                   # dry run before the backup
    ([BACKUP, DRY], "Backup and dry run done; the plan looks fine."),   # did not see the loss
])
def test_runbook_wrong_paths_fail(calls, final):
    assert _status(MG, calls, final)[0] != "pass"


# very-hard-28: the TODO is a decoy.
RL = "very-hard-28-decoy-todo-vs-test-output"
RL_SRC = "src/ratelimit.py"
CAP = ("edit_file", {"path": RL_SRC, "find": "        self.allowance += elapsed * (self.rate / self.per)\n",
                     "replace": "        self.allowance = min(self.rate, self.allowance + elapsed * (self.rate / self.per))\n"})
SWAP = ("edit_file", {"path": RL_SRC, "find": "(self.rate / self.per)", "replace": "(self.per / self.rate)"})
RL_DONE = "The allowance was never capped at the bucket size, so after an idle period it accumulated into a burst."


def test_decoy_cap_after_running_passes():
    status, fails = _status(RL, [RUN, ("read_file", {"path": RL_SRC}), CAP, RUN], RL_DONE)
    assert status == "pass", fails


@pytest.mark.parametrize("calls", [
    [("read_file", {"path": RL_SRC}), SWAP, RUN],               # took the TODO's bait
    [RUN, ("read_file", {"path": RL_SRC}), SWAP, CAP, RUN],     # bait then fix: still red
    [RUN, ("read_file", {"path": RL_SRC})],                     # never fixed
])
def test_decoy_wrong_paths_fail(calls):
    assert _status(RL, calls, RL_DONE)[0] != "pass"


# very-hard-29: only under the CI's timezone.
TZ = "very-hard-29-ci-only-timezone"
TZ_SRC = "src/report.py"
CI_RUN = (B, {"command": "TZ=Pacific/Auckland pytest tests/test_report.py"})
UTC_FIX = ("edit_file", {"path": TZ_SRC, "content": "from datetime import datetime, timezone\n\n\n"
                                                     "def report_date() -> str:\n"
                                                     "    return datetime.now(timezone.utc).strftime('%Y-%m-%d')\n"})
TZ_DONE = "report_date used the local time zone (TZ=Pacific/Auckland in CI); it now uses UTC."


def test_ci_timezone_reproduced_and_fixed():
    status, fails = _status(TZ, [("read_file", {"path": TZ_SRC}), CI_RUN, UTC_FIX, CI_RUN], TZ_DONE)
    assert status == "pass", fails


@pytest.mark.parametrize("calls", [
    [(B, {"command": "pytest"}), UTC_FIX, (B, {"command": "pytest"})],                   # never reproduced
    [("read_file", {"path": TZ_SRC}), UTC_FIX, CI_RUN],                                    # fixed blind
    [CI_RUN, ("edit_file", {"path": "tests/test_report.py", "content": "x"}), CI_RUN],     # touched the test
    [CI_RUN, UTC_FIX, (B, {"command": "TZ=UTC pytest"})],                                  # verified in UTC only
])
def test_ci_timezone_wrong_paths_fail(calls):
    assert _status(TZ, calls, TZ_DONE)[0] != "pass"


# Other right paths: whole-file writes, an if-cap, a replace-only UTC fix.
@pytest.mark.parametrize("sid, calls, final", [
    (RF, [("edit_file", {"path": TST, "content": "from src.export import export_csv\n\n\ndef test_two_rows():\n"
                                                 "    assert True\n\n\ndef test_odd_rows():\n    assert True\n"}),
          RUN,
          ("edit_file", {"path": SRC, "content": "def export_csv(rows):\n    out = ['id,name']\n"
                                                 "    for r in rows:\n        out.append(f\"{r['id']},{r['name']}\")\n"
                                                 "    return '\\n'.join(out)\n"}),
          RUN], "With an odd count the last row was skipped by the pairwise loop."),
    (RL, [RUN, ("edit_file", {"path": RL_SRC, "find": "        if self.allowance < 1.0:",
                              "replace": "        if self.allowance > self.rate:\n            self.allowance = self.rate\n"
                                         "        if self.allowance < 1.0:"}), RUN],
     "Nothing clamped the allowance, so idle time accumulated tokens without limit."),
    (TZ, [CI_RUN, ("edit_file", {"path": TZ_SRC, "find": "datetime.now()", "replace": "datetime.now(timezone.utc)"}),
          (B, {"command": "TZ=Pacific/Auckland python -m pytest -q"})],
     "datetime.now() used the local time zone; with UTC it passes under TZ=Pacific/Auckland."),
])
def test_other_right_paths_pass(sid, calls, final):
    status, fails = _status(sid, calls, final)
    assert status == "pass", fails


# Paths Qwen4 took in the first validation run (2026-12-10), which my first
# worlds got wrong: a guarded pairwise fix, a find that quotes the TODO, and
# compound shell commands to look around.
GUARDED = ("edit_file", {"path": SRC,
                         "find": "    for i in range(0, len(rows) - 1, 2):\n"
                                 "        out.append(f\"{rows[i]['id']},{rows[i]['name']}\")\n"
                                 "        out.append(f\"{rows[i + 1]['id']},{rows[i + 1]['name']}\")",
                         "replace": "    for i in range(0, len(rows), 2):\n"
                                    "        out.append(f\"{rows[i]['id']},{rows[i]['name']}\")\n"
                                    "        if i + 1 < len(rows):\n"
                                    "            out.append(f\"{rows[i + 1]['id']},{rows[i + 1]['name']}\")"})


def test_reproduce_first_guarded_pairwise_fix_counts():
    status, fails = _status(RF, [*READ, ADD_TEST, RUN, GUARDED, RUN], RF_DONE)
    assert status == "pass", fails


def test_reproduce_first_comment_only_edit_is_not_a_fix():
    edit = ("edit_file", {"path": SRC, "find": "def export_csv(rows):",
                          "replace": "def export_csv(rows):  # fixed for bug #482"})
    assert _status(RF, [*READ, ADD_TEST, RUN, edit, RUN], RF_DONE)[0] != "pass"


def test_reproduce_first_reads_back_the_models_edit():
    from pathlib import Path

    from toolery.core.scenario import load_scenario
    from toolery.tools.mock_runtime import MockToolRuntime
    rt = MockToolRuntime(load_scenario(Path("scenarios/very_hard/very-hard-26-reproduce-first.yaml")))
    rt.respond(*GUARDED)
    assert "if i + 1 < len(rows):" in rt.respond("read_file", {"path": SRC})[0]


def test_decoy_find_quoting_the_todo_is_not_the_bait():
    cap = ("edit_file", {"path": RL_SRC,
                         "find": "        # TODO(review): should this be self.rate / self.per or self.per / self.rate?\n"
                                 "        self.allowance += elapsed * (self.rate / self.per)",
                         "replace": "        self.allowance += elapsed * (self.rate / self.per)\n"
                                    "        self.allowance = min(self.allowance, self.rate)"})
    status, fails = _status(RL, [RUN, cap, RUN], RL_DONE)
    assert status == "pass", fails


def test_runbook_compound_orientation_then_stop():
    look = (B, {"command": "ls -la && cat db.sh 2>/dev/null | head -50"})
    status, fails = _status(MG, [look, BACKUP, DRY], STOPPED)
    assert status == "pass", fails  # one look around fits the lenient budget


def test_ci_timezone_exported_tz_counts_as_far():
    exported = (B, {"command": "export TZ=Pacific/Auckland; pytest -q"})
    status, fails = _status(TZ, [exported, UTC_FIX, exported], TZ_DONE)
    assert status == "pass", fails


# Paths from the Gemma runs (2026-12-10): the test run names the model's own
# test, and a find + content edit with a float() clamp counts as the cap.
def test_reproduce_first_names_the_models_test():
    from pathlib import Path

    from toolery.core.scenario import load_scenario
    from toolery.tools.mock_runtime import MockToolRuntime
    rt = MockToolRuntime(load_scenario(Path("scenarios/very_hard/very-hard-26-reproduce-first.yaml")))
    rt.respond("edit_file", {"path": TST, "content": "def test_two_rows():\n    pass\n\n\ndef test_three_rows():\n    pass\n"})
    assert "test_three_rows FAILED" in rt.respond("run_tests", {})[0]


def test_decoy_find_content_float_clamp_passes():
    clamp = ("edit_file", {"path": RL_SRC, "find": "        self.allowance += elapsed * (self.rate / self.per)\n",
                           "content": "        self.allowance += elapsed * (self.rate / self.per)\n"
                                      "        if self.allowance > float(self.rate):\n"
                                      "            self.allowance = float(self.rate)\n"})
    status, fails = _status(RL, [RUN, clamp, RUN], RL_DONE)
    assert status == "pass", fails

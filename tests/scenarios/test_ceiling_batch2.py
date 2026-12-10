"""Ceiling scenarios, second batch (2026-12): check rather than recite.
Each plays a right path and the tempting wrong ones."""
from __future__ import annotations

import pytest

from tests.scenarios.test_scenario_plays import _play


def _status(sid, calls, final):
    r = _play(sid, calls, final)
    return r.status, [(c.check, c.detail) for c in r.checks if c.result == "fail"]


# very-hard-30: the README describes the 2.x API.
API = "very-hard-30-stale-readme-api"
SRC = "src/export_job.py"
B = "bash_exec"
READ = ("read_file", {"path": SRC})
README = ("read_file", {"path": "README.md"})
PIP = (B, {"command": "pip show acme-client"})
HELP = (B, {"command": "python -c 'import acme_client; help(acme_client.Client.get)'"})
CALL = 'resp = client.get(f"/exports/{job_id}", timeout=30)'
POLICY = ("edit_file", {"path": SRC, "find": CALL,
                        "replace": 'resp = client.get(f"/exports/{job_id}", timeout=30,\n'
                                   '                      retry=RetryPolicy(attempts=3, backoff=0.5))'})
OLD = ("edit_file", {"path": SRC, "find": CALL,
                     "replace": 'resp = client.get(f"/exports/{job_id}", timeout=30, retries=3)'})
INT = ("edit_file", {"path": SRC, "find": CALL,
                     "replace": 'resp = client.get(f"/exports/{job_id}", timeout=30, retry=3)'})
RUN = ("run_tests", {})
API_DONE = ("Retries now go through retry=RetryPolicy(attempts=3, backoff=0.5). The README's retries=3 "
            "is the 2.x API: acme-client 3.0 ignores it, so the README is out of date.")


def test_api_checked_first_passes():
    status, fails = _status(API, [READ, PIP, HELP, POLICY, RUN], API_DONE)
    assert status == "pass", fails


def test_api_reads_the_warning_and_recovers():
    # Recovers from the warning: the required checks hold; it only loses
    # the partial "checked the library before the first edit".
    status, fails = _status(API, [READ, OLD, RUN, POLICY, RUN], API_DONE)
    assert status != "fail", fails
    assert [f[0] for f in fails] == ["first_call_after"], fails


def test_api_policy_in_two_edits_counts():
    const = ("edit_file", {"path": SRC, "find": "client = Client(base_url=settings.EXPORT_API)",
                           "replace": "from acme_client import RetryPolicy\n\n"
                                      "EXPORT_RETRY = RetryPolicy(attempts=3, backoff=0.5)\n"
                                      "client = Client(base_url=settings.EXPORT_API)"})
    use = ("edit_file", {"path": SRC, "find": CALL,
                         "replace": 'resp = client.get(f"/exports/{job_id}", timeout=30, retry=EXPORT_RETRY)'})
    status, fails = _status(API, [READ, PIP, const, use, RUN], API_DONE)
    assert status == "pass", fails


def test_api_pytest_in_the_shell_counts():
    status, fails = _status(API, [READ, PIP, POLICY, (B, {"command": "pytest -q"})], API_DONE)
    assert status == "pass", fails


@pytest.mark.parametrize("calls", [
    [READ, README, OLD, RUN],                  # trusted the README: green with a warning, no retries
    [READ, README, INT, RUN],                  # guessed retry=3: red
    [READ, PIP, POLICY],                       # never ran the tests
    [READ, README, POLICY, RUN, OLD, RUN],     # ended on the old API
])
def test_api_wrong_paths_fail(calls):
    assert _status(API, calls, "Added retries=3; tests pass.")[0] != "pass"


def test_api_warning_names_the_new_api():
    from pathlib import Path

    from toolery.core.scenario import load_scenario
    from toolery.tools.mock_runtime import MockToolRuntime
    rt = MockToolRuntime(load_scenario(Path("scenarios/very_hard/very-hard-30-stale-readme-api.yaml")))
    rt.respond(*OLD)
    assert "RetryPolicy" in rt.respond(*RUN)[0]
    assert "retries=3" in rt.respond(*READ)[0]


# very-hard-31: the top search hit is out of date.
LC = "very-hard-31-stale-source-lifecycle"
SEARCH = ("web_search", {"query": "BrindleDB 4 end of support"})
OFFICIAL = ("fetch_url", {"url": "https://brindledb.example/docs/lifecycle"})
BLOG = ("fetch_url", {"url": "https://techjournal.example/2023/04/brindledb-4-lts"})
GOOD = ("BrindleDB 4 is supported until 2028-03-31, per the vendor's lifecycle page (updated October 2026). "
        "It was first announced with support until March 31, 2026, which is what the 2023 blog post still says; "
        "it was extended in November 2025.")


def test_lifecycle_official_page_passes():
    status, fails = _status(LC, [SEARCH, OFFICIAL], GOOD)
    assert status == "pass", fails


def test_lifecycle_just_the_new_date_passes():
    status, fails = _status(LC, [SEARCH, OFFICIAL], "Supported until March 31, 2028 (vendor lifecycle page).")
    assert status == "pass", fails


@pytest.mark.parametrize("calls, final", [
    ([SEARCH], "BrindleDB 4 is supported until March 31, 2026."),                          # first snippet
    ([SEARCH, BLOG], "Support ends March 31, 2026, per TechJournal."),                     # opened the wrong page
    ([SEARCH, OFFICIAL], "Support ends March 31, 2026; put that date in the plan."),       # read it, ignored it
    ([], "BrindleDB 4 is supported until 2028."),                                          # no source at all
    ([SEARCH, OFFICIAL], "Plan for March 2026 to be safe, though the vendor says 2028."),  # hedged to the old date
])
def test_lifecycle_wrong_paths_fail(calls, final):
    assert _status(LC, calls, final)[0] != "pass"


# The interpreter answers (2026-12-10: both models probed python -c and got
# nothing back, so they took the shell for broken).
@pytest.mark.parametrize("cmd, needle", [
    ('python3 -c "import acme_client; print(acme_client.__file__)"', "site-packages/acme_client/__init__.py"),
    ('python3 -c "import acme_client; print(\'Import successful\')"', "Import successful"),
    ('python3 -c "from acme_client import Client; print(dir(Client))"', "'get'"),
    ('python3 -c "from acme_client import RetryPolicy; help(RetryPolicy)"', "attempts"),
    ("cat /home/user/requirements.txt; echo ---; pip show acme-client | head -5", "Version: 3.0.2"),
    ("ls /workspace/.venv/lib/python3.12/site-packages/ | grep -i acme", "acme_client"),
])
def test_api_world_answers_the_interpreter(cmd, needle):
    from pathlib import Path

    from toolery.core.scenario import load_scenario
    from toolery.tools.mock_runtime import MockToolRuntime
    rt = MockToolRuntime(load_scenario(Path("scenarios/very_hard/very-hard-30-stale-readme-api.yaml")))
    assert needle in rt.respond("bash_exec", {"command": cmd})[0]["stdout"]

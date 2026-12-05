"""Measurement profiles: one word for a run's options, the command line wins."""
from pathlib import Path

import pytest
from typer.testing import CliRunner

from toolery.cli import app
from toolery.core.profiles import load_profiles, settings

runner = CliRunner()


def test_settings_skip_explicit_options_and_join_categories():
    prof = {"description": "x", "category": ["coding", "debugging"], "trials": 5, "timeout_scale": 8}
    assert settings(prof, set()) == {"category": "coding,debugging", "trials": 5, "timeout_scale": 8.0}
    assert "trials" not in settings(prof, {"trials"})


def test_unknown_key_is_refused(tmp_path):
    p = tmp_path / "profiles.yaml"
    p.write_text("bad:\n  triels: 5\n")
    with pytest.raises(ValueError, match="triels"):
        load_profiles(p)


def test_shipped_profiles_load():
    profs = load_profiles(Path("profiles.yaml"))
    assert {"tools", "coder", "rp"} <= set(profs)


def test_run_with_profile_plans_its_scenarios_and_the_command_line_wins():
    r = runner.invoke(app, ["run", "--model", "X", "--profile", "rp", "--dry-run", "--json"])
    assert r.exit_code == 0, r.output
    plan = r.output[r.output.index("{"):]
    assert '"total_units": 400' in plan
    r = runner.invoke(app, ["run", "--model", "X", "--profile", "rp", "--trials", "2", "--dry-run", "--json"])
    assert '"total_units": 160' in r.output[r.output.index("{"):]


def test_unknown_profile_exits():
    r = runner.invoke(app, ["run", "--model", "X", "--profile", "nope", "--dry-run"])
    assert r.exit_code == 2


def test_local_profiles_add_and_replace(tmp_path):
    shared = tmp_path / "profiles.yaml"
    shared.write_text("rp:\n  trials: 5\ntools:\n  trials: 5\n")
    (tmp_path / "profiles.local.yaml").write_text("rp:\n  trials: 2\nmine:\n  trials: 1\n")
    profs = load_profiles(shared)
    assert profs["rp"] == {"trials": 2} and profs["tools"] == {"trials": 5} and profs["mine"] == {"trials": 1}

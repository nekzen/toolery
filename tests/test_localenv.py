"""toolery.env: the server address and the key, read once."""
import json

from typer.testing import CliRunner

from toolery.cli import app
from toolery.core.localenv import load


def test_include_expansion_and_environment_wins(tmp_path, monkeypatch):
    secrets = tmp_path / "secrets.env"
    secrets.write_text("export MY_SERVER_KEY='abc123'\n# comment\nNOT A LINE\n")
    env = tmp_path / "toolery.env"
    env.write_text(f"include {secrets}\nTOOLERY_BASE_URL=http://server:8000\nOPENAI_API_KEY=$MY_SERVER_KEY\n"
                   "TOOLERY_X=${TOOLERY_BASE_URL}/v1\n")
    for k in ("MY_SERVER_KEY", "TOOLERY_BASE_URL", "OPENAI_API_KEY", "TOOLERY_X"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TOOLERY_BASE_URL", "http://already:1")
    set_now = load(env)
    import os
    assert os.environ["OPENAI_API_KEY"] == "abc123"
    assert os.environ["TOOLERY_BASE_URL"] == "http://already:1"      # the environment wins
    assert "TOOLERY_BASE_URL" not in set_now
    assert os.environ["TOOLERY_X"] == "http://already:1/v1"


def test_missing_file_is_fine(tmp_path):
    assert load(tmp_path / "nope.env") == {}


def test_run_uses_toolery_base_url_unless_given(monkeypatch):
    monkeypatch.setenv("TOOLERY_BASE_URL", "http://server:8000")
    r = CliRunner().invoke(app, ["run", "--model", "X", "--profile", "rp", "--dry-run", "--json"])
    assert json.loads(r.output[r.output.index("{"):])["base_url"] == "http://server:8000"
    r = CliRunner().invoke(app, ["run", "--model", "X", "--profile", "rp", "--base-url", "http://other:1",
                                 "--dry-run", "--json"])
    assert json.loads(r.output[r.output.index("{"):])["base_url"] == "http://other:1"

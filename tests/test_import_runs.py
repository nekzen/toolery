"""import-runs: another machine's runs come in, runs already here stay as they are."""
from typer.testing import CliRunner

from tests.rankings.test_latest import _seed
from toolery.cli import app
from toolery.core.store import Store


def test_import_new_runs_and_their_traces(tmp_path, monkeypatch):
    src, dst = tmp_path / "dixie", tmp_path / "crux"
    s_store, d_store = Store(src / "runs.db"), Store(dst / "runs.db")
    src.mkdir(exist_ok=True)
    dst.mkdir(exist_ok=True)
    s_store.init_schema()
    d_store.init_schema()
    _seed(s_store, "shared", "m", "2026-01-01", [("a", "coding", True)])
    _seed(s_store, "only-there", "q", "2026-01-02", [("a", "coding", False), ("b", "coding", True)])
    _seed(d_store, "shared", "m", "2026-01-01", [("a", "coding", False)])
    (src / "runs" / "only-there" / "traces").mkdir(parents=True)
    (src / "runs" / "only-there" / "traces" / "t.json").write_text("{}")
    monkeypatch.setenv("TOOLERY_RESULTS_DIR", str(dst))

    r = CliRunner().invoke(app, ["import-runs", str(src), "--dry-run"])
    assert r.exit_code == 0 and "Would import 1 run(s)" in r.output
    assert d_store.fetch_run("only-there") is None

    r = CliRunner().invoke(app, ["import-runs", str(src)])
    assert r.exit_code == 0, r.output
    assert len(d_store.fetch_results_for_run("only-there")) == 2
    assert (dst / "runs" / "only-there" / "traces" / "t.json").exists()
    shared = d_store.fetch_results_for_run("shared")
    assert len(shared) == 1 and shared[0]["status"] == "fail"      # untouched
    r = CliRunner().invoke(app, ["import-runs", str(src)])
    assert "Imported 0 run(s)" in r.output

from pathlib import Path

import pytest


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"


@pytest.fixture
def tmp_results_dir(tmp_path) -> Path:
    d = tmp_path / "results"
    d.mkdir()
    return d


@pytest.fixture(autouse=True)
def _no_model_probe(request, monkeypatch):
    """`toolery run` asks the server for one token before starting; tests that
    drive the CLI have no server. tests/test_check_model.py tests the probe."""
    if request.module.__name__.endswith("test_check_model"):
        return
    monkeypatch.setattr("toolery.core.server_info.check_model", lambda *a, **k: {"ok": True})

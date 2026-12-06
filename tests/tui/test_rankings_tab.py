"""Rankings: each model's latest run on a profile; mark two, compare."""
from __future__ import annotations

import pytest
from textual.app import App, ComposeResult
from textual.widgets import DataTable

from tests.rankings.test_latest import _seed
from toolery.core.store import Store
from toolery.tui.compare_screen import CompareScreen
from toolery.tui.rankings_tab import CATEGORY_LABELS, LEGEND, RankingsTab


class _Host(App):
    def compose(self) -> ComposeResult:
        yield RankingsTab(id="rankings-tab")


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOLERY_RESULTS_DIR", str(tmp_path))
    store = Store(tmp_path / "runs.db")
    store.init_schema()
    _seed(store, "r1", "alpha", "2026-01-01", [("a", "coding", True), ("b", "coding", True)])
    _seed(store, "r2", "beta", "2026-01-02", [("a", "coding", True), ("b", "coding", False)])
    return store


def test_every_category_has_a_short_label():
    from toolery.core.models import Category
    assert {c.value for c in Category} <= set(CATEGORY_LABELS)
    assert any(h == "±" for h, _ in LEGEND)


@pytest.mark.asyncio
async def test_rows_marks_and_compare(seeded):
    app = _Host()
    async with app.run_test(size=(160, 50)) as pilot:
        await pilot.pause()
        tbl = app.query_one("#rank-matrix", DataTable)
        assert tbl.row_count == 2
        labels = [str(c.label) for c in tbl.ordered_columns]
        assert labels[:4] == ["#", "Model", "Score", "±"] and "Coding" in labels
        assert "Adapter" not in labels and "Cluster" not in labels
        tbl.focus()
        await pilot.press("m")
        await pilot.press("down")
        await pilot.press("m")
        await pilot.press("c")
        await pilot.pause()
        assert isinstance(app.screen, CompareScreen)
        assert {app.screen.a.model, app.screen.b.model} == {"alpha", "beta"}
        await pilot.press("escape")

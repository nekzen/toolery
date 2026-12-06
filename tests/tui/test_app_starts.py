import pytest

from toolery.tui.app import TooleryApp


@pytest.mark.asyncio
async def test_app_has_expected_tabs():
    app = TooleryApp(run_id=None)
    async with app.run_test() as pilot:
        await pilot.pause()
        # Four tabs: Compare is a view opened from Rankings or History, and
        # the role profiles live in Rankings' profile selector.
        pane_ids = {p.id for p in app.query("TabPane")}
        assert pane_ids == {"home", "rankings", "scenarios", "history"}

"""Two runs side by side: scores with their margins, each category, and the
scenarios that changed. Opened from Rankings (two models' latest runs on a
profile) or History (two runs)."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Static

from toolery.rankings.latest import RunScore, flips
from toolery.tui.rankings_tab import CATEGORY_LABELS


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{100 * x:.1f}"


def _margin(r: RunScore) -> str:
    return "—" if r.margin is None else f"±{100 * r.margin:.1f}"


def _rate(cell: tuple | None) -> str:
    if not cell:
        return ""
    p, t = cell[0], cell[1]
    return f"{p}/{t}"


class CompareScreen(Screen):
    DEFAULT_CSS = """
    CompareScreen { layout: vertical; padding: 1 2; }
    CompareScreen #cmp-title { height: auto; margin-bottom: 1; }
    CompareScreen .cmp-section { border: round $primary; padding: 0 1; margin-bottom: 1; height: auto; }
    CompareScreen #cmp-flips-section { height: 1fr; }
    CompareScreen DataTable { height: auto; max-height: 24; }
    CompareScreen #cmp-flips { height: 1fr; max-height: 100%; }
    """

    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]

    def __init__(self, a: RunScore, b: RunScore, profile: str = "all") -> None:
        super().__init__()
        self.a, self.b, self.profile = a, b, profile

    def compose(self) -> ComposeResult:
        a, b = self.a, self.b
        yield Static(f"[b]A[/b] {a.model} · {a.run_id}\n[b]B[/b] {b.model} · {b.run_id}\n"
                     f"[dim]profile {self.profile} · Esc to go back[/dim]", id="cmp-title")
        with Vertical(classes="cmp-section", id="cmp-summary-section"):
            yield DataTable(id="cmp-summary", cursor_type="none")
        with Vertical(classes="cmp-section", id="cmp-cat-section"):
            yield DataTable(id="cmp-cats", cursor_type="none", zebra_stripes=True)
        with VerticalScroll(classes="cmp-section", id="cmp-flips-section"):
            yield Static("", id="cmp-flips-help")
            yield DataTable(id="cmp-flips", cursor_type="row", zebra_stripes=True)
        yield Footer()

    def on_mount(self) -> None:
        a, b = self.a, self.b
        for sid, title in (("#cmp-summary-section", "Scores"), ("#cmp-cat-section", "By category"),
                           ("#cmp-flips-section", "Scenarios that changed")):
            self.query_one(sid).border_title = title
        s = self.query_one("#cmp-summary", DataTable)
        s.add_columns("", "A", "B")
        s.add_row("Score", Text(_pct(a.score), style="bold"), Text(_pct(b.score), style="bold"))
        s.add_row("Margin (95%, over scenarios)", _margin(a), _margin(b))
        s.add_row("Correctness", _pct(a.correctness), _pct(b.correctness))
        s.add_row("Scenarios", str(a.scenarios), str(b.scenarios))
        if a.judged or b.judged:
            s.add_row("Judge (roleplay)", _pct(a.judge), _pct(b.judge))
        if a.tg_tps or b.tg_tps:
            s.add_row("Gen t/s", f"{a.tg_tps:.1f}" if a.tg_tps else "", f"{b.tg_tps:.1f}" if b.tg_tps else "")
        s.add_row("Note", a.note, b.note)

        c = self.query_one("#cmp-cats", DataTable)
        c.add_columns("Category", "A", "B", "B − A")
        for cat in sorted(set(a.by_category) | set(b.by_category)):
            ca, cb = a.by_category.get(cat), b.by_category.get(cat)
            delta = ""
            if ca and cb and ca[1] and cb[1]:
                d = 100 * (cb[0] / cb[1] - ca[0] / ca[1])
                delta = Text(f"{d:+.1f}", style="green" if d > 0 else "red" if d < 0 else "")
            c.add_row(CATEGORY_LABELS.get(cat, cat), _rate(ca), _rate(cb), delta)

        changed = flips(a, b)
        better = sum(1 for _, x, y in changed if y[0] / y[1] > x[0] / x[1])
        self.query_one("#cmp-flips-help", Static).update(
            f"[dim]{len(changed)} scenarios differ: [green]{better} better in B[/green], "
            f"[red]{len(changed) - better} worse in B[/red] · failure = how the worse side failed[/dim]")
        f = self.query_one("#cmp-flips", DataTable)
        f.add_columns("Scenario", "A", "B", "Failure")
        for sid, x, y in changed:
            worse_in_b = y[0] / y[1] < x[0] / x[1]
            style = "red" if worse_in_b else "green"
            f.add_row(sid, _rate(x), Text(_rate(y), style=style), (y if worse_in_b else x)[2] or "")

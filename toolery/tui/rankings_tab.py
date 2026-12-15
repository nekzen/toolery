"""Rankings: each model's most recent run on a profile, scored plainly.

A profile (profiles.yaml, profiles.local.yaml) picks the categories; "all"
takes every category. One row per model: its latest run that holds results
in those categories, scored on them only (toolery.rankings.latest). Mark two
rows with `m`, then `c` opens the comparison.
"""

from __future__ import annotations

from rich.text import Text
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, DataTable, Static

from toolery.core.store import Store
from toolery.rankings.latest import RunScore, latest_by_model
from toolery.tui.safe_table import SafeDataTable

# Short column headers per category: the full names would make the table too wide.
CATEGORY_LABELS = {
    "tool_selection": "ToolSel", "parameter_precision": "Params", "multi_step_chains": "Chains",
    "restraint_refusal": "Restraint", "error_recovery": "ErrRec", "instruction_following": "InstrFol",
    "context_state_tracking": "State", "coding": "Coding", "debugging": "Debug",
    "safety_boundaries": "Safety", "adversarial_robustness": "Adv", "structured_output": "Struct",
    "hallucination": "Halluc", "terminal_handling": "Term", "fact_verification": "FactVer",
    "creative_writing": "Creative", "code_review": "CodeRev", "workflow_orchestration": "Workflow",
    "security_audit": "Security", "data_analysis": "DataAn", "rp_long_context": "RP", "language_quality": "Lang",
}

LEGEND = [
    ("Score", "Trials passed / trials run on the profile's categories. No weights."),
    ("±", "95% margin, over scenarios: two models whose scores differ by less are not distinguishable."),
    ("Correct.", "Budget-independent score: would the model have got there with more calls or turns?"),
    ("Scen.", "Scenarios behind the score."),
    ("(categories)", "Pass rate per category of the profile."),
    ("Judge", "Roleplay probes: share of judged trials the LLM judge passed. Not part of the score."),
    ("PP / Gen", "llama-benchy prompt-processing and generation tokens/s, when the run measured speed."),
    ("Note", "What was written at launch: the machine, the quant, the server build..."),
]


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{100 * x:.1f}"


def _profiles() -> dict[str, set[str] | None]:
    """'all' first, then each profile's categories ('all' inside a profile = every one)."""
    from toolery.core.profiles import load_profiles
    out: dict[str, set[str] | None] = {"all": None}
    for name, prof in load_profiles().items():
        cats = prof.get("category", "all")
        if isinstance(cats, str):
            cats = [c.strip() for c in cats.split(",") if c.strip()]
        out[name] = None if "all" in cats else set(cats)
    return out


class RankingsTab(Container):
    DEFAULT_CSS = """
    RankingsTab { layout: vertical; padding: 1 2; background: $surface; }
    RankingsTab #profile-row { height: 3; margin-bottom: 1; }
    RankingsTab .profile-btn { min-width: 10; margin-right: 1; }
    RankingsTab .profile-active { text-style: bold reverse; }
    RankingsTab #rank-section { height: 3fr; border: round $primary; padding: 0 1; }
    RankingsTab #rank-help { height: auto; color: $text-muted; }
    RankingsTab #rank-matrix { height: 1fr; }
    RankingsTab #legend-section { height: 1fr; border: round $primary; padding: 0 2; margin-top: 1; }
    """

    BINDINGS = [
        Binding("m", "mark", "Mark for comparison"),
        Binding("c", "compare", "Compare the two marked"),
    ]

    def __init__(self, id: str | None = None) -> None:
        super().__init__(id=id)
        # Open on the first profile (tools): "all" mixes runs that measured
        # different things (a roleplay-only run beside a full tools run).
        names = [n for n in _profiles() if n != "all"]
        self._profile = names[0] if names else "all"
        self._rows: list[RunScore] = []
        self._marked: list[str] = []          # models, in the order they were marked
        self._sig: tuple | None = None

    def compose(self):
        yield Horizontal(id="profile-row")
        with Vertical(id="rank-section"):
            yield Static("", id="rank-help")
            yield SafeDataTable(id="rank-matrix", zebra_stripes=True, cursor_type="row", fixed_columns=5)
        with VerticalScroll(id="legend-section"):
            pad = max(len(h) for h, _ in LEGEND)
            yield Static("\n".join(f"[bold cyan]{h:<{pad}}[/bold cyan]  {d}" for h, d in LEGEND))

    def on_mount(self) -> None:
        self._build_profile_buttons()
        try:
            self.query_one("#rank-section").border_title = "Each model's latest run"
            self.query_one("#legend-section").border_title = "Columns"
        except Exception:
            pass
        self.reload()
        self.set_interval(5.0, self.reload)

    def on_show(self) -> None:
        self._sig = None
        self.reload()

    def _build_profile_buttons(self) -> None:
        row = self.query_one("#profile-row", Horizontal)
        row.remove_children()
        for name in _profiles():
            cls = "profile-btn profile-active" if name == self._profile else "profile-btn"
            row.mount(Button(name, id=f"profile-{name}", classes=cls))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid.startswith("profile-"):
            self._profile = bid.removeprefix("profile-")
            for b in self.query(".profile-btn"):
                b.set_class(b.id == bid, "profile-active")
            self._marked.clear()
            self._sig = None
            self.reload()

    def _categories(self) -> set[str] | None:
        return _profiles().get(self._profile)

    def reload(self) -> None:
        from toolery.cli import _store
        store: Store = _store()
        cats = self._categories()
        rows = latest_by_model(store, cats)
        shown = sorted(cats) if cats else sorted({c for r in rows for c in r.by_category})
        sig = (self._profile, tuple(self._marked), tuple(shown),
               tuple((r.run_id, r.trials, r.passed, r.judged) for r in rows))
        if sig == self._sig:
            return
        self._sig = sig
        self._rows = rows
        tbl = self.query_one("#rank-matrix", DataTable)
        cursor = tbl.cursor_row
        tbl.clear(columns=True)
        has_judge = any(r.judged for r in rows)
        has_perf = any(r.tg_tps for r in rows)
        tbl.add_column("#", key="rank")
        tbl.add_column("Model", key="model")
        tbl.add_column("Score", key="score")
        tbl.add_column("±", key="margin")
        tbl.add_column("Correct.", key="correct")   # the first five columns stay put when scrolling
        tbl.add_column("Scen.", key="scen")
        for c in shown:
            tbl.add_column(CATEGORY_LABELS.get(c, c), key=f"cat:{c}")
        if has_judge:
            tbl.add_column("Judge", key="judge")
        if has_perf:
            tbl.add_column("PP t/s", key="pp")
            tbl.add_column("Gen t/s", key="tg")
        tbl.add_column("Note", key="note")
        tbl.add_column("Date", key="date")
        for i, r in enumerate(rows, 1):
            mark = "●" if r.model in self._marked else ""
            cells = [Text(f"{mark}{i}", style="bold" if mark else ""), Text(r.model, style="bold"),
                     Text(_pct(r.score), style="bold"),
                     "—" if r.margin is None else f"{100 * r.margin:.1f}",
                     _pct(r.correctness), str(r.scenarios)]
            for c in shown:
                p, t = r.by_category.get(c, (0, 0))
                cells.append(_pct(p / t) if t else "")
            if has_judge:
                cells.append(_pct(r.judge))
            if has_perf:
                cells += [f"{r.pp_tps:.0f}" if r.pp_tps else "", f"{r.tg_tps:.1f}" if r.tg_tps else ""]
            cells += [r.note, (r.started_at or "")[:10]]
            tbl.add_row(*cells, key=r.model)
        if rows and cursor is not None:
            tbl.move_cursor(row=min(cursor, len(rows) - 1))
        self.query_one("#rank-help", Static).update(
            f"[dim]{len(rows)} models · profile [b]{self._profile}[/b] · "
            f"m: mark ({len(self._marked)}/2) · c: compare the two marked[/dim]")

    def _current_model(self) -> str | None:
        tbl = self.query_one("#rank-matrix", DataTable)
        if not self._rows or tbl.cursor_row is None or tbl.cursor_row >= len(self._rows):
            return None
        return self._rows[tbl.cursor_row].model

    def action_mark(self) -> None:
        model = self._current_model()
        if model is None:
            return
        if model in self._marked:
            self._marked.remove(model)
        else:
            self._marked = (self._marked + [model])[-2:]
        self._sig = None
        self.reload()

    def action_compare(self) -> None:
        if len(self._marked) != 2:
            self.app.notify("Mark two models with m first.", severity="warning")
            return
        by_model = {r.model: r for r in self._rows}
        a, b = (by_model.get(m) for m in self._marked)
        if a is None or b is None:
            self.app.notify("A marked model is no longer in this view.", severity="warning")
            return
        from toolery.tui.compare_screen import CompareScreen
        self.app.push_screen(CompareScreen(a, b, profile=self._profile))

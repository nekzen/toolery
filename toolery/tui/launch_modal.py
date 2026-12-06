from __future__ import annotations

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Input,
    Label,
    RadioButton,
    RadioSet,
    SelectionList,
    Static,
)

from toolery.core.endpoint_scanner import EndpointInfo
from toolery.core.models import Category
from toolery.core.runner_subprocess import RunArgs


class LaunchModal(ModalScreen[RunArgs | None]):
    """Form modal: a profile (or custom categories), mode, trials, note.
    dismiss() returns RunArgs or None."""

    DEFAULT_CSS = """
    LaunchModal {
        align: center middle;
    }

    LaunchModal > VerticalScroll {
        width: 104;
        max-height: 90%;
        padding: 1 2;
        background: $surface;
        border: thick $primary;
        border-title-color: $primary;
    }

    LaunchModal #category-tier-row {
        height: auto;
        margin-top: 1;
    }

    LaunchModal #category-col,
    LaunchModal #tier-col {
        width: 1fr;
        height: auto;
        border: round $primary;
        padding: 0 1;
    }

    /* Cap the multi-select lists so the long Category list scrolls internally
       instead of pushing the Run button below the modal fold. */
    LaunchModal #category,
    LaunchModal #tier {
        height: 8;
        border: none;
        background: $surface;
    }

    LaunchModal #category-col {
        margin-right: 2;
    }

    LaunchModal .row {
        height: auto;
        margin-top: 1;
    }

    LaunchModal Input {
        width: 12;
    }

    LaunchModal Button {
        margin-left: 2;
        min-width: 12;
    }
    """

    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]

    def __init__(self, endpoint: EndpointInfo, interrupted_run: dict | None = None) -> None:
        super().__init__()
        self._endpoint = endpoint
        self._interrupted_run = interrupted_run
        # Last-known selection per multi-select list, keyed by widget id. Lets
        # the SelectedChanged handler tell "user added a specific" apart from
        # "user re-picked all" so the 'all' pseudo-option stays exclusive.
        self._prev_selection: dict[str, list[str]] = {
            "category": ["all"], "tier": ["all"],
        }
        from toolery.core.profiles import load_profiles
        try:
            self._profiles = load_profiles()
        except ValueError:
            self._profiles = {}

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            yield Static("[b]Launch benchmark[/b]")
            yield Static(f"Model:      {self._endpoint.model_id}")
            yield Static(f"Endpoint:   {self._endpoint.base_url}")

            yield Label("Profile (custom = pick categories and tiers below):")
            with RadioSet(id="profile"):
                first = True
                for name, prof in self._profiles.items():
                    btn = RadioButton(f"{name}  [dim]{prof.get('description', '')}[/dim]", id=f"profile-{name}")
                    btn.value = first
                    first = False
                    yield btn
                custom = RadioButton("custom", id="profile-custom")
                custom.value = first
                yield custom

            with Horizontal(id="category-tier-row"):
                with Vertical(id="category-col"):
                    yield Label("Category (multi-select; 'all' = whole suite):")
                    cat_options = [("all", "all", True)]
                    cat_options += [(cat.value, cat.value, False) for cat in Category]
                    yield SelectionList[str](*cat_options, id="category")
                with Vertical(id="tier-col"):
                    yield Label("Tier (multi-select; 'all' = every tier):")
                    tier_options = [
                        (value, value, value == "all")
                        for value in ("all", "easy", "medium", "hard", "very_hard")
                    ]
                    yield SelectionList[str](*tier_options, id="tier")

            yield Label("Mode:")
            with RadioSet(id="mode"):
                btn_eval = RadioButton("Eval only", id="mode-eval")
                btn_eval.value = True
                yield btn_eval
                yield RadioButton("Eval + perf (llama-benchy)", id="mode-eval-perf")
                yield RadioButton("Perf only (llama-benchy)", id="mode-perf")

            with Horizontal(classes="row"):
                yield Label("Trials: ")
                yield Input(value="5", id="trials")
                yield Label("  Concurrency: ")
                yield Input(value="4", id="concurrency")

            yield Label("Note (stored with the run: machine, quant, server build...):")
            yield Input(value="", placeholder="e.g. Q5_K_M, 2 GPUs, llama.cpp b10902", id="note")

            with Horizontal(classes="row"):
                yield Button("Cancel", id="cancel", variant="default")
                yield Button("Run", id="run", variant="primary")

    def on_mount(self) -> None:
        self._apply_profile()

    @on(RadioSet.Changed, "#profile")
    def _profile_changed(self, event: RadioSet.Changed) -> None:
        self._apply_profile()

    def _selected_profile(self) -> str:
        rs = self.query_one("#profile", RadioSet)
        if rs.pressed_button is None:
            return "custom"
        return rs.pressed_button.id.removeprefix("profile-")

    def _apply_profile(self) -> None:
        """A profile fills trials and concurrency and hides the category and
        tier lists, which only matter for a custom run."""
        name = self._selected_profile()
        self.query_one("#category-tier-row").display = name == "custom"
        prof = self._profiles.get(name)
        if prof:
            if "trials" in prof:
                self.query_one("#trials", Input).value = str(prof["trials"])
            if "concurrency" in prof:
                self.query_one("#concurrency", Input).value = str(prof["concurrency"])

    @on(SelectionList.SelectedChanged, "#category")
    @on(SelectionList.SelectedChanged, "#tier")
    def _keep_all_exclusive(self, event: SelectionList.SelectedChanged) -> None:
        """'all' is mutually exclusive with the specific options. Picking a
        specific value drops 'all'; re-picking 'all' drops the specifics; an
        empty selection falls back to 'all' so a run target always exists.

        The handler is convergent: every programmatic deselect/select below
        re-fires SelectedChanged, but only into a now-normalized state that
        triggers no further changes — so it settles without a re-entrancy flag.
        """
        sl = event.selection_list
        key = sl.id or ""
        sel = list(sl.selected)
        prev = self._prev_selection.get(key, ["all"])
        if "all" in sel and len(sel) > 1:
            if "all" in prev:
                # 'all' was already on, user added a specific → drop 'all'.
                sl.deselect("all")
            else:
                # User turned 'all' back on → drop the specifics.
                for value in sel:
                    if value != "all":
                        sl.deselect(value)
        elif not sel:
            sl.select("all")
        self._prev_selection[key] = list(sl.selected)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel":
            self.dismiss(None)
        elif event.button.id == "run":
            args = self._build_args()
            if args is not None:
                self.dismiss(args)

    def _selected_tier(self) -> str:
        return self._selected_multi("#tier")

    def _selected_category(self) -> str:
        return self._selected_multi("#category")

    def _selected_multi(self, selector: str) -> str:
        """Comma-join the chosen values, or 'all' if 'all' (or nothing) is on."""
        sel = list(self.query_one(selector, SelectionList).selected)
        if not sel or "all" in sel:
            return "all"
        return ",".join(sel)

    def _selected_mode(self) -> str:
        rs = self.query_one("#mode", RadioSet)
        if rs.pressed_button is None:
            return "eval"
        return rs.pressed_button.id.removeprefix("mode-")

    def _build_args(self) -> RunArgs | None:
        try:
            trials = int(self.query_one("#trials", Input).value)
            concurrency = int(self.query_one("#concurrency", Input).value)
        except ValueError:
            self.app.notify("trials/concurrency must be integers", severity="error")
            return None
        if not (1 <= trials <= 100 and 1 <= concurrency <= 64):
            self.app.notify("trials must be 1-100, concurrency 1-64", severity="error")
            return None
        mode = self._selected_mode()
        profile = self._selected_profile()
        with_perf = mode in ("eval-perf", "perf")
        perf_only = mode == "perf"
        try:
            return RunArgs(
                model=self._endpoint.model_id,
                served_model=self._endpoint.served_model_id,
                base_url=self._endpoint.base_url,
                tier="all" if profile != "custom" else self._selected_tier(),
                category="all" if profile != "custom" else self._selected_category(),
                profile="" if profile == "custom" else profile,
                trials=trials,
                concurrency=concurrency,
                with_perf=with_perf,
                perf_only=perf_only,
                note=self.query_one("#note", Input).value.strip(),
            )
        except Exception as e:
            self.app.notify(f"Invalid args: {e}", severity="error")
            return None

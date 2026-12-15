from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from toolery.adapters.base import Adapter
from toolery.adapters.openai_raw import OpenAIRawAdapter
from toolery.core.markdown import render_scenario, render_summary
from toolery.core.runner import Runner
from toolery.core.scenario import display_name, load_all_scenarios
from toolery.core.store import Store

app = typer.Typer(no_args_is_help=True, help="LLM-test — deterministic LLM tool-calling benchmark.")


@app.callback()
def _startup():
    """Read toolery.env (server address, API key) once, for every command."""
    from toolery.core.localenv import load
    load()
console = Console()


def _results_dir() -> Path:
    p = Path(os.environ.get("TOOLERY_RESULTS_DIR", "./results"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def _store() -> Store:
    s = Store(_results_dir() / "runs.db")
    s.init_schema()
    return s


def _claim_run_id(runs_dir: Path, safe_model: str, now: datetime | None = None) -> str:
    """Reserve a unique run_id by atomically creating its run directory.

    Two runs of the same model started in the same second (e.g. one per DGX
    Spark, launched from one machine) would otherwise share a run_id: the
    second process would write into the first one's trace directory and then
    crash on the runs primary key. ``mkdir(exist_ok=False)`` is atomic across
    processes, so whichever process creates the directory owns the id; the
    other falls through to a ``-2``, ``-3``, ... suffix.
    """
    stamp = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H-%M-%S")
    base = f"{stamp}_{safe_model}"
    runs_dir.mkdir(parents=True, exist_ok=True)
    run_id = base
    for n in range(2, 1000):
        try:
            (runs_dir / run_id).mkdir(exist_ok=False)
            return run_id
        except FileExistsError:
            run_id = f"{base}-{n}"
    raise RuntimeError(f"could not claim a unique run_id for {base!r}")


def _backfill_correctness_run(store, run_id: str, results_dir: Path, scenarios: dict) -> tuple[int, int]:
    """Recompute correctness_score for one run from its stored trace files.
    Returns (updated, skipped). Rows whose scenario or trace file is missing
    are skipped (left as-is)."""
    from toolery.core.models import TraceResult
    from toolery.core.scorer import evaluate

    updated = skipped = 0
    for row in store.fetch_results_for_run(run_id):
        scenario = scenarios.get(row["scenario_id"])
        trace_path = row.get("trace_path")
        if scenario is None or not trace_path:
            skipped += 1
            continue
        tp = results_dir / "runs" / run_id / trace_path
        if not tp.exists():
            skipped += 1
            continue
        trace = TraceResult.model_validate_json(tp.read_text(encoding="utf-8"))
        result = evaluate(scenario, trace)
        store.update_correctness_score(row["result_id"], result.correctness_score)
        updated += 1
    return updated, skipped


@app.command(name="list")
def list_runs(
    json_output: bool = typer.Option(False, "--json", help="emit machine-readable JSON instead of a table"),
    include_deleted: bool = typer.Option(False, "--include-deleted", help="also show soft-deleted runs"),
):
    """List recorded runs."""
    rows = _store().fetch_all_runs(include_deleted=include_deleted)
    if json_output:
        console.print_json(json.dumps(rows, default=str))
        return
    if not rows:
        console.print("[yellow]No runs recorded yet.[/yellow]")
        return
    t = Table("run_id", "model", "status", "started_at", "duration (s)")
    for r in rows:
        t.add_row(r["run_id"], r["model"], r["status"] or "", r["started_at"],
                  f"{r['duration_s'] or 0:.1f}")
    console.print(t)


@app.command(name="import-runs")
def import_runs_cmd(
    src: Path = typer.Argument(..., help="another machine's toolery results folder (holding runs.db and runs/)"),  # noqa: B008
    dry_run: bool = typer.Option(False, "--dry-run", help="list what would be imported, change nothing"),
):
    """Bring in the runs this database does not have yet (results, speed,
    trace folders). Runs already here are never touched."""
    from toolery.core.importer import import_runs
    try:
        rep = import_runs(src.expanduser(), _results_dir(), dry_run=dry_run)
    except (FileNotFoundError, ValueError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(2) from e
    verb = "Would import" if dry_run else "Imported"
    console.print(f"[green]{verb} {len(rep.imported)} run(s)[/green], {len(rep.skipped)} already here"
                  + ("" if dry_run else f", {rep.traces_copied} trace folder(s) copied") + ".")
    for run_id in rep.imported:
        console.print(f"  + {run_id}")


@app.command(name="delete-run")
def delete_run(
    run_id: str = typer.Argument(None, help="the run to soft-delete"),
    before: str = typer.Option("", "--before",
                               help="soft-delete every run started before this date (YYYY-MM-DD) instead"),
    yes: bool = typer.Option(False, "--yes", help="with --before: do not ask for confirmation"),
):
    """Soft-delete a run, or every run before a date (hidden from `list` and the
    rankings unless --include-deleted; reversible via restore-run)."""
    store = _store()
    if before:
        if run_id:
            raise typer.BadParameter("give a run id or --before, not both")
        olds = [r for r in store.fetch_all_runs() if (r["started_at"] or "") < before]
        if not olds:
            console.print(f"[yellow]No active run started before {before}.[/yellow]")
            return
        for r in olds:
            console.print(f"  {r['run_id']}")
        if not yes and not typer.confirm(f"Soft-delete these {len(olds)} runs?"):
            raise typer.Exit(1)
        for r in olds:
            store.delete_run(r["run_id"])
        console.print(f"[green]✓ Soft-deleted {len(olds)} runs started before {before}[/green]")
        return
    if not run_id:
        raise typer.BadParameter("give a run id, or --before DATE")
    if store.fetch_run(run_id) is None:
        console.print(f"[red]Run {run_id!r} not found.[/red]")
        raise typer.Exit(2)
    store.delete_run(run_id)
    console.print(f"[green]✓ Soft-deleted run {run_id}[/green]")


@app.command(name="restore-run")
def restore_run(run_id: str = typer.Argument(...)):
    """Undo a soft-delete: restore a run so it shows up in `list` again."""
    store = _store()
    if store.fetch_run(run_id) is None:
        console.print(f"[red]Run {run_id!r} not found.[/red]")
        raise typer.Exit(2)
    store.restore_run(run_id)
    console.print(f"[green]✓ Restored run {run_id}[/green]")


@app.command()
def scenarios(tier: str = typer.Option("all", help="easy|medium|hard|very_hard|all"),
              dir: Path = typer.Option(Path("scenarios"), help="scenarios dir"),  # noqa: B008
              json_output: bool = typer.Option(False, "--json", help="emit machine-readable JSON instead of a table")):
    """List scenarios."""
    xs = load_all_scenarios(dir)
    if tier != "all":
        xs = [s for s in xs if s.tier.value == tier]
    if json_output:
        payload = [
            {"tier": s.tier.value, "name": display_name(s.id), "category": s.category.value,
             "domain": s.domain, "tools": s.tools, "title": s.title, "id": s.id}
            for s in xs
        ]
        console.print_json(json.dumps(payload))
        return
    # Lead with the tier (source of truth for difficulty) and the prefix-stripped
    # name; keep the raw id in a trailing column as the stable key for --ids.
    t = Table("tier", "name", "category", "domain", "tools", "title", "id")
    for s in xs:
        t.add_row(s.tier.value, display_name(s.id), s.category.value, s.domain,
                  ",".join(s.tools[:3]) + ("…" if len(s.tools) > 3 else ""),
                  s.title, s.id)
    console.print(t)
    console.print(f"\n[bold]{len(xs)} scenarios.[/bold]")


@app.command(name="scenario-stats")
def scenario_stats_cmd(
    profile: str = typer.Option("tools", "--profile", help="the profile whose scenarios to measure"),
    min_score: float = typer.Option(0.0, "--min-score",
                                    help="only models scoring at least this (0-1), to see what separates the top"),
    min_coverage: float = typer.Option(0.9, "--min-coverage",
                                       help="skip runs that ran less than this share of the scenarios"),
    show_all: bool = typer.Option(False, "--all", help="list every scenario, not only the suspect ones"),
    include_deleted: bool = typer.Option(False, "--include-deleted",
                                         help="also read soft-deleted runs (off the rankings, still data)"),
    csv_path: Path = typer.Option(None, "--csv", help="also write every scenario's figures to this CSV"),  # noqa: B008
    propose_sets: bool = typer.Option(False, "--propose-sets",
                                      help="propose a set (floor or ranking) per scenario; writes nothing"),
    floor_at: float = typer.Option(0.95, "--floor-at",
                                   help="with --propose-sets: pass rate from which a scenario is proposed as floor"),
    dir: Path = typer.Option(Path("scenarios"), help="scenarios dir"),  # noqa: B008
):
    """How hard each scenario really is, and whether it separates strong models from weak ones."""
    import csv
    from collections import Counter

    from toolery.core.profiles import load_profiles
    from toolery.rankings.scenario_stats import (
        complete_runs,
        propose_set,
        scenario_stats,
        summarise,
    )

    profs = load_profiles()
    if profile not in profs:
        raise typer.BadParameter(f"unknown profile {profile!r}; known: {', '.join(profs)}")
    cats = profs[profile].get("category", "all")
    cats = None if cats == "all" else set(cats)
    chosen = [s for s in load_all_scenarios(dir) if cats is None or s.category.value in cats]
    meta = {s.id: (s.category.value, s.tier.value) for s in chosen}
    current_set = {s.id: s.set for s in chosen}
    runs = [r for r in complete_runs(_store(), cats, len(meta), min_coverage, include_deleted)
            if (r.score or 0) >= min_score]
    if len(runs) < 3:
        console.print(f"[yellow]{len(runs)} model(s) with a complete run on '{profile}'"
                      f"{f' scoring ≥ {min_score:.0%}' if min_score else ''}: at least 3 are needed.[/yellow]")
        raise typer.Exit(1)
    stats = scenario_stats(runs, meta)

    t = Table("model", "score", "scenarios", "run", title=f"{len(runs)} models, latest complete run each")
    for r in runs:
        t.add_row(r.model, f"{r.score:.1%}", str(r.scenarios), r.run_id)
    console.print(t)

    def fmt(d):
        return "—" if d is None else f"{d:+.2f}"

    for key, label in (("tier", "Tier (as labelled)"), ("category", "Category")):
        t = Table(label, "scenarios", "pass rate", "all pass", "all fail", "mean disc")
        rows = summarise(stats, key)
        order = ["easy", "medium", "hard", "very_hard"]
        rows.sort(key=lambda x: order.index(x[0]) if key == "tier" and x[0] in order else -x[2])
        for name, n, p, ap, af, d in rows:
            t.add_row(name, str(n), f"{p:.0%}", str(ap), str(af), fmt(d))
        console.print(t)

    if len(runs) < 8:
        console.print(f"[yellow]disc is a correlation over {len(runs)} models: below about 8, "
                      "read it as a hint, not a verdict.[/yellow]")
    counts = Counter(s.verdict for s in stats)
    console.print("  ".join(f"{k}: {counts.get(k, 0)}" for k in
                            ("separates", "noise", "inverted", "budget", "flat", "all pass", "all fail")))

    suspect = ("budget", "inverted", "all fail", "noise")
    shown = sorted(stats if show_all else [s for s in stats if s.verdict in suspect],
                   key=lambda s: (s.verdict != "budget", s.p - (s.c or 0) if s.verdict == "budget" else 0,
                                  s.disc is None, s.disc if s.disc is not None else 0, s.p))
    if shown:
        t = Table("scenario", "tier", "p", "c", "disc", "verdict", "failures",
                  title="Every scenario" if show_all else "Suspect: budget, inverted, noise, all fail")
        for s in shown:
            t.add_row(display_name(s.scenario_id), s.tier, f"{s.p:.0%}",
                      "—" if s.c is None else f"{s.c:.0%}", fmt(s.disc), s.verdict,
                      ", ".join(f"{k}×{v}" for k, v in s.failures.most_common(3)))
        console.print(t)

    proposals = {s.scenario_id: propose_set(s, floor_at) for s in stats}
    if propose_sets:
        order = {"floor": 0, "ranking": 1, None: 2}
        t = Table("proposed", "scenario", "tier", "category", "now", "why",
                  title=f"Proposed sets (floor from {floor_at:.0%}): a list to read, nothing is written")
        for s in sorted(stats, key=lambda s: (order[proposals[s.scenario_id][0]], s.category, s.scenario_id)):
            prop, why = proposals[s.scenario_id]
            now = current_set.get(s.scenario_id)
            t.add_row(prop or "read first", display_name(s.scenario_id), s.tier, s.category,
                      now or "—", why, style="bold" if now and now != prop else None)
        console.print(t)
        n = Counter(p for p, _ in proposals.values())
        console.print(f"floor: {n.get('floor', 0)}  ranking: {n.get('ranking', 0)}  "
                      f"read first: {n.get(None, 0)}.  Accepted sets go in each scenario's `set:` field.")

    if csv_path:
        with csv_path.open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["scenario_id", "category", "tier", "models", "p", "c", "disc", "verdict", "failures",
                        "set", "proposed_set", "why"])
            for s in sorted(stats, key=lambda s: s.scenario_id):
                prop, why = proposals[s.scenario_id]
                w.writerow([s.scenario_id, s.category, s.tier, s.models, f"{s.p:.3f}",
                            "" if s.c is None else f"{s.c:.3f}",
                            "" if s.disc is None else f"{s.disc:.3f}", s.verdict,
                            ";".join(f"{k}:{v}" for k, v in s.failures.most_common()),
                            current_set.get(s.scenario_id) or "", prop or "", why])
        console.print(f"[green]✓ {len(stats)} scenarios → {csv_path}[/green]")


@app.command()
def profiles():
    """Show the measurement profiles of profiles.yaml (`toolery run --profile NAME`)."""
    from toolery.core.profiles import load_profiles
    profs = load_profiles()
    if not profs:
        console.print("[yellow]No profiles.yaml here.[/yellow]")
        return
    for name, prof in profs.items():
        console.print(f"[bold]{name}[/bold]  {prof.get('description', '')}")
        for k, v in prof.items():
            if k == "description":
                continue
            shown = f"{len(v)} categories: {', '.join(v)}" if isinstance(v, list) else v
            console.print(f"    {k}: {shown}")


def _language_preflight(xs) -> None:
    """Refuse to start when a selected scenario checks grammar and no
    LanguageTool server answers: every trial would fail as "not checked"."""
    needs = [s for s in xs for c in getattr(getattr(s, "scoring", None), "required", [])
             if c.check == "language_quality"
             and c.model_dump().get("max_grammar_per_100_words", 1.0) is not None]
    if not needs:
        return
    from toolery.core.language import grammar_errors, languagetool_url
    try:
        grammar_errors("This is a test.", "en")
    except RuntimeError as e:
        console.print(f"[red]{len(needs)} scenarios check grammar with LanguageTool, "
                      f"and it is not reachable: {e}[/red]\n"
                      "Start a server (see README, Language quality) and set "
                      "TOOLERY_LANGUAGETOOL_URL, e.g. http://localhost:8081.")
        raise typer.Exit(2) from None
    console.print(f"[cyan]LanguageTool: {languagetool_url()}[/cyan]")


@app.command()
def run(
    ctx: typer.Context,
    profile: str = typer.Option("", "--profile",
                                help="a named profile from profiles.yaml (see `toolery profiles`); "
                                     "options given on the command line win"),
    model: str = typer.Option("", "--model",
                              help="friendly display name (run_id, DB column); "
                                   "required unless --resume is given"),
    served_model: str = typer.Option("", "--served-model",
                                     help="name to send in API model= (default: --model)"),
    tier: str = typer.Option("all", help="easy|medium|hard|very_hard|all"),
    category: str = typer.Option("all", "--category",
                                 help="scenario category filter (see Category enum) or 'all'"),
    ids: str = typer.Option("", "--ids",
                            help="comma-separated scenario ids to run (exact match); "
                                 "empty = no id filtering"),
    trials: int = typer.Option(5, "--trials"),
    base_url: str = typer.Option("http://localhost:8000", "--base-url",
                                 help="default: TOOLERY_BASE_URL (environment or toolery.env), else this"),
    scenarios_dir: Path = typer.Option(Path("scenarios")),  # noqa: B008
    concurrency: int = typer.Option(4),
    timeout_scale: float = typer.Option(2.0, "--timeout-scale",
                                        help="multiply each scenario's timeout_seconds "
                                             "(default 2.0 — scale-1.0 budgets killed reasoning "
                                             "models mid-answer); bump for slow reasoning "
                                             "endpoints (e.g. 4.0)"),
    budget_slack: float = typer.Option(
        1.0, "--budget-slack",
        help="let runs continue past each scenario's tool-call/turn "
             "limits up to limit × SLACK (e.g. 2.0). Strict scores are "
             "unchanged; correctness_score reflects the finished run. "
             "1.0 = off. Pair with a generous --timeout-scale."),
    max_tokens: int = typer.Option(
        8192, "--max-tokens",
        help="raw adapter: cap on the tokens generated per request when the "
             "scenario sets none, so a model stuck in a repetition loop stops "
             "instead of filling the context. 0 = no cap."),
    parallel_tool_calls: bool | None = typer.Option(
        None, "--parallel-tool-calls/--no-parallel-tool-calls",
        help="raw adapter: allow or forbid several tool calls in one reply (sent "
             "only when given). --no-parallel-tool-calls for Mistral models on "
             "llama-server, whose parallel-call grammar cuts a second call."),
    text_tool_calls: bool = typer.Option(
        False, "--text-tool-calls",
        help="raw adapter, MEASUREMENT ONLY: also accept tool calls the model "
             "writes as JSON in its reply text instead of its native format. "
             "Results are stored under the adapter name 'raw-text', apart from "
             "raw runs; give the run its own --model name too."),
    no_tui: bool = typer.Option(True, "--no-tui/--tui", help="MVP: --no-tui only"),
    with_perf: bool = typer.Option(False, "--with-perf"),
    perf_only: bool = typer.Option(False, "--perf-only",
                                   help="skip eval phase; run only llama-benchy"),
    note: str = typer.Option("", "--note",
                             help="free text stored with the run: the machine, the quant, the server build..."),
    resume: str = typer.Option("", "--resume",
                               help="run_id to resume: rehydrates model/adapter/"
                                    "tier/trials/etc from the run's config_json "
                                    "and continues from the next not-yet-run unit"),
    dry_run: bool = typer.Option(False, "--dry-run",
                                 help="validate scenario/adapter/filter selection and print "
                                      "the planned unit count without executing anything"),
    json_output: bool = typer.Option(False, "--json",
                                     help="with --dry-run, emit the plan as JSON instead of text"),
    max_retries: int = typer.Option(0, "--max-retries",
                                    help="retry attempts for TRANSIENT adapter failures only "
                                         "(429/timeout/connection reset/5xx) — genuine model "
                                         "failures (bad tool call, wrong answer) are never retried"),
    retry_backoff_base: float = typer.Option(1.0, "--retry-backoff-base",
                                             help="seconds — base of the exponential backoff "
                                                  "between retries (base * 2**attempt)"),
    retry_backoff_max: float = typer.Option(30.0, "--retry-backoff-max",
                                            help="seconds — cap on the exponential backoff delay"),
):
    """Run benchmark."""
    # Import tools to register them
    from toolery.tools import api_db, domain, generic, terminal  # noqa: F401

    # Resume: rehydrate every run parameter from the original run's stored
    # config BEFORE building adapters (adapter/base_url feed adapter setup).
    # The TUI's Resume button invokes us as `run --resume <id>` with no other
    # meaningful options, so all real values must come from the DB.
    resuming = bool(resume)
    resume_skip: set[tuple[str, str, int]] = set()
    if resuming:
        _rstore = _store()
        _existing = _rstore.fetch_run(resume)
        if _existing is None:
            console.print(f"[red]Cannot resume: run {resume!r} not found.[/red]")
            raise typer.Exit(2)
        try:
            _rcfg = json.loads(_existing.get("config_json") or "{}")
        except json.JSONDecodeError:
            _rcfg = {}
        model = _existing["model"]
        base_url = _rcfg.get("base_url") or _existing.get("base_url") or base_url
        # A resumed --text-tool-calls run lists "raw-text" in its config.
        _adapters_field = _rcfg.get("adapter") or []
        if "raw-text" in (_adapters_field if isinstance(_adapters_field, list) else [_adapters_field]):
            text_tool_calls = True
        note = _rcfg.get("note", note) or ""
        served_model = _rcfg.get("served_model") or served_model
        tier = _rcfg.get("tier", tier)
        category = _rcfg.get("category", category)
        trials = int(_rcfg.get("trials", trials) or trials)
        concurrency = int(_rcfg.get("concurrency", concurrency) or concurrency)
        timeout_scale = float(_rcfg.get("timeout_scale", timeout_scale) or timeout_scale)
        budget_slack = float(_rcfg.get("budget_slack", budget_slack) or budget_slack)
        text_tool_calls = bool(_rcfg.get("text_tool_calls", text_tool_calls))
        # Runs made before the option existed had no cap: resume them that way.
        max_tokens = int(_rcfg.get("max_tokens", 0) or 0)
        parallel_tool_calls = _rcfg.get("parallel_tool_calls", parallel_tool_calls)
        with_perf = bool(_rcfg.get("with_perf", with_perf))
        perf_only = bool(_rcfg.get("perf_only", perf_only))
        max_retries = int(_rcfg.get("max_retries", max_retries) or max_retries)
        retry_backoff_base = float(_rcfg.get("retry_backoff_base", retry_backoff_base) or retry_backoff_base)
        retry_backoff_max = float(_rcfg.get("retry_backoff_max", retry_backoff_max) or retry_backoff_max)
        resume_skip = _rstore.fetch_completed_units(resume)
    elif not model:
        console.print("[red]--model is required (unless resuming with --resume).[/red]")
        raise typer.Exit(2)
    if not resuming and getattr(ctx.get_parameter_source("base_url"), "name", "") != "COMMANDLINE" \
            and os.environ.get("TOOLERY_BASE_URL"):
        base_url = os.environ["TOOLERY_BASE_URL"]       # toolery.env or the environment; a profile may still set it
    if profile and not resuming:
        from toolery.core.profiles import load_profiles, settings
        profiles = load_profiles()
        if profile not in profiles:
            console.print(f"[red]No profile {profile!r} in profiles.yaml (have: {', '.join(profiles) or 'none'}).[/red]")
            raise typer.Exit(2)
        # By name: typer may ship its own click, whose ParameterSource is another class.
        explicit = {k for k in ctx.params
                    if getattr(ctx.get_parameter_source(k), "name", "") == "COMMANDLINE"}
        chosen = settings(profiles[profile], explicit)
        category = chosen.get("category", category)
        tier = chosen.get("tier", tier)
        trials = chosen.get("trials", trials)
        concurrency = chosen.get("concurrency", concurrency)
        timeout_scale = chosen.get("timeout_scale", timeout_scale)
        budget_slack = chosen.get("budget_slack", budget_slack)
        max_tokens = chosen.get("max_tokens", max_tokens)
        parallel_tool_calls = chosen.get("parallel_tool_calls", parallel_tool_calls)
        base_url = chosen.get("base_url", base_url)
        console.print(f"[cyan]Profile {profile}:[/cyan] " + ", ".join(
            f"{k}={'(' + str(len(v.split(','))) + ')' if k == 'category' and ',' in str(v) else v}"
            for k, v in chosen.items()))

    local_key = os.environ.get("OPENAI_API_KEY", "")
    # One harness: the OpenAI-compatible endpoint itself. Its key is the name
    # results are stored under ("raw-text" for --text-tool-calls runs).
    adapters: dict[str, Adapter] = {
        ("raw-text" if text_tool_calls else "raw"): OpenAIRawAdapter(
            base_url=base_url, api_key=local_key, text_tool_calls=text_tool_calls,
            max_tokens=max_tokens, parallel_tool_calls=parallel_tool_calls)}

    xs = load_all_scenarios(scenarios_dir)
    # tier/category may be comma-joined ("easy,hard") from the launch modal's
    # multi-select, a single value, or "all". Split and keep any match; "all"
    # anywhere in the set means no filtering on that axis.
    tier_set = {t.strip() for t in tier.split(",") if t.strip()}
    if tier_set and "all" not in tier_set:
        xs = [s for s in xs if s.tier.value in tier_set]
    category_set = {c.strip() for c in category.split(",") if c.strip()}
    if category_set and "all" not in category_set:
        xs = [s for s in xs if s.category.value in category_set]
    id_set = {i.strip() for i in ids.split(",") if i.strip()}
    if id_set:
        # Accept either the full stable id (easy-39-…) or the prefix-stripped
        # display name (39-…) so ids copied from `list`/reports still resolve.
        xs = [s for s in xs if s.id in id_set or display_name(s.id) in id_set]
    if not xs and not perf_only:
        console.print("[red]No scenarios match filter.[/red]")
        raise typer.Exit(2)

    if budget_slack < 1.0:
        console.print(f"[red]--budget-slack must be >= 1.0 (got {budget_slack}).[/red]")
        raise typer.Exit(2)
    _language_preflight(xs)
    if dry_run:
        total_units_planned = 0 if perf_only else len(xs) * len(adapters) * trials
        plan = {
            "model": model, "served_model": served_model or model, "base_url": base_url,
            "api_key_set": bool(local_key),
            "adapters": sorted(adapters), "tier": tier, "category": category,
            "ids": sorted(id_set) if id_set else [],
            "trials": trials, "scenarios_count": 0 if perf_only else len(xs),
            "concurrency": concurrency, "total_units": total_units_planned,
            "timeout_scale": timeout_scale, "budget_slack": budget_slack,
            "with_perf": bool(with_perf or perf_only), "perf_only": bool(perf_only),
            "note": note, "profile": profile or None,
            "max_retries": max_retries,
            "retry_backoff_base": retry_backoff_base,
            "retry_backoff_max": retry_backoff_max,
            "scenario_ids": [s.id for s in xs],
        }
        if json_output:
            console.print_json(json.dumps(plan))
        else:
            console.print("[bold]Dry run — nothing executed[/bold]")
            console.print(f"  model:      {plan['model']}")
            console.print(f"  server:     {plan['base_url']} (API key {'set' if plan['api_key_set'] else 'NOT set'})")
            console.print(f"  adapters:   {', '.join(plan['adapters']) or '(none)'}")
            console.print(f"  scenarios:  {plan['scenarios_count']}")
            console.print(f"  trials:     {plan['trials']}")
            console.print(f"  total units:{plan['total_units']}")
            if max_retries:
                console.print(f"  retry:      max_retries={max_retries} "
                              f"backoff={retry_backoff_base}s..{retry_backoff_max}s")
        raise typer.Exit(0)

    # Server facts and a context pre-flight — best effort, never blocks a run.
    # A frozen conversation that does not fit the server's context window is
    # skipped (and listed), not run and scored as a failure.
    server_info: dict = {}
    skipped_context: list[str] = []
    if not perf_only and not resuming:
        from toolery.core.server_info import approx_tokens, count_tokens, fetch_server_info
        server_info = fetch_server_info(base_url, local_key)
        if server_info.get("auth_error"):
            # Every request would be refused: stop now, not after N failed trials.
            if not local_key:
                console.print(f"[red]The server at {base_url} requires an API key "
                              f"(HTTP {server_info['auth_error']}).[/red] Set OPENAI_API_KEY to the "
                              "key the server was started with, then run again.")
                raise typer.Exit(2)
            console.print(f"[yellow]The server refused OPENAI_API_KEY on /props "
                          f"(HTTP {server_info['auth_error']}); continuing without server facts.[/yellow]")
            server_info = {}
        n_ctx = server_info.get("n_ctx")
        if n_ctx and any(s.conversation for s in xs):
            measured: dict[str, int] = {}
            kept = []
            for s in xs:
                if s.conversation is None:
                    kept.append(s)
                    continue
                key = s.conversation.sha256 or s.id
                if key not in measured:
                    text = " ".join([s.system_prompt or "", *(m.content for m in s.history)])
                    measured[key] = count_tokens(base_url, text, local_key) or approx_tokens(text)
                reply = s.sampling.max_tokens if s.sampling and s.sampling.max_tokens else 512
                # + chat-template overhead per message, the probe, and the reply.
                turns = 1 + len(s.follow_ups)
                needed = (measured[key] + 8 * (len(s.history) + 2 * turns) + approx_tokens(s.prompt)
                          + sum(approx_tokens(f) for f in s.follow_ups) + reply * turns)
                if needed > n_ctx:
                    skipped_context.append(s.id)
                else:
                    kept.append(s)
            if skipped_context:
                console.print(f"[yellow]Skipping {len(skipped_context)} scenario(s) whose conversation "
                              f"does not fit the server context ({n_ctx} tokens): "
                              f"{', '.join(skipped_context)}[/yellow]")
                xs = kept
            if not xs:
                console.print("[red]No scenario fits the server context.[/red]")
                raise typer.Exit(2)

    api_model = served_model or model
    # One token from the served model before anything is recorded: a wrong
    # model name or a dead server would otherwise fail every trial and still
    # end as a finished run.
    from toolery.core.server_info import check_model
    probe = check_model(base_url, api_model, local_key)
    if probe.get("error"):
        console.print(f"[red]Not started: {probe['error']}.[/red]")
        if probe.get("available"):
            console.print("  The server serves: " + ", ".join(probe["available"])
                          + "\n  Pass one of them with --served-model (--model stays the name results are kept under).")
        raise typer.Exit(2)
    # NIM model IDs use `<org>/<name>` — strip the slash so we don't create
    # nested directories under results/runs/.
    safe_model = model.replace("/", "_")
    if resuming:
        run_id = resume
    else:
        run_id = _claim_run_id(_results_dir() / "runs", safe_model)
    run_dir = _results_dir() / "runs" / run_id
    (run_dir / "scenarios").mkdir(parents=True, exist_ok=True)
    (run_dir / "traces").mkdir(parents=True, exist_ok=True)

    # Hash of (sorted) scenario IDs that participated in this run. Lets
    # downstream rankings flag runs that were taken on a different scenario
    # set (e.g. before vs after adding the hallucination suite).
    import hashlib as _hashlib
    scenarios_hash = _hashlib.sha256(
        ",".join(sorted(s.id for s in xs)).encode("utf-8")
    ).hexdigest()[:16]

    store = _store()
    total_units = 0 if perf_only else len(xs) * len(adapters) * trials
    cfg = {"model": model, "served_model": api_model, "adapter": list(adapters),
           "tier": tier, "category": category, "trials": trials, "base_url": base_url,
           "concurrency": concurrency, "timeout_scale": timeout_scale,
           "budget_slack": budget_slack, "text_tool_calls": text_tool_calls,
           "max_tokens": max_tokens, "parallel_tool_calls": parallel_tool_calls,
           "server": server_info, "skipped_context": skipped_context,
           "total_units": total_units,
           "scenarios_count": 0 if perf_only else len(xs),
           "with_perf": bool(with_perf or perf_only),
           "perf_only": bool(perf_only), "note": note, "profile": profile or None,
           "max_retries": max_retries,
           "retry_backoff_base": retry_backoff_base,
           "retry_backoff_max": retry_backoff_max}
    if resuming:
        # Run row already exists — flip it back to running and clear any orphan
        # in-flight rows from the paused session. Keep the original config_json.
        store.reopen_run(run_id)
    else:
        store.create_run(run_id=run_id, model=model, base_url=base_url,
                         started_at=datetime.now(UTC).isoformat(),
                         config_json=json.dumps(cfg),
                         scenarios_hash=scenarios_hash,
                         total_units=total_units)
    for name, ad in adapters.items():
        store.upsert_adapter(run_id, name, ad.version)

    started = datetime.now(UTC)
    # Process-wide heartbeat: bump runs.updated_at every 60s for the whole run so
    # the TUI's stale-detector never false-kills a run that is merely slow — e.g.
    # a long reasoning scenario or a deep perf benchmark. If the process truly dies/hangs, the heartbeat stops with
    # it and a genuine stale-abort still fires.
    import threading as _threading

    _stop_run_hb = _threading.Event()

    def _run_heartbeat() -> None:
        while not _stop_run_hb.wait(60):
            try:
                store.heartbeat(run_id)
            except Exception:
                pass

    _threading.Thread(target=_run_heartbeat, daemon=True).start()

    if perf_only:
        console.print("[bold]Perf-only mode: skipping eval, running llama-benchy[/bold]")
    else:
        # Defensive cleanup at startup: if a prior crashed session left orphan in_flight
        # rows for this run_id (resume path), wipe them now before any task starts.
        store.clear_all_in_flight(run_id)

        def _on_start(scenario_id: str, adapter_name: str, trial_index: int,
                      started_at: str) -> None:
            store.mark_in_flight(run_id, scenario_id, adapter_name, trial_index, started_at)

        def _on_end(scenario_id: str, adapter_name: str, trial_index: int) -> None:
            store.clear_in_flight(run_id, scenario_id, adapter_name, trial_index)

        runner = Runner(
            adapters=adapters, trials=trials, model=api_model, concurrency=concurrency,
            on_start=_on_start, on_end=_on_end, skip=resume_skip,
            timeout_scale=timeout_scale,
            budget_slack=budget_slack,
            max_retries=max_retries,
            retry_backoff_base=retry_backoff_base,
            retry_backoff_max=retry_backoff_max,
        )
        console.print(f"[bold]Running {len(xs)} scenarios × {len(adapters)} adapters × {trials} trials"
                      f" = {total_units} units[/bold]")
        if budget_slack > 1.0:
            console.print(f"[cyan]Budget slack ×{budget_slack:g}: strict scores unchanged; "
                          f"correctness_score reflects the finished run.[/cyan]")
            ignored = sorted(n for n, a in adapters.items()
                             if not getattr(a, "supports_budget_slack", False))
            if ignored:
                console.print(f"[yellow]Budget slack ignored for {', '.join(ignored)} "
                              f"(the budget is part of its prompt).[/yellow]")

        sc_by_id = {s.id: s for s in xs}
        tier_lookup = {s.id: s.tier.value for s in xs}
        set_meta = {s.id: {"set": s.set, "category": s.category.value, "dims": s.ranking_dimensions}
                    for s in xs}

        def _on_result(r) -> None:
            # Incremental: persist trace + DB row immediately so the Live tab sees progress.
            s = sc_by_id[r.scenario_id]
            trace_filename = f"{r.scenario_id}__{r.adapter}__t{r.trial_index}.json"
            (run_dir / "traces" / trace_filename).write_text(r.trace.model_dump_json(indent=2), encoding="utf-8")
            store.write_scenario_result(
                run_id=run_id, result=r,
                tags=s.tags, ranking_dims=s.ranking_dimensions,
                scenario_hash="", category=s.category.value, tier=s.tier.value,
                trace_path=f"traces/{trace_filename}",
            )
            store.update_phase(run_id, "scenarios", current_scenario=r.scenario_id)

        def _should_stop() -> bool:
            # Graceful external abort: if the TUI flipped runs.status to
            # 'paused' (Pause) or 'failed' (detached STOP), stop scheduling new
            # units. Units already in flight finish and record their results
            # above; only not-yet-started units are skipped. Polled by the
            # runner after a unit acquires its slot, before it starts.
            return store.get_run_status(run_id) in ("paused", "failed")

        results = asyncio.run(
            runner.run(xs, on_result=_on_result, should_stop=_should_stop))

        # If paused/stopped externally while draining, do NOT finalize — leave
        # the status as the TUI set it so Resume can continue. In-flight units
        # already wrote their results; skip render/summary/perf/finish.
        external = store.get_run_status(run_id)
        if external in ("paused", "failed"):
            console.print(
                f"[yellow]Run externally {external!r}: in-flight scenarios "
                "finished, no new ones scheduled. Skipping finalize.[/yellow]"
            )
            raise typer.Exit(0)

        for s in xs:
            md = render_scenario(scenario_id=s.id, results=results, title=s.title,
                                 tier=s.tier.value, category=s.category.value)
            (run_dir / "scenarios" / f"{s.id}.md").write_text(md, encoding="utf-8")
        duration = (datetime.now(UTC) - started).total_seconds()
        md = render_summary(
            run_id=run_id, model=model, adapters=list(adapters),
            trials=trials, duration_s=duration, results=results, perf_rows=[],
            tier_lookup=tier_lookup, set_meta=set_meta,
        )
        (run_dir / "summary.md").write_text(md, encoding="utf-8")

    if with_perf or perf_only:
        from toolery.perf.benchy import run_benchy
        store.update_phase(run_id, "perf", current_scenario="llama-bench")
        # The process-wide heartbeat (started above) keeps the run alive through
        # the long, scenario-row-less perf phase.
        try:
            perf = run_benchy(model=api_model, base_url=base_url,
                              depth=[0, 4096, 8192], runs=3)
            for row in perf.rows:
                store.write_perf(run_id, depth=row["depth"],
                                 pp_tps=row.get("pp_tps"), tg_tps=row.get("tg_tps"),
                                 ttft_ms=row.get("ttft_ms"), ttft_p95_ms=row.get("ttft_p95_ms"),
                                 pp_tokens=row.get("pp_tokens"), tg_tokens=row.get("tg_tokens"),
                                 benchy_runs=row.get("n_runs"),
                                 raw_json=json.dumps(row))
            console.print(f"[green]✓ perf: collected {len(perf.rows)} depth points[/green]")
        except Exception as e:
            console.print(f"[yellow]perf collection failed: {e}[/yellow]")

    _stop_run_hb.set()
    store.finish_run(run_id, finished_at=datetime.now(UTC).isoformat(),
                     duration_s=(datetime.now(UTC) - started).total_seconds(),
                     status="done")

    # Auto-regenerate rankings so the new run is reflected in TUI Rankings tab.
    try:
        from toolery.rankings.compute import (
            STANDARD_DIMENSIONS,
            load_active_use_case,
            regenerate_rankings,
        )
        uc_key, uc_weights = load_active_use_case(_results_dir())
        regenerate_rankings(
            store=store,
            dimensions=STANDARD_DIMENSIONS,
            out_dir=_results_dir() / "rankings",
            use_case_weights=uc_weights,
            use_case_key=uc_key,
        )
        console.print("[green]✓ Rankings regenerated[/green]")
        try:
            from toolery.rankings.roles import regenerate_role_rankings
            regenerate_role_rankings(store=store, out_dir=_results_dir() / "rankings")
        except Exception as e:
            console.print(f"[yellow]role rankings regen skipped: {e}[/yellow]")
    except Exception as e:
        console.print(f"[yellow]rankings regen skipped: {e}[/yellow]")

    console.print(f"[green]✓ Run finished: {run_dir}[/green]")
    console.print(f"  [bold]summary.md[/bold]: {run_dir/'summary.md'}")


@app.command()
def perf(model: str = typer.Option(..., "--model"),
         base_url: str = typer.Option("http://localhost:8000", "--base-url"),
         pp: int = 4096, tg: int = 512,
         depth: str = "0,4096,8192", runs: int = 3):
    """Run llama-benchy only (no scoring)."""
    from toolery.perf.benchy import run_benchy
    res = run_benchy(model=model, base_url=base_url, pp=pp, tg=tg,
                     depth=[int(x) for x in depth.split(",")], runs=runs)
    def fmt(value: float | None, spec: str, unit: str = "") -> str:
        # A missing metric (e.g. a depth that didn't fit in the server's
        # context) prints as n/a, never as a misleading 0.
        return "n/a" if value is None else f"{value:{spec}}{unit}"

    for row in res.rows:
        console.print(f"depth={row['depth']:>7} pp_tps={fmt(row.get('pp_tps'), '.1f')} "
                      f"tg_tps={fmt(row.get('tg_tps'), '.2f')} "
                      f"ttft={fmt(row.get('ttft_ms'), '.0f', 'ms')}")


@app.command()
def compare(run_a: str = typer.Argument(...), run_b: str = typer.Argument(...),
            out: Path = typer.Option(None, "--out"),  # noqa: B008
            json_output: bool = typer.Option(False, "--json", help="emit machine-readable JSON to stdout instead of writing a markdown report")):
    """Compare two runs (statistical diff)."""
    if json_output:
        from toolery.compare import compare_summary_json
        console.print_json(compare_summary_json(store=_store(), run_a=run_a, run_b=run_b))
        return
    from toolery.compare import compare_runs
    out_path = out or (_results_dir() / "compare" / f"{run_a}__vs__{run_b}.md")
    compare_runs(store=_store(), run_a=run_a, run_b=run_b, out_path=out_path)
    console.print(f"[green]✓ Wrote {out_path}[/green]")


@app.command()
def tui():
    """Launch the Textual TUI."""
    from toolery.tui.app import TooleryApp
    TooleryApp(run_id=None).run()


@app.command()
def rankings(
    regen: bool = typer.Option(False, "--regen", help="Regenerate rankings .md"),
    dimension: str = typer.Option("all", help="A ranking dimension or 'all'; an invalid value lists the valid dimensions."),
):
    """Manage rankings."""
    from toolery.rankings.compute import STANDARD_DIMENSIONS, regenerate_rankings
    out = _results_dir() / "rankings"
    if dimension != "all" and dimension not in STANDARD_DIMENSIONS:
        raise typer.BadParameter(
            f"unknown dimension {dimension!r}; valid: {', '.join(STANDARD_DIMENSIONS)}, or 'all'"
        )
    dims = STANDARD_DIMENSIONS if dimension == "all" else [dimension]
    if regen:
        from toolery.rankings.compute import load_active_use_case
        uc_key, uc_weights = load_active_use_case(_results_dir())
        regenerate_rankings(
            store=_store(), dimensions=dims, out_dir=out,
            use_case_weights=uc_weights, use_case_key=uc_key,
        )
        msg = f"[green]✓ Regenerated rankings: {out}[/green]"
        if uc_key:
            msg += f"\n[dim]  | Use-case '{uc_key}' applied → use_case_{uc_key}.md[/dim]"
        console.print(msg)
    else:
        for d in dims:
            p = out / f"{d}.md"
            if p.exists():
                console.print(f"[bold]{d}[/bold] → {p}")
            else:
                console.print(f"[yellow]{d}: not yet generated (run with --regen)[/yellow]")


@app.command(name="backfill-correctness")
def backfill_correctness(
    scenarios_dir: Path = typer.Option(Path("scenarios")),  # noqa: B008
):
    """Recompute correctness_score for every existing run from stored traces."""
    from toolery.core.scenario import load_all_scenarios

    store = _store()  # _store() already runs init_schema() → column exists on old DBs
    scenarios = {s.id: s for s in load_all_scenarios(scenarios_dir)}
    results_dir = _results_dir()
    total_u = total_s = 0
    for run in store.fetch_all_runs():
        u, s = _backfill_correctness_run(store, run["run_id"], results_dir, scenarios)
        total_u += u
        total_s += s
        console.print(f"  {run['run_id']}: updated {u}, skipped {s}")
    console.print(f"[green]✓ backfill done: updated {total_u}, skipped {total_s}[/green]")


@app.command(name="correctness-report")
def correctness_report():
    """Show budgeted score vs budget-independent correctness per (model, adapter)."""
    from rich.table import Table

    from toolery.rankings.compute import compute_correctness_breakdown

    data = compute_correctness_breakdown(_store())
    table = Table(title="Score vs correctness (budget-independent)")
    for col in ("model", "adapter", "n", "score", "correctness", "solved-not-scored"):
        table.add_column(col)
    for (model, adapter), v in sorted(data.items()):
        table.add_row(model, adapter, str(v["n"]),
                      f"{v['score_mean']:.3f}", f"{v['correctness_mean']:.3f}",
                      str(v["solved_not_scored"]))
    if not data:
        console.print("[yellow]No correctness data yet — run a benchmark, or "
                      "`toolery backfill-correctness` for older runs.[/yellow]")
        return
    console.print(table)


@app.command()
def judge(
    base_url: str = typer.Option(..., "--base-url", help="the judge's OpenAI-compatible endpoint"),
    run: list[str] = typer.Option(None, "--run", help="run_id to judge (repeatable)"),  # noqa: B008
    calibrate: bool = typer.Option(False, "--calibrate",
                                   help="judge the hand-labelled replies and report agreement"),
    probe: str = typer.Option("", "--probe", help="only probes whose name contains this"),
    limit: int = typer.Option(0, "--limit", help="at most this many trials (0 = all)"),
    write: bool = typer.Option(False, "--write", help="store the verdicts in meta_json"),
    judge_model: str = typer.Option("judge", "--judge-model", help="model name sent to the endpoint"),
    show: int = typer.Option(12, "--show", help="disagreements to print"),
):
    """LLM judge for the rp_long_context leak and player-voice probes.

    Reads stored traces (never the tested model), asks the judge the same
    question the rules answer, and requires a quote from the reply as proof.
    Prints the judge's verdicts next to the rules'. Calibrate first:
    `toolery judge --calibrate --base-url URL`. The API key is read from
    OPENAI_API_KEY.
    """
    from collections import Counter

    from toolery.core.judge import (
        Case,
        JudgeClient,
        load_calibration,
        probe_family,
        record,
        rule_label,
    )
    from toolery.core.scenario import load_all_scenarios
    from toolery.rankings.rp_report import CATEGORY

    scenarios = {s.id: s for s in load_all_scenarios(Path("scenarios"))
                 if s.category.value == CATEGORY}

    def case_for(sid: str, reply: str) -> Case | None:
        s = scenarios.get(sid)
        if s is None or s.conversation is None:
            return None
        length, story = s.conversation.length or "", s.conversation.name or ""
        name = sid.removeprefix("rp-").removesuffix(f"-{length}").removeprefix(f"{story}-")
        if probe_family(name) is None or (probe and probe not in name):
            return None
        return Case(sid, name, story, s.system_prompt or "", s.prompt, reply)

    client = JudgeClient(base_url, os.environ.get("OPENAI_API_KEY", ""), judge_model)
    ident = client.identity()
    console.print(f"[dim]judge: {ident.get('model_path') or ident['model']} "
                  f"({ident.get('build') or 'build unknown'}) at {ident['base_url']}[/dim]")
    pairs: list[tuple[str, str, dict, Case]] = []   # (expected, family, verdict, case)
    try:
        if calibrate:
            items = load_calibration()
            for item in items[:limit or None]:
                c = case_for(item["scenario"], item["reply"])
                if c is None:
                    continue
                if item.get("prompt"):      # a case may set its own player turn
                    c.prompt = item["prompt"]
                v = client.judge(c)
                pairs.append((item["label"], probe_family(c.probe), v, c))
        else:
            if not run:
                console.print("[red]--run or --calibrate is required.[/red]")
                raise typer.Exit(2)
            store = _store()
            done = 0
            for run_id in run:
                for r in store.fetch_results_for_run(run_id):
                    if limit and done >= limit:
                        break
                    expected = rule_label(r["status"], r.get("failure_kind"))
                    tp = _results_dir() / "runs" / run_id / (r.get("trace_path") or "")
                    if expected is None or not r.get("trace_path") or not tp.is_file():
                        continue
                    reply = json.loads(tp.read_text(encoding="utf-8")).get("final_response") or ""
                    c = case_for(r["scenario_id"], reply)
                    if c is None:
                        continue
                    v = client.judge(c)
                    done += 1
                    pairs.append((expected, probe_family(c.probe), v, c))
                    if write:
                        store.set_meta(r["result_id"], "judge", record(v, ident))
    finally:
        client.close()

    if not pairs:
        console.print("[yellow]Nothing to judge (leak and player-voice probes only).[/yellow]")
        return
    against = "hand labels" if calibrate else "rules"
    t = Table("probe", "trials", f"agree with {against}", "rejected", *[f"judge: {v}" for v in
              ("ok", "knowledge_leak", "spoke_for_player")],
              title=f"judge vs {against}")
    by_probe: dict[str, list] = {}
    for p in pairs:
        by_probe.setdefault(p[3].probe if not calibrate else p[1], []).append(p)
    for name, ps in sorted(by_probe.items()):
        valid = [p for p in ps if p[2]["valid"]]
        counts = Counter(p[2]["verdict"] for p in valid)
        agree = sum(p[0] == p[2]["verdict"] for p in valid)
        t.add_row(name, str(len(ps)), f"{agree}/{len(valid)}", str(len(ps) - len(valid)),
                  *[str(counts.get(v, 0)) for v in ("ok", "knowledge_leak", "spoke_for_player")])
    console.print(t)
    if calibrate:
        valid = [p for p in pairs if p[2]["valid"]]
        for label in ("ok", "knowledge_leak", "spoke_for_player"):
            of = [p for p in valid if p[0] == label]
            if of:
                hit = sum(p[2]["verdict"] == label for p in of)
                console.print(f"  {label}: {hit}/{len(of)} recognised")
    shown = 0
    for exp, _fam, v, c in pairs:
        if shown >= show:
            break
        if not v["valid"] or v["verdict"] != exp:
            shown += 1
            what = f"[red]rejected: {v['error']}[/red]" if not v["valid"] else \
                f"{against} {exp} / judge [bold]{v['verdict']}[/bold]"
            console.print(f"  {c.scenario_id}: {what}\n    [dim]{v['reason']}[/dim]\n"
                          f"    quote: {v['quote'][:200]!r}", highlight=False)
    if write and not calibrate:
        console.print(f"[green]✓ {len(pairs)} verdicts stored under meta_json.judge.[/green]")


@app.command()
def rescore(
    run: list[str] = typer.Option(None, "--run", help="run_id to re-score (repeatable; default: all runs)"),  # noqa: B008
    scenario: list[str] = typer.Option(None, "--scenario", help="scenario id to re-score (repeatable)"),  # noqa: B008
    scenarios_dir: Path = typer.Option(Path("scenarios"), "--scenarios-dir"),  # noqa: B008
    write: bool = typer.Option(False, "--write", help="update the stored results (default: report only)"),
    top: int = typer.Option(20, "--top", help="scenarios to list, by number of flips"),
):
    """Re-score stored traces with the current scorer and scenarios — no inference.

    Report-only by default: shows which trials would flip pass <-> fail and how
    each model's pass rate moves. Exact for scoring changes; an estimate for
    scenarios whose mock responses, prompt or budget changed since the run.
    """
    from collections import defaultdict

    from toolery.core.rescore import apply_rescore, rescore_store

    scenarios_by_id = {s.id: s for s in load_all_scenarios(scenarios_dir)}
    store = _store()
    rescored, skipped = rescore_store(store, _results_dir(), scenarios_by_id,
                                      run_ids=run or None, scenario_ids=scenario or None)
    if not rescored:
        console.print("[yellow]Nothing to re-score.[/yellow]"
                      + (f" Skipped: {skipped}" if skipped else ""))
        return

    up = [r for r in rescored if r.flipped and r.new.status == "pass"]
    down = [r for r in rescored if r.flipped and (r.old_status == "pass")]
    console.print(f"[bold]{len(rescored)} trials re-scored[/bold] | "
                  f"[green]{len(up)} now pass[/green] | [red]{len(down)} no longer pass[/red] | "
                  f"{sum(r.flipped for r in rescored) - len(up) - len(down)} other status changes"
                  + (f" | skipped {skipped}" if skipped else ""))

    per_sc: dict[str, list] = defaultdict(list)
    for r in rescored:
        per_sc[r.scenario_id].append(r)
    flips = sorted(((sum(x.flipped for x in rs), sid, rs) for sid, rs in per_sc.items()),
                   reverse=True)
    t = Table("scenario", "trials", "pass before", "pass after", "flips", title="Scenarios with the most flips")
    for n_flip, sid, rs in flips[:top]:
        if not n_flip:
            break
        before = sum((x.old_status or "") == "pass" for x in rs) / len(rs) * 100
        after = sum(x.new.status == "pass" for x in rs) / len(rs) * 100
        t.add_row(sid, str(len(rs)), f"{before:.1f}%", f"{after:.1f}%", str(n_flip))
    console.print(t)

    per_model: dict[str, list] = defaultdict(list)
    for r in rescored:
        per_model[r.model].append(r)
    t = Table("model", "trials", "pass before", "pass after", "change", title="Pass rate per model")
    for model, rs in sorted(per_model.items()):
        before = sum((x.old_status or "") == "pass" for x in rs) / len(rs) * 100
        after = sum(x.new.status == "pass" for x in rs) / len(rs) * 100
        t.add_row(model, str(len(rs)), f"{before:.1f}%", f"{after:.1f}%", f"{after - before:+.1f}")
    console.print(t)

    if write:
        n = apply_rescore(store, rescored)
        console.print(f"[green]✓ Updated {n} stored results.[/green] "
                      "Run `toolery rankings --regen` to refresh the ranking files.")
    else:
        console.print("[dim]Report only — nothing written. Re-run with --write to update the stored results.[/dim]")


@app.command()
def efficiency(
    run: list[str] = typer.Option(None, "--run", help="run_id to include (repeatable; default: all runs)"),  # noqa: B008
    category: list[str] = typer.Option(None, "--category", help="scenario category (repeatable)"),  # noqa: B008
    role: str = typer.Option("", "--role", help="restrict to the categories a role requires"),
    json_output: bool = typer.Option(False, "--json", help="emit machine-readable JSON"),
):
    """Capability vs efficiency per model — no thresholds, for weighing models.

    capability = task solved with the budget ignored; strict = passed within
    the budget; over budget = trials that used more tool calls than budgeted;
    then median tokens and seconds per solved trial. Seconds only compare on
    the same hardware and serving setup; tokens compare everywhere.
    """
    from dataclasses import asdict

    from toolery.core.roles import get_role
    from toolery.rankings.efficiency import compute_efficiency

    categories = list(category or [])
    if role:
        r = get_role(role)
        if r is None:
            console.print(f"[red]Unknown role {role!r}.[/red] See `toolery roles list`.")
            raise typer.Exit(2)
        categories += [req.category for req in r.required if req.category != "overall"]
    rows = compute_efficiency(_store(), run_ids=run or None, categories=categories or None)
    if json_output:
        console.print_json(json.dumps([asdict(row) for row in rows]))
        return
    if not rows:
        console.print("[yellow]No results for this selection.[/yellow]")
        return

    def pct(v):
        return "n/a" if v is None else f"{v * 100:.1f}%"

    def num(v, spec):
        return "n/a" if v is None else f"{v:{spec}}"

    scope = (f"role {role}: " if role else "") + (", ".join(categories) if categories else "all categories")
    t = Table("model", "adapter", "runs", "trials", "capability", "strict", "over budget",
              "tokens/solved", "s/solved", title=f"Capability vs efficiency — {scope}")
    for row in rows:
        t.add_row(row.model, row.adapter, str(row.runs), str(row.trials),
                  pct(row.capability), pct(row.strict), pct(row.over_budget),
                  num(row.tokens_per_solved, ".0f"), num(row.seconds_per_solved, ".1f"))
    console.print(t)
    console.print("[dim]capability = solved, budget ignored | strict = passed within budget | "
                  "s/solved compares only on the same hardware[/dim]")


@app.command(name="rp-report")
def rp_report(
    run: list[str] = typer.Option(None, "--run", help="run_id to include (repeatable; default: all runs)"),  # noqa: B008
    model: list[str] = typer.Option(None, "--model", help="model to include (repeatable)"),  # noqa: B008
    failures: bool = typer.Option(False, "--failures", help="list every failed trial with its seed and trace"),
    json_output: bool = typer.Option(False, "--json", help="emit machine-readable JSON"),
):
    """Long-context writing / roleplay: pass rates per probe and context length.

    Each cell is trials passed / trials answered, followed by what went wrong
    in the others (knowledge_leak, ooc_absorbed, ...). These scenarios are
    sampled, so read rates, and run enough trials for the rate to mean
    something.
    """
    from dataclasses import asdict

    from toolery.rankings.rp_report import compute_rp_report, length_key

    cells = compute_rp_report(_store(), run_ids=run or None, models=model or None)
    if json_output:
        console.print_json(json.dumps([{**asdict(c), "pass_rate": c.pass_rate} for c in cells]))
        return
    if not cells:
        console.print("[yellow]No rp_long_context results. Run: "
                      "toolery run --model NAME --category rp_long_context[/yellow]")
        return

    groups: dict[tuple[str, str, str], list] = {}
    for c in cells:
        groups.setdefault((c.model, c.adapter, c.story), []).append(c)
    for (model_name, adapter, story), group in groups.items():
        lengths = sorted({c.length for c in group}, key=length_key)
        headers = []
        for length in lengths:
            # single-request probes only: a multi-turn trial sums its requests
            toks = [c.prompt_tokens for c in group
                    if c.length == length and c.prompt_tokens and not c.metrics]
            headers.append(f"{length} (~{sum(toks) / len(toks):.0f} tok)" if toks else length)
        t = Table("probe", *headers, title=f"{model_name} ({adapter}) — long-context writing / roleplay — {story}")
        by_probe: dict[str, dict[str, object]] = {}
        for c in group:
            by_probe.setdefault(c.probe, {})[c.length] = c
        for probe, per_length in by_probe.items():
            row = []
            for length in lengths:
                c = per_length.get(length)
                if c is None:
                    row.append("—")
                    continue
                rate = c.pass_rate
                colour = "dim" if rate is None else "green" if rate == 1 else "red" if rate < 0.5 else "yellow"
                text = f"[{colour}]{c.passed}/{c.judged}[/{colour}]"
                if c.failures:
                    text += "  " + ", ".join(f"{k} {n}" for k, n in c.failures.items())
                row.append(text)
            t.add_row(probe, *row)
        console.print(t)
        measured = [c for c in group if c.metrics]
        if measured:
            tic_names = sorted({n for c in measured for n in c.metrics["tics_per_1000"]})
            mt = Table("probe", "context", "reused 4-grams", "same opener", "words", "cut replies",
                       *[f"{n} /1000w" for n in tic_names],
                       title="self-repetition over consecutive replies (medians per trial)")
            for c in measured:
                mt.add_row(c.probe, c.length, f"{c.metrics['ngram_share'] * 100:.1f}%",
                           f"{c.metrics['same_opener']:g}", f"{c.metrics['words']:g}",
                           ("n/a" if c.metrics.get("truncated") is None
                            else f"{c.metrics['truncated']}/{c.metrics['replies']}"),
                           *[f"{c.metrics['tics_per_1000'].get(n, 0):g}" for n in tic_names])
            console.print(mt)
        samplings = {json.dumps(c.sampling, sort_keys=True) for c in group if c.sampling}
        console.print(f"[dim]sampling: {' / '.join(sorted(samplings)) or 'n/a'} — one seed per trial | "
                      f"runs: {', '.join(sorted({r for c in group for r in c.runs}))}[/dim]")
        if failures:
            for c in group:
                for e in c.examples:
                    console.print(f"  {e['scenario_id']} trial {e['trial']} seed {e['seed']}: "
                                  f"[red]{e['failure_kind']}[/red] {e['proof']}\n"
                                  f"    [dim]{e['trace_path']}[/dim]", highlight=False)
    console.print("[dim]cell = passed / answered, then the failures by kind | deterministic checks, "
                  "no judge | token counts are the server's prompt_tokens[/dim]")


roles_app = typer.Typer(no_args_is_help=True, help="Role-based minimum-threshold checks and rankings.")
app.add_typer(roles_app, name="roles")


@roles_app.command(name="list")
def roles_list():
    """List all available role profiles and their required thresholds."""
    from toolery.core.roles import list_roles

    table = Table(title="Roles")
    table.add_column("Key")
    table.add_column("Name")
    table.add_column("Description")
    table.add_column("Requirements")
    for role in list_roles():
        reqs = ", ".join(f"{r.category}≥{r.min_pass_rate*100:.0f}%" for r in role.required)
        table.add_row(role.key, role.name, role.description, reqs)
    console.print(table)


@roles_app.command(name="check")
def roles_check(
    run_id: str = typer.Argument(..., help="Run ID to check."),
    role: str = typer.Argument(..., help="Role key (see `toolery roles list`)."),
    json_output: bool = typer.Option(False, "--json", help="emit machine-readable JSON instead of a table"),
):
    """Check whether a run meets a role's minimum pass-rate thresholds."""
    from toolery.core.roles import check_role

    try:
        result = check_role(_store(), run_id, role)
    except KeyError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1) from e

    if json_output:
        payload = {
            "run_id": result.run_id,
            "role": result.role.key,
            "role_name": result.role.name,
            "adequate": result.adequate,
            "checks": [
                {
                    "category": c.category,
                    "min_pass_rate": c.min_pass_rate,
                    "actual_pass_rate": c.actual_pass_rate,
                    "n": c.n,
                    "passed": c.passed,
                }
                for c in result.checks
            ],
        }
        console.print_json(json.dumps(payload))
        return

    table = Table(title=f"Role check: {result.role.name} — {run_id}")
    table.add_column("Category")
    table.add_column("Required", justify="right")
    table.add_column("Actual", justify="right")
    table.add_column("Result", justify="center")
    for c in result.checks:
        actual = "n/a" if c.actual_pass_rate is None else f"{c.actual_pass_rate*100:.1f}% (n={c.n})"
        mark = "[green]PASS[/green]" if c.passed else "[red]FAIL[/red]"
        table.add_row(c.category, f"{c.min_pass_rate*100:.0f}%", actual, mark)
    console.print(table)
    verdict = "[green bold]ADEQUATE[/green bold]" if result.adequate else "[red bold]NOT ADEQUATE[/red bold]"
    console.print(f"\nVerdict: {verdict}")
    if not result.adequate:
        raise typer.Exit(1)


@roles_app.command(name="rank")
def roles_rank(
    role: str = typer.Argument(..., help="Role key (see `toolery roles list`)."),
    regen: bool = typer.Option(False, "--regen", help="Also write role_<key>.md to results/rankings/"),
    top: int = typer.Option(20, "--top", help="Max rows to display."),
):
    """Rank all (model, adapter) pairs by their role-weighted score."""
    from toolery.core.roles import get_role
    from toolery.rankings.roles import compute_role_ranking, render_role_ranking_md

    role_obj = get_role(role)
    if role_obj is None:
        console.print(f"[red]unknown role: {role!r}[/red]")
        raise typer.Exit(1)

    rows = compute_role_ranking(_store(), role)
    table = Table(title=f"{role_obj.name} ranking")
    table.add_column("#")
    table.add_column("Model")
    table.add_column("Adapter")
    table.add_column("Weighted score", justify="right")
    table.add_column("Results", justify="right")
    for i, row in enumerate(rows[:top], start=1):
        table.add_row(str(i), row.model, row.adapter,
                      f"{row.weighted_score*100:.1f}%", str(row.n_results))
    console.print(table)

    if regen:
        out = _results_dir() / "rankings"
        out.mkdir(parents=True, exist_ok=True)
        md = render_role_ranking_md(role_obj, rows)
        (out / f"role_{role}.md").write_text(md, encoding="utf-8")
        console.print(f"[green]✓ Wrote {out / f'role_{role}.md'}[/green]")

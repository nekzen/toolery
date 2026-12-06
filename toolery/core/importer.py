"""Bring another machine's toolery results into this one: the runs this
database does not have yet, with their results, speed measurements and trace
folders. Runs already here (same run_id) are never touched."""

from __future__ import annotations

import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from toolery.core.store import Store

# Tables keyed by run_id, copied in this order (the run row first).
TABLES = ("runs", "adapters_in_run", "scenario_results", "perf_results")


@dataclass
class ImportReport:
    imported: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)       # already here
    traces_copied: int = 0


def _columns(c: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [r[1] for r in c.execute(f"PRAGMA {schema}.table_info({table})").fetchall()]


def import_runs(src_dir: Path, dst_dir: Path, dry_run: bool = False) -> ImportReport:
    src_db, dst_db = src_dir / "runs.db", dst_dir / "runs.db"
    if not src_db.exists():
        raise FileNotFoundError(f"no runs.db in {src_dir}")
    if src_db.resolve() == dst_db.resolve():
        raise ValueError("source and destination are the same database")
    Store(dst_db).init_schema()               # the destination at the current schema
    rep = ImportReport()
    con = sqlite3.connect(dst_db)
    try:
        con.execute("ATTACH DATABASE ? AS src", (str(src_db),))
        mine = {r[0] for r in con.execute("SELECT run_id FROM main.runs")}
        theirs = [r[0] for r in con.execute("SELECT run_id FROM src.runs ORDER BY started_at")]
        for run_id in theirs:
            (rep.skipped if run_id in mine else rep.imported).append(run_id)
        if dry_run or not rep.imported:
            return rep
        with con:
            for table in TABLES:
                src_cols = set(_columns(con, "src", table))
                # Older databases lack newer columns: copy what both have; a
                # result's own id is renumbered here.
                cols = [col for col in _columns(con, "main", table) if col in src_cols and col != "result_id"]
                if not cols:
                    continue
                names = ", ".join(cols)
                marks = ",".join("?" * len(rep.imported))
                con.execute(f"INSERT INTO main.{table} ({names}) SELECT {names} FROM src.{table} "
                            f"WHERE run_id IN ({marks})", rep.imported)
    finally:
        con.close()
    for run_id in rep.imported:
        src_run, dst_run = src_dir / "runs" / run_id, dst_dir / "runs" / run_id
        if src_run.is_dir() and not dst_run.exists():
            shutil.copytree(src_run, dst_run)
            rep.traces_copied += 1
    return rep

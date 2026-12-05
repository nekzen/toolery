"""Named measurement profiles (profiles.yaml, and the user's own
profiles.local.yaml): a profile sets `toolery run` options, so that a
measurement is one word instead of twenty arguments. Any option given on the
command line wins over the profile."""

from __future__ import annotations

from pathlib import Path

import yaml

# Profile key -> type, for the run options a profile may set.
KEYS: dict[str, type] = {
    "category": str, "tier": str, "trials": int, "concurrency": int, "timeout_scale": float,
    "budget_slack": float, "max_tokens": int, "parallel_tool_calls": bool, "base_url": str,
}


def _read(path: Path) -> dict[str, dict]:
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}


def load_profiles(path: Path = Path("profiles.yaml"), local: Path | None = None) -> dict[str, dict]:
    """The shared profiles, then the user's own (profiles.local.yaml beside
    them, never committed): a local profile adds a new name, or replaces a
    shared one of the same name entirely."""
    local = local if local is not None else path.with_name("profiles.local.yaml")
    data = {**_read(path), **_read(local)}
    for name, prof in data.items():
        unknown = set(prof) - set(KEYS) - {"description"}
        if unknown:
            raise ValueError(f"profile {name!r}: unknown keys {sorted(unknown)} (allowed: {sorted(KEYS)})")
    return data


def settings(profile: dict, explicit: set[str]) -> dict:
    """The run options a profile sets, minus those given on the command line,
    converted to their option types (a category list becomes 'a,b,c')."""
    out = {}
    for key, value in profile.items():
        if key == "description" or key in explicit:
            continue
        if key == "category" and isinstance(value, list):
            value = ",".join(value)
        out[key] = KEYS[key](value)
    return out

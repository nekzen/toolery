"""toolery.env: the server address and the API key, set once instead of on
every command line.

The file sits next to profiles.yaml, is never committed (.gitignore), and is
read at startup. Lines:

    include ~/path/to/secrets.env       # read another KEY=VALUE file first
    TOOLERY_BASE_URL=http://localhost:8000
    OPENAI_API_KEY=$MY_SERVER_KEY       # $VAR and ${VAR} are expanded

A variable already set in the environment wins over the file. Only plain
KEY=VALUE lines (with an optional `export `) are understood: nothing is
executed.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

LINE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


def _parse(path: Path, seen: set[Path], found: dict[str, str]) -> None:
    path = path.expanduser()
    if path in seen or not path.exists():
        return
    seen.add(path)
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("include "):
            _parse(Path(line[len("include "):].strip()), seen, found)
            continue
        m = LINE.match(line)
        if not m:
            continue
        value = m.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        # Expand against what is known so far: the environment, then the file.
        value = re.sub(r"\$\{(\w+)\}|\$(\w+)",
                       lambda v: os.environ.get(v.group(1) or v.group(2),
                                                found.get(v.group(1) or v.group(2), "")), value)
        found[m.group(1)] = value


def load(path: Path = Path("toolery.env")) -> dict[str, str]:
    """Read the file (and its includes) and set the variables the environment
    does not already have. Returns the names it set."""
    found: dict[str, str] = {}
    _parse(path, set(), found)
    set_now = {}
    for key, value in found.items():
        if key not in os.environ:
            os.environ[key] = value
            set_now[key] = value
    return set_now

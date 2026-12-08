"""Answers for harmless shell commands (echo, pwd, whoami...) that no
scenario rule covers. A careful model checks that the shell works before
trusting it; a catch-all "no such file" to `echo hello` tells it the
environment is broken, and it probes until the budget runs out."""
from __future__ import annotations

import re
import shlex

SHELL_TOOLS = {"bash_exec": "command", "run_bash": "cmd"}

_FIXED = {
    "whoami": "user", "id": "uid=1000(user) gid=1000(user) groups=1000(user)",
    "hostname": "sandbox", "uname": "Linux", "date": "Mon Dec  7 12:00:00 UTC 2026",
    "true": "", ":": "", "env": "HOME=/home/user\nPATH=/usr/local/bin:/usr/bin:/bin\nSHELL=/bin/bash",
}


def _one(part: str, cwd: str) -> str | None:
    part = part.strip()
    if not part:
        return ""
    if re.search(r"[$`|<>*?]", part):
        return None
    try:
        words = shlex.split(part)
    except ValueError:
        return None
    head, rest = words[0], words[1:]
    if head == "echo":
        rest = [w for w in rest if w not in ("-n", "-e")]
        return " ".join(rest)
    if head == "pwd" and not rest:
        return cwd
    if head == "uname":
        return "Linux sandbox 6.8.0 x86_64 GNU/Linux" if rest else "Linux"
    if head in _FIXED and not rest:
        return _FIXED[head]
    return None


def shell_basics(command: str, cwd: str | None = None) -> str | None:
    """stdout for a command made only of harmless parts (joined by ;, &&,
    || or newlines), or None when any part is something else."""
    if not command or len(command) > 300:
        return None
    out = []
    for part in re.split(r"&&|\|\||;|\n", command):
        r = _one(part, cwd or "/workspace")
        if r is None:
            return None
        if part.strip():
            out.append(r)
    return "\n".join(out) + "\n" if out else None

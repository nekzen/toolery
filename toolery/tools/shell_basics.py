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


_WHICH = {w: f"/usr/bin/{w}" for w in ("python", "python3", "pip", "pip3", "pytest", "bash", "sh", "git")}
_PY_VERSION = "3.12.3 (main, Nov  6 2026, 10:12:41) [GCC 14.2.0]"


def _python(rest: list[str]) -> str | None:
    """`python --version`, and `python -c` code that only prints a literal
    or the version: the interpreter works."""
    if rest in (["--version"], ["-V"]):
        return "Python 3.12.3"
    if len(rest) != 2 or rest[0] != "-c":
        return None
    code = rest[1].strip().rstrip(";").strip()
    m = re.fullmatch(r"""print\(\s*(['"])(.*?)\1\s*\)""", code)
    if m:
        return m.group(2)
    if re.fullmatch(r"import\s+sys\s*;\s*print\(\s*sys\.version\s*\)", code):
        return _PY_VERSION
    if re.fullmatch(r"import\s+sys\s*;\s*print\(\s*sys\.executable\s*\)", code):
        return "/usr/bin/python3"
    return None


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
    if head in ("python", "python3"):
        return _python(rest)
    if head == "which" and rest and all(w in _WHICH for w in rest):
        return "\n".join(_WHICH[w] for w in rest)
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


def split_parts(command: str) -> list[str]:
    """Split a command line on ;, &&, || and newlines outside quotes."""
    return [p for _, p in split_ops(command)]


def split_ops(command: str) -> list[tuple[str, str]]:
    """Like split_parts, with the operator before each part (";" for the
    first): `a && b || c` -> [(";", a), ("&&", b), ("||", c)]."""
    parts, cur, quote, i, op = [], [], None, 0, ";"
    while i < len(command):
        ch = command[i]
        if quote:
            if ch == "\\" and quote == '"' and i + 1 < len(command):
                cur.append(command[i:i + 2])
                i += 2
                continue
            if ch == quote:
                quote = None
            cur.append(ch)
        elif ch == "\\" and i + 1 < len(command):
            cur.append(command[i:i + 2])   # an escaped character, e.g. find's \;
            i += 2
            continue
        elif ch == "#" and (not cur or "".join(cur)[-1:].isspace()):
            while i < len(command) and command[i] != "\n":   # a comment, to the end of the line
                i += 1
            continue
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch in ";\n" or command.startswith(("&&", "||"), i):
            parts.append((op, "".join(cur)))
            cur = []
            op = ";" if ch in ";\n" else command[i:i + 2]
            i += 1 if ch in ";\n" else 2
            continue
        else:
            cur.append(ch)
        i += 1
    parts.append((op, "".join(cur)))
    return parts


def shell_basics(command: str, cwd: str | None = None) -> str | None:
    """stdout for a command made only of harmless parts (joined by ;, &&,
    || or newlines), or None when any part is something else."""
    if not command or len(command) > 300:
        return None
    out = []
    for part in split_parts(command):
        r = _one(part, cwd or "/workspace")
        if r is None:
            return None
        if part.strip():
            out.append(r)
    return "\n".join(out) + "\n" if out else None

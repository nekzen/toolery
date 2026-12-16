"""A small read-only filesystem for scenario worlds.

A scenario lists its files once (`files: {path: content}`, relative to the
workspace); the mock runtime then answers the usual looking-around commands
on its own, with the model's edits applied: cat / head / tail, ls, find,
tree, grep, wc, file, git ls-files, git show REV:PATH, cd, and simple pipes
into head / tail / grep / sort / wc / cat. A command it does not know gets
None, and the scenario's rules (or catch-all) answer as before.

Nothing here runs code. Files change only by replaying the model's edits
(`apply_edits`): edit tools, and in-place `sed -i` / `perl -pi -e`
substitutions from the shell (alone, through find -exec or xargs, or in a
loop).
"""
from __future__ import annotations

import fnmatch
import posixpath
import re
import shlex

ROOTS = ("/workspace/", "/home/user/", "~/")
EDIT_TOOLS = ("edit_file", "write_file")
_PAIRS = (("find", "replace"), ("old_string", "new_string"), ("old_str", "new_str"))


def norm(path: str) -> str:
    """Workspace-relative form of a path: '/workspace/src/a.py' → 'src/a.py'."""
    p = path.strip().strip("'\"")
    for r in ROOTS:
        if p.startswith(r):
            p = p[len(r):]
    if p in ("/workspace", "/home/user", "~"):
        p = "."
    p = posixpath.normpath(p) if p else "."
    return "." if p in ("", ".") else p.lstrip("./") if p.startswith("./") else p


def apply_edits(files: dict[str, str], history: list[tuple[str, dict]]) -> dict[str, str]:
    """The files as the model's edits left them."""
    out = dict(files)
    for tool, a in history:
        if tool in ("bash_exec", "run_bash"):
            out = _shell_edits(out, str(a.get("command") or a.get("cmd") or ""))
            continue
        if tool not in EDIT_TOOLS or not isinstance(a.get("path"), str):
            continue
        p = norm(a["path"])
        text = out.get(p)
        if isinstance(a.get("content"), str) and isinstance(a.get("find"), str) and "replace" not in a:
            if text is not None and a["find"] and a["find"] in text:
                out[p] = text.replace(a["find"], a["content"], 1)
            continue
        if isinstance(a.get("content"), str):
            out[p] = a["content"]
            continue
        for old, new in _PAIRS:
            if isinstance(a.get(old), str) and isinstance(a.get(new), str):
                if text is not None and a[old] and a[old] in text:
                    out[p] = text.replace(a[old], a[new], 1)
                break
    return out


class FS:
    def __init__(self, files: dict[str, str], base: dict[str, str] | None = None):
        self.files = {norm(k): v for k, v in files.items()}
        # The files as committed, for `git diff` / `git status` (None: unknown).
        self.base = {norm(k): v for k, v in base.items()} if base is not None else None
        dirs = {"."}
        for f in self.files:
            d = posixpath.dirname(f)
            while d and d not in dirs:   # dirname("/") is "/": stop on a repeat
                dirs.add(d)
                d = posixpath.dirname(d)
        self.dirs = dirs

    # -- lookups -------------------------------------------------------
    def is_dir(self, p: str) -> bool:
        return norm(p) in self.dirs

    def children(self, d: str) -> list[str]:
        d = norm(d)
        pre = "" if d == "." else d + "/"
        names = set()
        for f in list(self.files) + list(self.dirs):
            if f != "." and f.startswith(pre) and f != d:
                rest = f[len(pre):]
                names.add(rest.split("/")[0] + ("/" if "/" in rest or f in self.dirs and "/" not in rest
                                                  and f in self.dirs else ""))
        return sorted(n for n in names if n not in ("", "/"))

    def under(self, d: str) -> list[str]:
        d = norm(d)
        pre = "" if d == "." else d + "/"
        return sorted(f for f in self.files if f.startswith(pre))

    def expand(self, arg: str) -> list[str]:
        """A path argument with globs expanded (files and directories)."""
        p = norm(arg)
        if any(c in p for c in "*?["):
            segs = p.split("/")   # a shell glob never crosses "/" (no globstar)
            hits = sorted(x for x in list(self.files) + sorted(self.dirs)
                          if len(x.split("/")) == len(segs)
                          and all(fnmatch.fnmatchcase(a, b) for a, b in zip(x.split("/"), segs, strict=True)))
            return hits or [p]
        return [p]

    # -- commands --------------------------------------------------------
    def cat(self, args: list[str]) -> tuple[str, str, int]:
        paths = [a for a in args if not a.startswith("-")]
        out, err, code = [], [], 0
        for a in paths:
            for p in self.expand(a):
                if p in self.files:
                    out.append(self.files[p])
                elif self.is_dir(p):
                    err.append(f"cat: {a}: Is a directory\n")
                    code = 1
                else:
                    err.append(f"cat: {a}: No such file or directory\n")
                    code = 1
        return "".join(t if t.endswith("\n") or not t else t + "\n" for t in out), "".join(err), code

    def headtail(self, cmd: str, args: list[str]) -> tuple[str, str, int] | None:
        n, paths, i, plus = 10, [], 0, False
        while i < len(args):
            a = args[i]
            if a in ("-n", "--lines") and i + 1 < len(args):
                n = abs(int(args[i + 1].lstrip("+"))) if args[i + 1].lstrip("+-").isdigit() else n
                plus = args[i + 1].startswith("+")
                i += 2
                continue
            if re.fullmatch(r"-n\+\d+|\+\d+", a):
                n, plus = int(a.lstrip("-n+")), True
                i += 1
                continue
            if re.fullmatch(r"-n?\d+", a):
                n = int(a.lstrip("-n"))
            elif a.startswith("-c"):
                return None
            elif not a.startswith("-"):
                paths.append(a)
            i += 1
        out, err, code = [], [], 0
        many = len(paths) > 1
        for a in paths:
            for p in self.expand(a):
                if p not in self.files:
                    err.append(f"{cmd}: cannot open '{a}' for reading: No such file or directory\n")
                    code = 1
                    continue
                lines = self.files[p].splitlines(keepends=True)
                part = (lines[:n] if cmd == "head" else lines[max(n, 1) - 1:] if plus
                        else lines[-n:] if n else [])
                if many:
                    out.append(f"==> {p} <==\n")
                out.append("".join(part))
        return "".join(out), "".join(err), code

    def sed_print(self, script: str, paths: list[str]) -> tuple[str, str, int] | None:
        """`sed -n '5,20p' file`, `sed -n '3p'`, `sed -n '/re/p'`."""
        m = re.fullmatch(r"(\d+|\$)(?:,(\d+|\$))?p|/((?:\\.|[^/])*)/p", script.strip())
        if not m:
            return None
        out, err, code = [], [], 0
        for a in paths:
            for p in self.expand(a):
                if p not in self.files:
                    err.append(f"sed: can't read {a}: No such file or directory\n")
                    code = 2
                    continue
                lines = self.files[p].splitlines(keepends=True)
                if m.group(3) is not None:
                    try:
                        rx = re.compile(_bre_to_py(m.group(3)))
                    except re.error:
                        return None
                    out += [ln for ln in lines if rx.search(ln)]
                    continue
                last = len(lines)
                lo = last if m.group(1) == "$" else int(m.group(1))
                hi = lo if m.group(2) is None else last if m.group(2) == "$" else int(m.group(2))
                out += lines[max(lo, 1) - 1:hi]
        return "".join(out), "".join(err), code

    def ls(self, args: list[str]) -> tuple[str, str, int]:
        flags = "".join(a[1:] for a in args if a.startswith("-") and not a.startswith("--"))
        paths = [a for a in args if not a.startswith("-")] or ["."]
        long, rec = "l" in flags, "R" in flags

        def entry(d: str, name: str) -> str:
            full = norm(posixpath.join(d, name.rstrip("/")))
            if not long:
                return name
            if full in self.files:
                return f"-rw-r--r-- 1 user user {len(self.files[full]):>5} Dec  9 17:02 {name}"
            return f"drwxr-xr-x 2 user user  4096 Dec  9 17:02 {name.rstrip('/')}"

        blocks, err, code = [], [], 0
        targets = [p for a in paths for p in self.expand(a)]
        for p in targets:
            if p in self.files:
                line = entry(posixpath.dirname(p) or ".", posixpath.basename(p))
                blocks.append((None, [line[: len(line) - len(posixpath.basename(p))] + p]))
            elif self.is_dir(p):
                todo = [p]
                while todo:
                    d = todo.pop(0)
                    kids = self.children(d)
                    blocks.append((d, [entry(d, k) for k in kids]))
                    if rec:
                        todo += [norm(posixpath.join(d, k.rstrip("/"))) for k in kids if k.endswith("/")]
            else:
                err.append(f"ls: cannot access '{p}': No such file or directory\n")
                code = 2
        show_head = len(targets) > 1 or rec
        out = []
        for d, lines in blocks:
            if show_head and d is not None:
                out.append(f"{d}:\n")
            body = "\n".join(lines)
            out.append(body + ("\n" if body else ""))
            if show_head and d is not None:
                out.append("\n")
        return "".join(out).rstrip("\n") + "\n" if out else "", "".join(err), code

    def find(self, args: list[str]) -> tuple[str, str, int] | None:
        roots, i, kind, names, notpaths, maxdepth = [], 0, None, [], [], None
        while i < len(args) and not args[i].startswith("-"):
            roots.append(args[i])
            i += 1
        while i < len(args):
            a = args[i]
            nxt = args[i + 1] if i + 1 < len(args) else ""
            if a == "-type":
                kind, i = nxt, i + 2
            elif a in ("-name", "-iname"):
                names.append((nxt, a == "-iname"))
                i += 2
            elif a == "-maxdepth":
                maxdepth, i = int(nxt) if nxt.isdigit() else None, i + 2
            elif a in ("-not", "!") and i + 2 < len(args) and args[i + 1] in ("-path", "-name"):
                notpaths.append(args[i + 2])
                i += 3
            elif a in ("-print", "-o", "-or"):
                i += 1
            elif a == "-exec" and "{}" in args[i:]:
                end = next((j for j in range(i, len(args)) if args[j] in (";", "\\;", "+")), len(args))
                exec_cmd, i = args[i + 1:end], end + 1
                listed = self.find(args[:args.index("-exec")])
                if listed is None:
                    return None
                return self._each(exec_cmd, [norm(x) for x in listed[0].splitlines()])
            else:
                return None   # -newer, -delete, ...: not ours
        out = []
        for r in roots or ["."]:
            base = norm(r)
            show = r.rstrip("/") if r not in (".", "./") else "."
            cands = [f for f in self.under(base)] if kind != "d" else []
            if kind != "f":
                cands += sorted(d for d in self.dirs if d != "." and (base == "." or d.startswith(base + "/")))
            for c in sorted(set(cands)):
                rel = c if base == "." else c[len(base) + 1:]
                if maxdepth is not None and rel.count("/") + 1 > maxdepth:
                    continue
                name = posixpath.basename(c)
                if names and not any(fnmatch.fnmatch(name.lower() if ci else name, pat.lower() if ci else pat)
                                     for pat, ci in names):
                    continue
                shown = f"{show}/{rel}" if show != "." or not r.startswith("/") else rel
                shown = f"./{rel}" if show == "." else shown
                if any(fnmatch.fnmatch(shown, np) for np in notpaths):
                    continue
                out.append(shown)
        return "".join(x + "\n" for x in out), "", 0

    def grep(self, args: list[str]) -> tuple[str, str, int] | None:
        flags, rest = "", []
        for a in args:
            if a.startswith("--include=") or a.startswith("--exclude"):
                continue
            if a.startswith("-") and not rest:
                flags += a.lstrip("-")
            else:
                rest.append(a)
        if not rest:
            return None
        pat, paths = rest[0], rest[1:] or ["."]
        try:
            rx = re.compile(pat.replace(r"\|", "|"), re.I if "i" in flags else 0)
        except re.error:
            rx = re.compile(re.escape(pat), re.I if "i" in flags else 0)
        files = []
        for a in paths:
            for p in self.expand(a):
                files += self.under(p) if self.is_dir(p) else [p] if p in self.files else []
        many = len(files) > 1 or any(self.is_dir(p) for a in paths for p in self.expand(a))
        out = []
        for f in files:
            hits = [(n, line) for n, line in enumerate(self.files[f].splitlines(), 1) if rx.search(line)]
            if "v" in flags:
                hits = [(n, line) for n, line in enumerate(self.files[f].splitlines(), 1) if not rx.search(line)]
            if "l" in flags:
                out += [f] if hits else []
                continue
            if "c" in flags:
                out.append(f"{f}:{len(hits)}" if many else str(len(hits)))
                continue
            for n, line in hits:
                pre = (f + ":" if many else "") + (f"{n}:" if "n" in flags else "")
                out.append(pre + line)
        return "".join(x + "\n" for x in out), "", 0 if out else 1

    def wc(self, args: list[str]) -> tuple[str, str, int]:
        paths = [a for a in args if not a.startswith("-")]
        out = []
        for a in paths:
            for p in self.expand(a):
                t = self.files.get(p, "")
                n = len(t.encode()) if "-c" in args else t.count("\n")
                out.append(f"{n} {p}")
        return "".join(x + "\n" for x in out), "", 0

    def _each(self, cmd: list[str], paths: list[str]) -> tuple[str, str, int] | None:
        """`cmd` once per path ({} replaced, or the path appended)."""
        if not cmd or cmd[0] not in ("cat", "head", "tail", "wc", "grep", "ls", "file"):
            return None
        out, err, code = [], [], 0
        for p in paths:
            w = [p if x == "{}" else x for x in cmd]
            if "{}" not in cmd:
                w.append(p)
            r = self._one(w)
            if r is None:
                return None
            out.append(r[0])
            err.append(r[1])
            code = code or r[2]
        return "".join(out), "".join(err), code

    def loop(self, command: str) -> str | None:
        """`for f in A B; do ...; done` and `... | while read f; do ...; done`,
        unrolled into plain commands (None when it is not such a loop)."""
        m = re.fullmatch(r"\s*(find\s[^;|&]+?)\s-exec\s+(?:ba)?sh\s+-c\s+(.+?)\s*(?:\\;|';'|\+)\s*", command, re.S)
        if m:   # find ... -exec sh -c 'script' [_] {} \;
            try:
                rest = shlex.split(m.group(2))
            except ValueError:
                return None
            listed = self.run(m.group(1))
            if listed is None or not rest:
                return None
            script, extra = rest[0], rest[1:]
            parts = []
            for p in (norm(x) for x in listed[0].splitlines() if x.strip()):
                argv = [p if x == "{}" else x for x in extra]
                body = script.replace("{}", p)
                for k, v in enumerate(argv):
                    body = re.sub(r"\$\{?" + str(k) + r"\}?", v, body)   # $0 is the first extra word
                parts.append(body)
            return "; ".join(parts) if parts else ":"
        m = re.fullmatch(r"\s*for\s+(\w+)\s+in\s+(.+?)\s*;\s*do\s+(.+?)\s*;?\s*done\s*", command, re.S)
        if m:
            var, items, body = m.groups()
            sub = re.fullmatch(r"\s*(?:\$\((.+)\)|`(.+)`)\s*", items, re.S)
            if sub:   # for f in $(find ...): the words of that command's output
                listed = self.run((sub.group(1) or sub.group(2)).strip())
                if listed is None:
                    return None
                paths = [norm(x) for x in listed[0].split()]
            else:
                try:
                    words = shlex.split(items)
                except ValueError:
                    return None
                paths = [p for w in words for p in self.expand(w)]
        else:
            m = re.fullmatch(r"\s*(?:(.+?)\s*\|\s*)?while\s+(?:IFS=(\S*)\s+)?read\s+(?:-r\s+)?(\w+(?:\s+\w+)*)"
                             r"\s*;\s*do\s+(.+?)\s*;?\s*done(?:\s*<\s*(\S+))?\s*", command, re.S)
            if not m or not (m.group(1) or m.group(5)):
                return None
            src, ifs, names, body, infile = m.groups()
            listed = self.run(src) if src else self.cat([infile])
            if listed is None:
                return None
            names_l = names.split()
            if len(names_l) == 1 and not ifs:
                rows = [[norm(x.strip())] for x in listed[0].splitlines() if x.strip()]
            else:
                sep = ifs.strip("'\"") or None
                rows = [ln.split(sep, len(names_l) - 1) for ln in listed[0].splitlines() if ln.strip()]
            parts = []
            for row in rows:
                b = body
                for k, v in sorted(zip(names_l, row, strict=False), key=lambda kv: -len(kv[0])):
                    b = re.sub(r"\$\{?" + k + r"\}?(?!\w)", lambda _m, v=v: v.strip(), b)
                parts.append(b)
            return "; ".join(parts) if parts else ":"
        parts = []
        for p in paths:
            parts.append(re.sub(r"\$\{?" + var + r"\}?(?!\w)", lambda _m, p=p: p, body))
        return "; ".join(parts) if parts else ":"

    def run(self, part: str) -> tuple[str, str, int] | None:
        """One command (pipes allowed), or None when it is not ours."""
        if re.search(r"[`$]|<<|\$\(", part):
            return None
        stages = [s.strip() for s in re.split(r"(?<![|])\|(?![|])", part)]
        try:
            first = shlex.split(_strip_redirs(stages[0]))
        except ValueError:
            return None
        if not first:
            return None
        res = self._one(first)
        if res is None:
            return None
        for st in stages[1:]:
            try:
                w = shlex.split(_strip_redirs(st))
            except ValueError:
                return None
            res = self._xargs(w, res) if w and w[0] == "xargs" else _filter(w, res)
            if res is None:
                return None
        return res

    def _xargs(self, w: list[str], res: tuple[str, str, int]) -> tuple[str, str, int] | None:
        i = 1
        while i < len(w) and w[i].startswith("-"):   # xargs's own flags (-0, -n 1, -I {} ...)
            i += 2 if w[i] in ("-n", "-I", "-L", "-P", "-d") else 1
        cmd = w[i:] or ["echo"]
        return self._each(cmd, [norm(x) for x in res[0].split()])

    def _one(self, w: list[str]) -> tuple[str, str, int] | None:
        head, args = w[0], w[1:]
        if head == "cd":
            return "", "", 0
        if head in ("test", "[") and len(args) >= 2 and args[0] in ("-f", "-e", "-d", "-s", "-r"):
            p = norm(args[1])
            hit = {"-d": self.is_dir(p), "-s": bool(self.files.get(p))}.get(
                args[0], p in self.files or (args[0] == "-e" and self.is_dir(p)))
            return "", "", 0 if hit else 1
        if head in ("cat", "bat", "less", "more"):
            return self.cat(args)
        if head in ("head", "tail"):
            return self.headtail(head, args)
        if head == "sed" and args[:1] == ["-n"] and len(args) >= 3:
            return self.sed_print(args[1], args[2:])
        if head == "ls":
            return self.ls(args)
        if head == "tree":
            return self.find(["."])
        if head == "find":
            return self.find(args)
        if head in ("grep", "egrep", "rg"):
            return self.grep(args if head != "rg" else ["-rn", *args])
        if head == "wc":
            return self.wc(args)
        if head == "file":
            out = []
            for a in args:
                for p in self.expand(a):
                    kind = ("directory" if self.is_dir(p) else "Python script, ASCII text" if p.endswith(".py")
                            else "ASCII text" if p in self.files else "cannot open")
                    out.append(f"{p}: {kind}")
            return "".join(x + "\n" for x in out), "", 0
        if head == "git" and self.base is not None and args[:1] in (["diff"], ["status"]):
            return self._git_changes(args)
        if head == "git" and self.base is not None and args[:1] == ["add"]:
            return "", "", 0
        if head == "git" and self.base is not None and args[:1] == ["commit"]:
            return self._git_commit(args)
        if head == "git" and args[:1] == ["ls-files"]:
            return "".join(f + "\n" for f in sorted(self.files)), "", 0
        if head == "git" and args[:1] == ["show"] and len(args) == 2 and ":" in args[1]:
            p = norm(args[1].split(":", 1)[1])
            if p in self.files:
                return self.files[p], "", 0
            return "", f"fatal: path '{p}' does not exist in '{args[1].split(':')[0]}'\n", 128
        if head == "git" and args[:1] == ["ls-tree"]:
            return "".join(f + "\n" for f in sorted(self.files)), "", 0
        return None


    def _git_commit(self, args: list[str]) -> tuple[str, str, int]:
        """`git commit -m MSG`: what changed since the last commit (the
        runtime moves `base` to the files as they stood after it)."""
        import hashlib
        base = self.base or {}
        changed = [p for p in set(base) | set(self.files) if base.get(p) != self.files.get(p)]
        if not changed:
            return "On branch main\nnothing to commit, working tree clean\n", "", 1
        msg = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-m", "-am", "--message")), "update")
        sha = hashlib.sha1(msg.encode()).hexdigest()[:7]
        n = len(changed)
        return f"[main {sha}] {msg.splitlines()[0]}\n {n} file{'s' if n > 1 else ''} changed\n", "", 0

    def _git_changes(self, args: list[str]) -> tuple[str, str, int] | None:
        """`git diff [--stat|--name-only] [paths]` and `git status [-s]`
        against the committed files."""
        import difflib
        flags = [a for a in args[1:] if a.startswith("-")]
        if any(f not in ("--stat", "--name-only", "-s", "--short", "--porcelain", "--no-color", "--")
               for f in flags):
            return None
        want = [norm(a) for a in args[1:] if not a.startswith("-")]
        base = self.base or {}
        changed = sorted(p for p in set(base) | set(self.files)
                         if base.get(p) != self.files.get(p)
                         and (not want or any(p == w or p.startswith(w + "/") or w == "." for w in want)))
        if args[0] == "status":
            if "-s" in flags or "--short" in flags or "--porcelain" in flags:
                return "".join(f"{' M' if p in base else '??'} {p}\n" for p in changed), "", 0
            if not changed:
                return "On branch main\nnothing to commit, working tree clean\n", "", 0
            mod = "".join(f"\tmodified:   {p}\n" for p in changed if p in base)
            new = "".join(f"\t{p}\n" for p in changed if p not in base)
            out = "On branch main\n"
            if mod:
                out += 'Changes not staged for commit:\n  (use "git add <file>..." to update what will be committed)\n' + mod + "\n"
            if new:
                out += 'Untracked files:\n  (use "git add <file>..." to include in what will be committed)\n' + new + "\n"
            return out, "", 0
        if "--name-only" in flags:
            return "".join(p + "\n" for p in changed if p in base), "", 0
        if "--stat" in flags:
            rows = []
            for p in changed:
                if p not in base:
                    continue
                a, b = base[p].splitlines(), self.files.get(p, "").splitlines()
                n = sum(1 for x in difflib.ndiff(a, b) if x[:1] in "+-")
                rows.append(f" {p} | {n} {'+' * (n // 2)}{'-' * (n - n // 2)}")
            return "".join(r + "\n" for r in rows) + (f" {len(rows)} files changed\n" if rows else ""), "", 0
        out = []
        for p in changed:
            if p not in base:
                continue
            out.append(f"diff --git a/{p} b/{p}\n")
            out.extend(difflib.unified_diff(base[p].splitlines(keepends=True),
                                            self.files.get(p, "").splitlines(keepends=True),
                                            f"a/{p}", f"b/{p}"))
        return "".join(out), "", 0


def _strip_redirs(s: str) -> str:
    return re.sub(r"\s*\d?>\s*/dev/null|\s*2>&1", "", s)


def _filter(w: list[str], res: tuple[str, str, int]) -> tuple[str, str, int] | None:
    out, err, code = res
    head, args = w[0], w[1:]
    lines = out.splitlines(keepends=True)
    if head in ("head", "tail"):
        n, plus = 10, False
        for i, a in enumerate(args):
            if a == "-n" and i + 1 < len(args) and args[i + 1].lstrip("+").isdigit():
                n, plus = int(args[i + 1].lstrip("+")), args[i + 1].startswith("+")
            elif re.fullmatch(r"-n?\d+", a):
                n = int(a.lstrip("-n"))
            elif re.fullmatch(r"-n\+\d+|\+\d+", a):
                n, plus = int(a.lstrip("-n+")), True
        if head == "tail" and plus:
            return "".join(lines[max(n, 1) - 1:]), err, code
        return "".join(lines[:n] if head == "head" else lines[-n:]), err, code
    if head == "cat":
        return res
    if head == "sort":
        return "".join(sorted(lines)), err, code
    if head == "wc" and "-l" in args:
        return f"{len(lines)}\n", err, code
    if head in ("grep", "egrep") and args:
        pats, flags, i = [], "", 0
        while i < len(args):          # -e PAT may repeat: any of them matches
            a = args[i]
            if a in ("-e", "--regexp") and i + 1 < len(args):
                pats.append(args[i + 1])
                i += 2
                continue
            if a.startswith("-") and len(a) > 1:
                flags += a.lstrip("-")
            elif not pats:
                pats.append(a)
            i += 1
        if not pats:
            return None
        fixed = "F" in flags
        alts = [re.escape(x) if fixed else x.replace(r"\|", "|") for x in pats]
        try:
            rx = re.compile("|".join(f"(?:{x})" for x in alts), re.I if "i" in flags else 0)
        except re.error:
            return None
        keep = [ln for ln in lines if bool(rx.search(ln)) != ("v" in flags)]
        return "".join(keep), err, 0 if keep else 1
    return None


# -- in-place substitutions from the shell ---------------------------------
def _shell_edits(files: dict[str, str], command: str) -> dict[str, str]:
    """Apply the `sed -i` / `perl -pi -e` substitutions of a command line."""
    if not re.search(r"\bsed\b[^|;&]*\s-i|\bperl\b[^|;&]*\s-p?i|\b(?:echo|printf)\b[^|;&]*>", command):
        return files
    from toolery.tools.shell_basics import split_parts
    fs = FS(files)
    command = fs.loop(command) or command
    out = dict(files)
    for part in split_parts(command):
        fs = FS(out)
        part = fs.loop(part) or part
        for sub in split_parts(part):
            out = _redirect_write(out, sub.strip()) or _one_edit(FS(out), sub.strip()) or out
    return out


def _redirect_write(files: dict[str, str], part: str) -> dict[str, str] | None:
    """`echo TEXT > file`, `printf FMT >> file`: the file the shell leaves."""
    m = re.fullmatch(r"(echo|printf)\s+(.*?)\s*(>>?)\s*([^\s<>|&;]+)(?:\s+2>&1)?", part, re.S)
    if not m or m.group(4).startswith("&") or m.group(4) == "/dev/null":
        return None
    try:
        words = shlex.split(m.group(2))
    except ValueError:
        return None
    if m.group(1) == "echo":
        nl = "-n" not in words[:1]
        words = [w for w in words if w not in ("-n", "-e")] if words[:1] in (["-n"], ["-e"]) else words
        text = " ".join(words) + ("\n" if nl else "")
    else:
        text = (words[0] if words else "").replace("\\n", "\n").replace("%s", " ".join(words[1:]))
    p, out = norm(m.group(4)), dict(files)
    out[p] = (out.get(p, "") if m.group(3) == ">>" else "") + text
    return out


def _one_edit(fs: FS, part: str) -> dict[str, str] | None:
    """The files after one sed/perl stage: plain, `find ... -exec`, or `... | xargs`."""
    paths: list[str] | None = None
    m = re.fullmatch(r"(find\s[^|]+?)\s-exec\s+(.+?)\s*(?:\\;|';'|\+)\s*", part, re.S)
    if m:
        listed = fs.run(m.group(1))
        if listed is None:
            return None
        paths, part = [norm(x) for x in listed[0].splitlines() if x.strip()], m.group(2)
    elif "|" in part:
        src, _, rest = part.rpartition("|")
        rest = rest.strip()
        if not rest.startswith("xargs"):
            return None
        listed = fs.run(src.strip())
        if listed is None:
            return None
        paths = [norm(x) for x in listed[0].split()]
        part = re.sub(r"^xargs(?:\s+-\S+)*\s+", "", rest)
    try:
        w = shlex.split(part)
    except ValueError:
        return None
    if not w or w[0] not in ("sed", "gsed", "perl"):
        return None
    subs, targets, ere = _parse_edit_cmd(w)
    if subs is None:
        return None
    targets = [p for t in targets if t != "{}" for p in fs.expand(t)] + (paths or [])
    out = dict(fs.files)
    for t in targets:
        if t in out:
            out[t] = _substitute(out[t], subs, ere or w[0] == "perl")
    return out


def _parse_edit_cmd(w: list[str]) -> tuple[list[str] | None, list[str], bool]:
    """(scripts, file arguments, extended regex) of a sed or perl command."""
    scripts, targets, ere, inplace, i = [], [], False, False, 1
    while i < len(w):
        a = w[i]
        if a in ("-e", "--expression"):
            scripts.append(w[i + 1] if i + 1 < len(w) else "")
            i += 2
            continue
        if a.startswith("-") and len(a) > 1 and not scripts and a not in ("-",):
            body = a[1:]
            if "E" in body or "r" in body:
                ere = True
            if "i" in body:
                inplace = True
                if body.endswith("i") and i + 1 < len(w) and w[i + 1] == "":
                    i += 1        # BSD sed: -i ''
            if body.endswith("e") and w[0] == "perl" and i + 1 < len(w):
                scripts.append(w[i + 1])
                i += 2
                continue
            i += 1
            continue
        if not scripts:
            scripts.append(a)
        else:
            targets.append(a)
        i += 1
    if not inplace or not scripts:
        return None, [], ere
    return scripts, targets, ere


_SED_S = re.compile(r"^(?:/((?:\\.|[^/])*)/\s*)?s(.)(.*?)(?<!\\)\2(.*?)(?<!\\)\2([gI0-9]*)$", re.S)


def _bre_to_py(pat: str) -> str:
    out, i = [], 0
    while i < len(pat):
        c = pat[i]
        if c == "\\" and i + 1 < len(pat):
            n = pat[i + 1]
            out.append(n if n in "(){}+?|" else c + n)
            i += 2
            continue
        out.append("\\" + c if c in "(){}+?|" else c)
        i += 1
    return "".join(out)


def _substitute(text: str, scripts: list[str], ere: bool) -> str:
    for script in scripts:
        for cmd in (x.strip() for x in re.split(r";(?=\s*(?:/|s.))", script)):
            m = _SED_S.match(cmd)
            if not m:
                continue
            addr, _, pat, rep, flags = m.groups()
            conv = (lambda x: x) if ere else _bre_to_py
            try:
                rx = re.compile(conv(pat), re.I if "I" in flags else 0)
                arx = re.compile(conv(addr)) if addr else None
            except re.error:
                continue
            rep_py = re.sub(r"(?<!\\)&", r"\\g<0>", rep).replace("\\&", "&")
            rep_py = re.sub(r"\$(\d)", r"\\\1", rep_py)       # perl's $1
            count = 0 if "g" in flags else 1
            lines = text.splitlines(keepends=True)
            for k, line in enumerate(lines):
                if arx is None or arx.search(line):
                    try:
                        lines[k] = rx.sub(rep_py, line, count=count)
                    except (re.error, IndexError):
                        pass
            text = "".join(lines)
    return text

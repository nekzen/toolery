"""The virtual filesystem behind a scenario's `files:`."""
from toolery.tools.vfs import FS, apply_edits, norm

FILES = {
    "README.md": "# demo\n",
    "src/__init__.py": "",
    "src/amount.py": "def parse(x):\n    return x\n",
    "src/api/pay.py": "from src.amount import parse\n",
    "tests/test_amount.py": "def test_a():\n    assert parse(1) == 1\n",
}


def out(cmd: str) -> str:
    res = FS(FILES).run(cmd)
    assert res is not None, cmd
    return res[0] + res[1]


def test_norm_strips_workspace_prefixes():
    assert norm("/workspace/src/amount.py") == "src/amount.py"
    assert norm("./src/../src/amount.py") == "src/amount.py"
    assert norm("~/README.md") == "README.md"


def test_cat_head_tail_and_globs():
    assert out("cat src/amount.py") == FILES["src/amount.py"]
    assert out("head -n 1 src/amount.py") == "def parse(x):\n"
    assert out("tail -1 src/amount.py") == "    return x\n"
    assert "No such file" in out("cat nope.py")
    assert "from src.amount" in out("cat src/api/*.py")


def test_ls_find_tree():
    assert out("ls src").split() == ["__init__.py", "amount.py", "api/"]
    assert "369" not in out("ls -l src/amount.py") and "src/amount.py" in out("ls -l src/amount.py")
    found = out("find . -name '*.py' -type f").split()
    assert "./src/api/pay.py" in found and "./README.md" not in found
    assert out("find src -maxdepth 1 -type f").split() == ["src/__init__.py", "src/amount.py"]


def test_grep_wc_and_pipes():
    assert out("grep -rn parse src").count("parse") == 2
    assert out("grep -rl parse .").split() == ["src/amount.py", "src/api/pay.py", "tests/test_amount.py"]
    assert out("find . -name '*.py' | wc -l").strip() == "4"
    assert out("find . -name '*.py' | xargs grep -l assert").strip() == "tests/test_amount.py"
    assert "-rw-r--r--" in out("find src -name pay.py | xargs ls -la")


def test_find_exec():
    assert out(r"find src -name 'pay.py' -exec cat {} \;") == FILES["src/api/pay.py"]


def test_git_views():
    assert "tests/test_amount.py" in out("git ls-files").split()
    assert out("git show HEAD:src/amount.py") == FILES["src/amount.py"]


def test_loops_unroll():
    fs = FS(FILES)
    assert fs.loop('for f in src/*.py; do echo "== $f =="; cat "$f"; done') == (
        'echo "== src/__init__.py =="; cat "src/__init__.py"; echo "== src/amount.py =="; cat "src/amount.py"')
    assert fs.loop("find src/api -type f | while read f; do wc -l $f; done") == "wc -l src/api/pay.py"
    assert fs.loop(r"""find src/api -type f -exec sh -c 'echo "## $1"; cat "$1"' _ {} \;""") == (
        'echo "## src/api/pay.py"; cat "src/api/pay.py"')
    assert fs.loop("ls src") is None


def test_unknown_commands_are_not_ours():
    assert FS(FILES).run("pytest -q") is None
    assert FS(FILES).run("find . -newer x") is None


def test_apply_edits_replays_writes_and_replacements():
    files = apply_edits(FILES, [
        ("edit_file", {"path": "/workspace/src/amount.py", "old_string": "return x", "new_string": "return x + 1"}),
        ("write_file", {"path": "notes.txt", "content": "hi\n"}),
    ])
    assert "return x + 1" in files["src/amount.py"]
    assert files["notes.txt"] == "hi\n"
    assert FILES["src/amount.py"].endswith("return x\n")   # the scenario's own copy is untouched


def test_test_builtin():
    fs = FS(FILES)
    assert fs.run("test -f README.md")[2] == 0
    assert fs.run("test -f nope")[2] == 1
    assert fs.run("[ -d src ]")[2] == 0

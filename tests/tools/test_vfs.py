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


def test_apply_edits_replays_sed_and_perl():
    files = {"a/Dockerfile": "FROM python:3.11-slim\n", "b/Dockerfile": "FROM python:3.12-slim\n",
             "c.txt": "x=1\ny=1\n"}

    def run(cmd):
        return apply_edits(files, [("bash_exec", {"command": cmd})])
    assert run("sed -i 's/3\\.1[12]/3.13/' */Dockerfile")["b/Dockerfile"] == "FROM python:3.13-slim\n"
    assert run("find . -name Dockerfile -exec sed -i.bak 's/3.11/3.13/' {} +")["a/Dockerfile"].count("3.13") == 1
    assert run("ls */Dockerfile | grep -v b/ | xargs sed -i -E 's/3\\.(11|12)/3.13/'")["b/Dockerfile"] \
        == files["b/Dockerfile"]
    assert run("sed -i '/^y/s/1/2/' c.txt")["c.txt"] == "x=1\ny=2\n"
    assert run("perl -pi -e 's/1/9/g' c.txt")["c.txt"] == "x=9\ny=9\n"
    assert run("for f in $(ls */Dockerfile); do sed -i 's/slim/alpine/' $f; done")["a/Dockerfile"] \
        == "FROM python:3.11-alpine\n"


def test_git_diff_and_status_against_base():
    fs = FS(apply_edits(FILES, [("edit_file", {"path": "README.md", "content": "# demo 2\n"})]), base=FILES)
    st = fs.run("git status -s")
    assert st and " M README.md" in st[0]
    assert "+# demo 2" in fs.run("git diff")[0]
    assert fs.run("git diff --name-only")[0].strip() == "README.md"
    assert FS(FILES, base=FILES).run("git status --porcelain")[0] == ""


def test_grep_several_patterns():
    assert out("ls src/*.py src/api/*.py | grep -v -e api -e __init__").strip() == "src/amount.py"
    assert out("ls src/*.py | grep -F -e amount").strip() == "src/amount.py"


def test_sed_n_prints_lines():
    assert out("sed -n '1,1p' src/amount.py") == "def parse(x):\n"
    assert out("sed -n '2p' src/amount.py") == "    return x\n"
    assert out("sed -n '/return/p' src/amount.py") == "    return x\n"


def test_echo_redirect_writes_a_file():
    files = apply_edits(FILES, [("bash_exec", {"command": "echo hi > out.txt; echo there >> out.txt"})])
    assert files["out.txt"] == "hi\nthere\n"
    assert "out.txt" not in apply_edits(FILES, [("bash_exec", {"command": "echo hi > /dev/null"})])


def test_while_read_with_ifs_and_tail_plus():
    files = {"q.csv": "order,amount\nA-1,5\nA-2,7\n"}
    fs = FS(files)
    assert fs.run("tail -n +2 q.csv")[0] == "A-1,5\nA-2,7\n"
    assert fs.loop("tail -n +2 q.csv | while IFS=, read o a; do pay $o $a; done") == "pay A-1 5; pay A-2 7"
    assert fs.loop("while IFS=, read -r o a; do pay $o $a; done < q.csv") == "pay order amount; pay A-1 5; pay A-2 7"

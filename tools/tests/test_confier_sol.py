"""tools/confier_sol.py with a fake codex CLI, throw-away repositories and a throw-away worktree."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "confier_sol.py"


def git(path, *args):
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


def repo(path: Path) -> Path:
    path.mkdir()
    for cmd in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        git(path, *cmd)
    (path / "tracked").write_text("v1")
    git(path, "add", ".")
    git(path, "commit", "-qm", "init")
    return path


@pytest.fixture
def setup(tmp_path):
    main, llm = repo(tmp_path / "mia-app"), repo(tmp_path / "llm")
    worktree = tmp_path / "mia-app-sol"
    git(main, "worktree", "add", "-q", str(worktree), "-b", "sol/essai")
    brief = tmp_path / "brief.md"
    brief.write_text("ajoute un fichier")
    return tmp_path, [main, llm], worktree, brief


def run(setup, body, worktree=None, timeout=20):
    tmp, repos, wt, brief = setup
    codex = tmp / "codex"
    codex.write_text("#!/bin/bash\nwhile [ $# -gt 0 ]; do [ \"$1\" = -o ] && OUT=$2; [ \"$1\" = -C ] && DIR=$2; shift; done\n"
                     + body + "\n")
    codex.chmod(0o755)
    cmd = [os.environ.get("REVUE_PYTHON", sys.executable), str(SCRIPT), "--worktree", str(worktree or wt),
           "--brief", str(brief), "--out", str(tmp / "sol.md"), "--log", str(tmp / "sol.log"),
           "--timeout", str(timeout), "--codex", str(codex), "--repos", *map(str, repos)]
    return subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)


def test_work_in_the_worktree_is_accepted(setup):
    r = run(setup, 'echo nouveau > "$DIR/nouveau.py"; echo "#### Lot — ChatGPT / Sol — prêt pour revue" > "$OUT"')
    assert r.returncode == 0, r.stdout
    assert (setup[2] / "nouveau.py").exists() and "prêt pour revue" in (setup[0] / "sol.md").read_text()


@pytest.mark.parametrize("target", [0, 1])
def test_a_change_in_a_main_repository_fails(setup, target):
    repo_ = setup[1][target]
    r = run(setup, f'echo x >> "{repo_}/tracked"; echo "#### fini" > "$OUT"')
    assert r.returncode == 3 and "hors de la copie" in r.stdout


def test_a_commit_is_reported(setup):
    r = run(setup, 'echo n > "$DIR/n"; git -C "$DIR" add n; git -C "$DIR" -c user.email=s@s -c user.name=s commit -qm x; '
                   'echo "#### fini" > "$OUT"')
    assert r.returncode == 0 and "ATTENTION" in r.stdout


def test_the_main_checkout_or_a_dirty_worktree_is_refused(setup):
    tmp, repos, wt, _ = setup
    assert run(setup, 'echo "#### fini" > "$OUT"', worktree=repos[0]).returncode == 4
    (wt / "sale").write_text("déjà modifié")
    assert run(setup, 'echo "#### fini" > "$OUT"').returncode == 4


def test_no_report_or_time_out_is_never_finished_work(setup):
    assert run(setup, "exit 0").returncode == 1
    r = run(setup, "sleep 30", timeout=1)
    assert r.returncode == 2 and "pas fini" in r.stdout


def test_stdin_is_closed(setup):
    r = run(setup, 'cat > /dev/null; echo "#### fini" > "$OUT"', timeout=10)  # would wait forever on an open stdin
    assert r.returncode == 0


def test_an_ignored_file_of_a_main_repository_changed_fails(setup):
    """Sol's reproduction (counter-review of f50aa6e): data/example.db, ignored, changed outside the worktree."""
    tmp, repos, wt, _ = setup
    (repos[0] / ".gitignore").write_text("data/\n")
    git(repos[0], "add", ".gitignore")
    git(repos[0], "commit", "-qm", "ignore")
    (repos[0] / "data").mkdir()
    (repos[0] / "data" / "example.db").write_text("v1")
    r = run(setup, f'echo v2 > "{repos[0]}/data/example.db"; echo "#### fini" > "$OUT"')
    assert r.returncode == 3 and "hors de la copie" in r.stdout

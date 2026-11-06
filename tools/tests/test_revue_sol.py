"""tools/revue_sol.py with a fake codex CLI and throw-away repositories (Sol's reproductions included)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "revue_sol.py"


def repo(path: Path) -> Path:
    path.mkdir()
    for cmd in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(path), *cmd], check=True)
    (path / "tracked").write_text("v1")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-qm", "init"], check=True)
    return path


def fake_codex(tmp: Path, body: str) -> Path:
    """A fake `codex exec … -o OUT prompt`: runs `body` (shell) with $OUT set."""
    path = tmp / "codex"
    path.write_text("#!/bin/bash\nwhile [ $# -gt 0 ]; do [ \"$1\" = -o ] && OUT=$2; shift; done\n" + body + "\n")
    path.chmod(0o755)
    return path


def run(tmp, repos, body, out=None, log=None, timeout=20):
    out = out or tmp / "review.md"
    log = log or tmp / "review.log"
    cmd = [os.environ.get("REVUE_PYTHON", sys.executable), str(SCRIPT), "--base", "a", "--head", "b", "--lot", "x", "--criteria", "y",
           "--out", str(out), "--log", str(log), "--timeout", str(timeout),
           "--codex", str(fake_codex(tmp, body)), "--repos", *map(str, repos)]
    return subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)


@pytest.fixture
def repos(tmp_path):
    return [repo(tmp_path / "mia-app"), repo(tmp_path / "llm")]


def test_a_review_is_produced(tmp_path, repos):
    r = run(tmp_path, repos, 'echo "#### Revue" > "$OUT"; echo journal')
    assert r.returncode == 0 and (tmp_path / "review.md").read_text().startswith("#### Revue")


def test_a_file_already_modified_and_changed_again_is_caught(tmp_path, repos):
    """Sol's reproduction 1: same `git status` before and after (` M tracked`), different content."""
    (repos[0] / "tracked").write_text("modified before the review")
    r = run(tmp_path, repos, f'echo again >> "{repos[0]}/tracked"; echo "#### Revue" > "$OUT"')
    assert r.returncode == 3 and "modifié des fichiers" in r.stdout


@pytest.mark.parametrize("change", ["touch {repo}/nouveau", "echo y > {repo}/tracked && git -C {repo} add tracked",
                                    "echo x > {repo}/tracked", "git -C {repo} commit -q --allow-empty -m sneaky"])
def test_new_files_index_and_content_changes_are_caught(tmp_path, repos, change):
    r = run(tmp_path, repos, change.format(repo=repos[1]) + '; echo "#### Revue" > "$OUT"')
    assert r.returncode == 3


def test_the_log_cannot_be_passed_off_as_the_review(tmp_path, repos):
    """Sol's reproduction 2: --out and --log are the same file."""
    same = tmp_path / "same.txt"
    r = run(tmp_path, repos, "echo only technical messages", out=same, log=same)
    assert r.returncode == 4 and "same file" in r.stdout and not same.exists()


def test_outputs_inside_a_repository_are_refused(tmp_path, repos):
    r = run(tmp_path, repos, 'echo "#### Revue" > "$OUT"', out=repos[0] / "review.md")
    assert r.returncode == 4 and "inside the repository" in r.stdout


def test_changes_are_checked_even_after_a_time_out(tmp_path, repos):
    r = run(tmp_path, repos, f'echo x > "{repos[0]}/tracked"; sleep 5', timeout=1)
    assert r.returncode == 3  # the change is reported, not hidden by the time-out


def test_time_out_without_change_and_missing_review(tmp_path, repos):
    assert run(tmp_path, repos, "sleep 5", timeout=1).returncode == 2
    assert run(tmp_path, repos, "echo nothing").returncode == 1


def test_a_broken_repository_is_an_error(tmp_path, repos):
    os.rename(repos[1] / ".git", repos[1] / ".git-away")
    assert run(tmp_path, repos, 'echo "#### Revue" > "$OUT"').returncode == 5


def test_ignored_data_files_are_watched_too(tmp_path, repos):
    """Sol's counter-review of f50aa6e: an ignored file (data/, .env…) changed by the reviewer must be caught."""
    for r in repos:
        (r / ".gitignore").write_text("data/\n.venv/\n__pycache__/\n")
        subprocess.run(["git", "-C", str(r), "add", ".gitignore"], check=True)
        subprocess.run(["git", "-C", str(r), "commit", "-qm", "ignore"], check=True)
    (repos[0] / "data").mkdir()
    (repos[0] / "data" / "example.db").write_text("v1")
    r = run(tmp_path, repos, f'echo v2 > "{repos[0]}/data/example.db"; echo "#### Revue" > "$OUT"')
    assert r.returncode == 3, r.stdout
    r = run(tmp_path, repos, f'mkdir -p "{repos[0]}/data/sub"; echo new > "{repos[0]}/data/sub/new.txt"; echo "#### Revue" > "$OUT"')
    assert r.returncode == 3, r.stdout


def test_rebuilt_folders_are_not_taken_for_a_change(tmp_path, repos):
    """Running the tests writes caches: never a false alarm."""
    for r in repos:
        (r / ".gitignore").write_text(".venv/\n__pycache__/\n")
        subprocess.run(["git", "-C", str(r), "add", ".gitignore"], check=True)
        subprocess.run(["git", "-C", str(r), "commit", "-qm", "ignore"], check=True)
    body = (f'mkdir -p "{repos[0]}/__pycache__" "{repos[0]}/.venv"; echo x > "{repos[0]}/__pycache__/a.pyc"; '
            f'echo y > "{repos[0]}/.venv/lib"; echo "#### Revue" > "$OUT"')
    assert run(tmp_path, repos, body).returncode == 0

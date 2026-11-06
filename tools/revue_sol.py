#!/usr/bin/env python3
"""Asks ChatGPT (Sol, through the codex CLI of Tao's ChatGPT app) to review a commit range, without Tao relaying.

- The reviewer gets an explicit context (it is a NEW session): the handover file, the commits, its role, the criteria.
- It must not modify any file: its review is written to a separate file (-o), which Claude then adds to the
  handover with its provenance. Both repositories are checked afterwards: a change made by the reviewer fails.
- stdin is closed (otherwise codex waits for it), stdout/stderr go to a log, the run has a time limit; no answer,
  an error or a time-out is never a validation.

  python3 tools/revue_sol.py --base A --head B --lot "lot 6a" --criteria "…" --out review.md --log review.log
"""
from __future__ import annotations  # runs with the Mac's python3 (3.9) as well

import argparse
import hashlib
import subprocess
import sys
import time
from pathlib import Path

CODEX = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"
SRC = Path(__file__).resolve().parents[2]  # …/ps5-linux/src (mia-app and llm side by side)
REPOS = [SRC / "mia-app", SRC / "llm"]

PROMPT = """Tu es Sol (ChatGPT, GPT-6.1 Sol), relecteur de la refonte de Mia ; Claude (Opus) développe. Nouvelle session :
tout le contexte est dans {passation} (section 10 et blocs « prêt pour revue » / revues précédentes, Journal).

Relis le travail de Claude pour : {lot}
- Dépôt : {repo} ; commits à relire : {base}..{head} (git log/diff sur cet intervalle).
- Critères : {criteria}
- Exécute les vérifications utiles en mettant tout fichier temporaire hors des dépôts :
  dans {repo}/server : `uv run --frozen pytest -q -p no:cacheprovider` ;
  si web/ a changé, dans {repo}/web : `npm test`, `npm run check`, `npm run build`.
- NE MODIFIE AUCUN FICHIER des dépôts (ni la passation) : ta revue est ta réponse finale, que Claude ajoutera telle quelle.

Réponds en français, au format des revues précédentes de la passation :
« #### <titre> — ChatGPT / Sol (<date>) », verdict en gras, vérifications réellement faites, remarques numérotées
[P1]/[P2] avec localisation, reproduction et attendu (ou « aucune remarque bloquante »), « Suivant », puis une ligne
de journal « - <date> (ChatGPT / Sol) : … ». Ne présente jamais comme vérifié ce que tu n'as pas exécuté."""


class GitError(Exception):
    pass


def _git(repo: Path, *args: str) -> bytes:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if r.returncode != 0:
        raise GitError(f"git {' '.join(args)} in {repo}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


# Ignored files that are rebuilt or rewritten on their own (environments, caches, builds, Finder): left out of the
# fingerprint, so that running the tests or opening a folder is not taken for a change. Everything else that git
# ignores IS in it (data/ with the databases, rose/, .env…: Sol's counter-review of f50aa6e).
REBUILT = {".venv", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", ".DS_Store"}


def _ignored(repo: Path) -> list[Path]:
    """The ignored files of the repository, except under REBUILT (git collapses wholly ignored folders)."""
    out = []
    for entry in _git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z").split(b"\0"):
        if not entry:
            continue
        rel = Path(entry.decode())
        if REBUILT & set(rel.parts):
            continue
        path = repo / rel
        if path.is_dir():
            out += [f for f in path.rglob("*") if f.is_file() and not REBUILT & set(f.relative_to(repo).parts)]
        elif path.is_file():
            out.append(path)
    return sorted(out)


def snapshot(repo: Path) -> str:
    """A fingerprint of everything the reviewer could change: HEAD, the index, the content of modified tracked
    files, of untracked files and of ignored files (except REBUILT). A file already modified before the review and
    changed again is caught."""
    h = hashlib.sha256()
    h.update(_git(repo, "rev-parse", "HEAD"))
    h.update(_git(repo, "diff", "--cached", "--binary"))
    h.update(_git(repo, "diff", "--binary"))
    for name in _git(repo, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0"):
        if name:
            h.update(name + b"\0" + _git(repo, "hash-object", "--", name.decode()))
    for path in _ignored(repo):
        h.update(str(path.relative_to(repo)).encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def check_paths(out: Path, log: Path, repos: list[Path]) -> str | None:
    """Why these output paths are refused, or None. The review and the log must be two files, outside the
    repositories (the reviewer must not be able to pass its log off as a review, or write into a repository)."""
    out, log = out.resolve(), log.resolve()
    if out == log or (out.exists() and log.exists() and out.samefile(log)):
        return "--out and --log are the same file"
    for path in (out, log):
        for repo in repos:
            if path.is_relative_to(repo.resolve()):
                return f"{path} is inside the repository {repo}"
    return None


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--lot", required=True)
    p.add_argument("--criteria", required=True)
    p.add_argument("--repo", default=str(SRC / "mia-app"))
    p.add_argument("--out", required=True)
    p.add_argument("--log", required=True)
    p.add_argument("--timeout", type=int, default=2400)
    p.add_argument("--codex", default=CODEX, help=argparse.SUPPRESS)  # tests: a fake CLI
    p.add_argument("--repos", nargs="*", default=[str(r) for r in REPOS], help=argparse.SUPPRESS)
    a = p.parse_args()
    repos = [Path(r) for r in a.repos]

    refused = check_paths(Path(a.out), Path(a.log), repos)
    if refused:
        print(f"REFUSÉ : {refused}")
        return 4
    try:
        before = {r: snapshot(r) for r in repos}
    except GitError as e:
        print(f"ÉCHEC : état des dépôts illisible avant la revue ({e})")
        return 5
    prompt = PROMPT.format(passation=SRC / "llm" / "PASSATION.md", lot=a.lot, repo=a.repo, base=a.base, head=a.head,
                           criteria=a.criteria)
    cmd = [a.codex, "exec", "--ephemeral", "--sandbox", "workspace-write", "--skip-git-repo-check", "-C", str(SRC),
           "-o", a.out, prompt]
    Path(a.out).unlink(missing_ok=True)
    t0 = time.monotonic()
    timed_out = False
    with open(a.log, "w") as log:
        try:
            code = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                  timeout=a.timeout).returncode
        except subprocess.TimeoutExpired:
            timed_out, code = True, None
    try:  # checked in every case, time-out included
        changed = [str(r) for r in repos if snapshot(r) != before[r]]
    except GitError as e:
        print(f"ÉCHEC : état des dépôts illisible après la revue ({e}) (pas une validation)")
        return 5
    if changed:
        print(f"ÉCHEC : le relecteur a modifié des fichiers dans {changed} (à examiner, pas une validation)")
        return 3
    if timed_out:
        print(f"ÉCHEC : délai de {a.timeout} s dépassé (pas une validation)")
        return 2
    print(f"code retour {code} en {round(time.monotonic() - t0)} s")
    if code != 0 or not Path(a.out).exists() or not Path(a.out).read_text().strip():
        print("ÉCHEC : pas de revue produite (pas une validation)")
        return 1
    print(f"revue : {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

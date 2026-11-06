#!/usr/bin/env python3
"""Hands a piece of development to ChatGPT (Sol, through the codex CLI of Tao's ChatGPT app), in a separate git
worktree of mia-app, so it never touches the checkout Claude works in. Claude then reviews the result and commits it.

- Sol works in WORKTREE only (codex -C WORKTREE, sandbox workspace-write); it must not commit (Claude does,
  after reading the diff and running the tests) nor touch the handover. Its final message (a « prêt pour revue »
  block) is written to a separate file (-o).
- Both main repositories (mia-app, llm) are fingerprinted before and after (as tools/revue_sol.py does): any
  change there fails. The worktree must be on its own branch and clean at the start.
- stdin is closed, stdout/stderr go to a log, the run has a time limit; no answer, an error or a time-out is
  never a finished piece of work.

  git -C src/mia-app worktree add ../mia-app-sol -b sol/6a-2
  python3 tools/confier_sol.py --worktree ../mia-app-sol --brief brief.md --out sol.md --log sol.log
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from revue_sol import CODEX, REPOS, GitError, _git, check_paths, snapshot  # noqa: E402

PROMPT = """Tu es Sol (ChatGPT, GPT-6.1 Sol). Pour une fois tu DÉVELOPPES une partie de la refonte de Mia ; Claude (Opus)
relira ton travail, le testera et le commitera. Nouvelle session : le contexte est dans {passation} (section 10, blocs
« prêt pour revue », revues, Journal) — lis au moins le bloc du lot 6a-1 et ta revue la plus récente.

Tu travailles UNIQUEMENT dans {worktree} (copie de travail git de mia-app sur la branche {branch}, déjà prête :
server/.venv et web/node_modules installés). Ne modifie rien ailleurs : ni {main}, ni src/llm, ni la passation.
Ne fais AUCUN commit (Claude le fera après relecture). Fichiers temporaires hors des dépôts.

La tâche :
{brief}

Vérifications à lancer toi-même avant de finir : dans {worktree}/server `uv run --frozen pytest -q -p no:cacheprovider`
(les 5 tests de test_image_server.py ne peuvent pas tourner dans ton sandbox : normal) ; dans {worktree}/web
`npm test`, `npm run check`, `npm run build`.

Ta réponse finale est le bloc de passation que Claude ajoutera tel quel :
« #### <titre> — ChatGPT / Sol — prêt pour revue (<date>) », ce qui est fait (fichiers, choix), les vérifications
réellement exécutées avec leurs résultats, les limites et ce qui reste, puis une ligne de journal
« - <date> (ChatGPT / Sol) : … ». Ne présente jamais comme vérifié ce que tu n'as pas exécuté."""


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--worktree", required=True)
    p.add_argument("--brief", required=True, help="file holding the task")
    p.add_argument("--out", required=True)
    p.add_argument("--log", required=True)
    p.add_argument("--timeout", type=int, default=5400)
    p.add_argument("--garder", action="store_true", help="session enregistrée : Tao peut la reprendre avec « codex resume »")
    p.add_argument("--codex", default=CODEX, help=argparse.SUPPRESS)
    p.add_argument("--repos", nargs="*", default=[str(r) for r in REPOS], help=argparse.SUPPRESS)
    a = p.parse_args()
    repos = [Path(r) for r in a.repos]
    worktree = Path(a.worktree).resolve()

    refused = check_paths(Path(a.out), Path(a.log), repos + [worktree])
    if refused:
        print(f"REFUSÉ : {refused}")
        return 4
    try:
        branch = _git(worktree, "rev-parse", "--abbrev-ref", "HEAD").decode().strip()
        dirty = _git(worktree, "status", "--porcelain").decode().strip()
        head_before = _git(worktree, "rev-parse", "HEAD").decode().strip()
        before = {r: snapshot(r) for r in repos}
    except GitError as e:
        print(f"ÉCHEC : état git illisible ({e})")
        return 5
    if worktree in [r.resolve() for r in repos] or branch in ("main", "master", "HEAD") or dirty:
        print(f"REFUSÉ : {worktree} doit être une copie de travail à part, sur sa propre branche, propre au départ")
        return 4
    prompt = PROMPT.format(passation=repos[1] / "PASSATION.md", worktree=worktree, branch=branch, main=repos[0],
                           brief=Path(a.brief).read_text(encoding="utf-8"))
    cmd = [a.codex, "exec", *([] if a.garder else ["--ephemeral"]), "--sandbox", "workspace-write", "--skip-git-repo-check", "-C",
           str(worktree), "-o", a.out, prompt]
    Path(a.out).unlink(missing_ok=True)
    t0, timed_out = time.monotonic(), False
    with open(a.log, "w") as log:
        try:
            code = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                  timeout=a.timeout).returncode
        except subprocess.TimeoutExpired:
            timed_out, code = True, None
    try:
        changed = [str(r) for r in repos if snapshot(r) != before[r]]
        head = _git(worktree, "rev-parse", "HEAD").decode().strip()
    except GitError as e:
        print(f"ÉCHEC : état git illisible après le travail ({e})")
        return 5
    if changed:
        print(f"ÉCHEC : des fichiers ont changé hors de la copie de travail : {changed} (à examiner)")
        return 3
    if timed_out:
        print(f"ÉCHEC : délai de {a.timeout} s dépassé (travail à examiner, pas fini)")
        return 2
    print(f"code retour {code} en {round(time.monotonic() - t0)} s")
    if head != head_before:
        print(f"ATTENTION : la branche a avancé ({head_before[:7]} -> {head[:7]}) alors qu'aucun commit n'était demandé")
    if code != 0 or not Path(a.out).exists() or not Path(a.out).read_text().strip():
        print("ÉCHEC : pas de compte rendu (travail à examiner, pas fini)")
        return 1
    print(f"compte rendu : {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
